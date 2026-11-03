// Single-pass, bounded-memory replay for Kinect v2 native RGB/depth + calibrated XYZ.
#include <libfreenect2/libfreenect2.hpp>
#include <libfreenect2/frame_listener.hpp>
#include <libfreenect2/packet_pipeline.h>
#include <libfreenect2/registration.h>
#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <map>
#include <memory>
#include <mutex>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <chrono>
#include <vector>

static const char* NAMES[]={"nose","left_eye","right_eye","left_ear","right_ear","left_shoulder","right_shoulder","left_elbow","right_elbow","left_wrist","right_wrist","left_hip","right_hip","left_knee","right_knee","left_ankle","right_ankle"};
struct KP{ double u,v,confidence; };
struct Pair{ int idx, rgb_index; uint32_t cts,dts; double seconds; std::vector<KP> keypoints; std::vector<uint8_t> rgb,depth; libfreenect2::Frame::Format rgbformat=libfreenect2::Frame::BGRX; bool got_rgb=false,got_depth=false,finished=false; };
static void fail(const std::string& s){throw std::runtime_error(s);}
static std::vector<std::string> split(const std::string& line){std::vector<std::string> out;std::stringstream ss(line);std::string val;while(std::getline(ss,val,','))out.push_back(val);return out;}
static bool valid(float a,float b,float c){return std::isfinite(a)&&std::isfinite(b)&&std::isfinite(c)&&c>0;}
struct CloudPoint{float x,y,z;uint8_t r,g,b;};
class Listener:public libfreenect2::FrameListener{
 public:
  Listener(std::vector<Pair>& p,libfreenect2::Freenect2Device* dev,
           std::string outname,int search_radius,int cloud_step,int max_inflight):pairs(p),device(dev),out(outname),radius(search_radius),cloud_step(cloud_step),max_inflight(max_inflight){
    for(size_t i=0;i<pairs.size();++i){
      if(color_by_tick.count(pairs[i].cts)||depth_by_tick.count(pairs[i].dts)) fail("Duplicate target timestamps; cannot disambiguate replay");
      color_by_tick[pairs[i].cts]=i;depth_by_tick[pairs[i].dts]=i;
    }
    csv.open(out);if(!csv)fail("Cannot create XYZ file");
    csv<<"pair_index,color_index,arrival_s,color_timestamp,depth_timestamp,joint,u_rgb_px,v_rgb_px,pose_confidence,valid,reason,depth_u_px,depth_v_px,match_distance_px,depth_mm,x_depth_m,y_depth_m,z_depth_m\n";
    csv<<std::setprecision(10);
  }
  bool onNewFrame(libfreenect2::Frame::Type type,libfreenect2::Frame* f)override{
    if(!f||!f->data) return false;
    auto& lookup=type==libfreenect2::Frame::Color?color_by_tick:depth_by_tick;
    auto it=lookup.find(f->timestamp);if(it==lookup.end())return false;
    Pair& p=pairs[it->second];if(p.finished)return false;
    const bool isrgb=type==libfreenect2::Frame::Color;
    if(isrgb){
      if(f->width!=1920||f->height!=1080||f->bytes_per_pixel!=4||
         (f->format!=libfreenect2::Frame::BGRX&&f->format!=libfreenect2::Frame::RGBX)){++bad_frame;return false;}
      p.rgb.assign(f->data,f->data+size_t(1920)*1080*4);p.rgbformat=f->format;p.got_rgb=true;
    }else if(type==libfreenect2::Frame::Depth){
      if(f->width!=512||f->height!=424||f->bytes_per_pixel!=4||f->format!=libfreenect2::Frame::Float){++bad_frame;return false;}
      p.depth.assign(f->data,f->data+size_t(512)*424*4);p.got_depth=true;
    }
    if(p.got_rgb&&p.got_depth){
      try{calculate(p);}catch(const std::exception& e){error=e.what();++failed;}
      p.rgb.clear();p.depth.clear();p.rgb.shrink_to_fit();p.depth.shrink_to_fit();p.finished=true;++finished;
      if(finished%25==0||finished==int(pairs.size()))std::cout<<"NATIVE PROGRESS "<<finished<<"/"<<pairs.size()<<" failed="<<failed<<"\n"<<std::flush;
    }
    // Bound unmatched frames after gaps/replay misses instead of retaining entire RGB recording in RAM.
    for(size_t j=0;j<pairs.size();++j){
      if(!pairs[j].finished&&(pairs[j].got_rgb||pairs[j].got_depth)&&int(it->second)-int(j)>max_inflight){
        pairs[j].rgb.clear();pairs[j].depth.clear();pairs[j].finished=true;++missing;++finished;
      }
    }
    return false; // driver owns frame
  }
  void calculate(Pair& p){
    if(!reg)reg.reset(new libfreenect2::Registration(device->getIrCameraParams(),device->getColorCameraParams()));
    libfreenect2::Frame rgb(1920,1080,4,nullptr,p.rgbformat),dep(512,424,4,nullptr,libfreenect2::Frame::Float);
    std::memcpy(rgb.data,p.rgb.data(),p.rgb.size());std::memcpy(dep.data,p.depth.data(),p.depth.size());
    libfreenect2::Frame und(512,424,4,nullptr,libfreenect2::Frame::Float),registered(512,424,4,nullptr,p.rgbformat);
    std::vector<int> rgbmap(512*424,-1);
    reg->apply(&rgb,&dep,&und,&registered,true,nullptr,rgbmap.data());
    const float* depths=reinterpret_cast<const float*>(und.data);
    struct Best{ double d2;int index;float x,y,z; Best():d2(std::numeric_limits<double>::infinity()),index(-1),x(0),y(0),z(0){} };
    std::vector<Best> best(p.keypoints.size());
    std::vector<CloudPoint> cloud;
    const bool export_cloud=cloud_step>0&&p.idx%cloud_step==0;
    if(export_cloud) cloud.reserve(512*424);
    for(int i=0;i<512*424;++i){
      if(!std::isfinite(depths[i])||depths[i]<=0)continue;
      const int map=rgbmap[i];
      if(map<0||map>=1920*1080)continue;
      float x=0,y=0,z=0;reg->getPointXYZ(&und,i/512,i%512,x,y,z);
      if(!valid(x,y,z))continue;
      if(export_cloud){
        const uint8_t* colorp=reinterpret_cast<const uint8_t*>(registered.data)+size_t(i)*4;
        uint8_t r=colorp[0],g=colorp[1],b=colorp[2];
        if(p.rgbformat==libfreenect2::Frame::BGRX)std::swap(r,b);
        cloud.push_back({x,y,z,r,g,b});
      }
      const int u=map%1920,v=map/1920;
      for(size_t j=0;j<p.keypoints.size();++j){
        KP k=p.keypoints[j];if(!std::isfinite(k.u)||!std::isfinite(k.v))continue;
        const double dx=k.u-u,dy=k.v-v;
        if(std::abs(dx)>radius||std::abs(dy)>radius)continue;
        const double d=dx*dx+dy*dy;
        if(d<=double(radius)*radius&&d<best[j].d2){best[j].d2=d;best[j].index=i;best[j].x=x;best[j].y=y;best[j].z=z;}
      }
    }
    for(size_t j=0;j<p.keypoints.size();++j){
      KP k=p.keypoints[j]; const Best& b=best[j];
      csv<<p.idx<<','<<p.rgb_index<<','<<p.seconds<<','<<p.cts<<','<<p.dts<<','<<NAMES[j]<<','<<k.u<<','<<k.v<<','<<k.confidence<<',';
      if(b.index>=0){csv<<"1,OK,"<<b.index%512<<','<<b.index/512<<','<<std::sqrt(b.d2)<<','<<depths[b.index]<<','<<b.x<<','<<b.y<<','<<b.z<<'\n';}
      else csv<<"0,NO_REGISTERED_DEPTH_WITHIN_RADIUS,,,,,,\n";
    }
    if(export_cloud){
      std::ostringstream name;name<<out<<"_pair_"<<std::setw(4)<<std::setfill('0')<<p.idx<<".ply";
      std::ofstream ply(name.str(),std::ios::binary);if(!ply)fail("Cannot create point cloud");
      ply<<"ply\nformat binary_little_endian 1.0\nelement vertex "<<cloud.size()<<"\n"
           "property float x\nproperty float y\nproperty float z\nproperty uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n";
      for(const auto& c:cloud){
        ply.write(reinterpret_cast<const char*>(&c.x),4);ply.write(reinterpret_cast<const char*>(&c.y),4);ply.write(reinterpret_cast<const char*>(&c.z),4);
        ply.put(char(c.r));ply.put(char(c.g));ply.put(char(c.b));
      }
      if(!ply)fail("Cloud write failed");
    }
  }
  bool good()const{return failed==0&&missing==0&&bad_frame==0&&finished==int(pairs.size());}
  int processed()const{return finished.load();}
  const std::string& last_error()const{return error;}
  int failed=0,missing=0,bad_frame=0;
 private:
  std::vector<Pair>& pairs;libfreenect2::Freenect2Device* device;std::unique_ptr<libfreenect2::Registration> reg;std::ofstream csv;std::string out;
  int radius,cloud_step,max_inflight;std::atomic<int> finished{0};std::string error;
  std::map<uint32_t,size_t> color_by_tick,depth_by_tick;
};
int main(int argc,char** argv){
  if(argc!=7){std::cerr<<"usage: kinect_3d_batch RECORDING PAIRS_CSV OUTPUT_XYZ_CSV SEARCH_RADIUS_PX CLOUD_EVERY_N_PAIRS TIMEOUT_SEC\n";return 2;}
  try{
    std::string recording=argv[1];std::ifstream in(argv[2]);if(!in)fail("Cannot read pairs CSV");
    std::vector<Pair> pairs;std::string line;
    while(std::getline(in,line)){
      if(line.empty())continue;
      auto cells=split(line);if(cells.size()!=5+17*3)fail("Invalid pairs CSV: require 5 fields + 17 XYZ predictions");
      Pair p;p.idx=std::stoi(cells[0]);p.rgb_index=std::stoi(cells[1]);p.cts=static_cast<uint32_t>(std::stoull(cells[2]));p.dts=static_cast<uint32_t>(std::stoull(cells[3]));p.seconds=std::stod(cells[4]);
      if(p.idx!=int(pairs.size()))fail("Pair indices must be zero-based contiguous");
      for(int j=0;j<17;++j){KP kp{std::stod(cells[5+3*j]),std::stod(cells[6+3*j]),std::stod(cells[7+3*j])};p.keypoints.push_back(kp);}
      pairs.push_back(std::move(p));
    }
    if(pairs.empty())fail("No pairs");
    const int radius=std::stoi(argv[4]),cloud_every=std::stoi(argv[5]),timeout=std::stoi(argv[6]);
    if(radius<0||radius>80||cloud_every<0||timeout<1||timeout>3600)fail("Invalid CLI limits");
    libfreenect2::Freenect2Replay replay;
    libfreenect2::Freenect2Device* device=replay.openRecording(recording,new libfreenect2::CpuPacketPipeline(),libfreenect2::ReplayOptions());
    if(!device)fail("Cannot open recording with native libfreenect2 replay");
    // Camera factory parameters are loaded from the recording by openRecording.
    Listener listener(pairs,device,argv[3],radius,cloud_every,32);
    device->setColorFrameListener(&listener);device->setIrAndDepthFrameListener(&listener);
    if(!device->startStreams(true,true)){device->close();fail("Cannot start native replay streams");}
    const auto start=std::chrono::steady_clock::now();int stable=0,last=-1;
    while(std::chrono::duration_cast<std::chrono::seconds>(std::chrono::steady_clock::now()-start).count()<timeout){
      std::this_thread::sleep_for(std::chrono::milliseconds(250));
      int n=listener.processed();if(n==int(pairs.size()))break;
      if(n==last)++stable;else stable=0;last=n;
      // No data progress after 15 s: replay ended or failed, do not hang indefinitely.
      if(stable>=60)break;
    }
    device->stop();device->close();
    std::cout<<"NATIVE COMPLETE: processed="<<listener.processed()<<" expected="<<pairs.size()<<" failed="<<listener.failed<<" missing="<<listener.missing<<" bad_frames="<<listener.bad_frame<<"\n";
    if(!listener.last_error().empty())std::cerr<<"PROCESSING ERROR: "<<listener.last_error()<<"\n";
    return listener.good()?0:3;
  }catch(const std::exception& e){std::cerr<<"ERROR: "<<e.what()<<'\n';return 1;}
}
