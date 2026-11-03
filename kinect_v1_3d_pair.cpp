#include <libfreenect2/libfreenect2.hpp>
#include <libfreenect2/frame_listener.hpp>
#include <libfreenect2/packet_pipeline.h>
#include <libfreenect2/registration.h>
#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <mutex>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

struct Keypoint { std::string name; double u, v, confidence; };
struct Capture {
  std::mutex mutex;
  bool color_ready=false, depth_ready=false;
  unsigned color_seq=0,depth_seq=0;
  libfreenect2::Frame::Format color_format=libfreenect2::Frame::BGRX;
  std::vector<uint8_t> color, depth;
};
class TargetListener : public libfreenect2::FrameListener {
 public:
  TargetListener(Capture& cap, uint32_t color_time, uint32_t depth_time)
      : cap_(cap), color_time_(color_time), depth_time_(depth_time) {}
  bool onNewFrame(libfreenect2::Frame::Type type, libfreenect2::Frame* f) override {
    if (!f || !f->data) return false;
    std::lock_guard<std::mutex> lock(cap_.mutex);
    if (type==libfreenect2::Frame::Color && !cap_.color_ready && f->timestamp==color_time_) {
      if (f->width==1920 && f->height==1080 && f->bytes_per_pixel==4 &&
          (f->format==libfreenect2::Frame::BGRX || f->format==libfreenect2::Frame::RGBX)) {
        cap_.color.assign(f->data,f->data+size_t(f->width)*f->height*4);
        cap_.color_seq=f->sequence;cap_.color_format=f->format;cap_.color_ready=true;
      }
    }
    if (type==libfreenect2::Frame::Depth && !cap_.depth_ready && f->timestamp==depth_time_) {
      if (f->width==512 && f->height==424 && f->bytes_per_pixel==4 && f->format==libfreenect2::Frame::Float) {
        cap_.depth.assign(f->data,f->data+size_t(f->width)*f->height*4);
        cap_.depth_seq=f->sequence;cap_.depth_ready=true;
      }
    }
    return false; // driver retains frame ownership
  }
 private:
  Capture& cap_; uint32_t color_time_,depth_time_;
};
static std::vector<Keypoint> read_keypoints(const std::string& path) {
  std::ifstream f(path);if(!f) throw std::runtime_error("Cannot open keypoint input");
  std::vector<Keypoint> k; std::string line;
  while(std::getline(f,line)){
    if(line.empty())continue;
    std::istringstream in(line);std::string n,a,b,c;
    if(!std::getline(in,n,',')||!std::getline(in,a,',')||!std::getline(in,b,',')||!std::getline(in,c,','))throw std::runtime_error("Invalid keypoint row");
    Keypoint kp{n,std::stod(a),std::stod(b),std::stod(c)};
    if(n.find_first_not_of("abcdefghijklmnopqrstuvwxyz_0123456789")!=std::string::npos)throw std::runtime_error("Invalid keypoint label");
    k.push_back(kp);
  }
  if(k.empty())throw std::runtime_error("No keypoints");return k;
}
int main(int argc,char** argv){
  if(argc!=9){std::cerr<<"usage: kinect_v1_3d_pair RECORDING COLOR_TICKS DEPTH_TICKS KEYPOINTS_CSV OUT_CSV OUT_META SEARCH_RADIUS_PX TIMEOUT_SEC\n";return 2;}
  try {
    const std::string recording=argv[1];const auto color_t=static_cast<uint32_t>(std::stoull(argv[2]));const auto depth_t=static_cast<uint32_t>(std::stoull(argv[3]));
    const auto keypoints=read_keypoints(argv[4]);const int radius=std::stoi(argv[7]);const int timeout=std::stoi(argv[8]);
    if(radius<0||radius>80||timeout<1||timeout>180)throw std::runtime_error("Invalid search radius or timeout");
    libfreenect2::Freenect2Replay replay;
    libfreenect2::Freenect2Device* device=replay.openRecording(recording,new libfreenect2::CpuPacketPipeline(),libfreenect2::ReplayOptions());
    if(!device)throw std::runtime_error("Cannot open completed recording");
    Capture cap;TargetListener listener(cap,color_t,depth_t);
    device->setColorFrameListener(&listener);device->setIrAndDepthFrameListener(&listener);
    if(!device->startStreams(true,true)){device->close();throw std::runtime_error("startStreams failed");}
    bool ready=false;
    for(int k=0;k<timeout*20;++k){
      {std::lock_guard<std::mutex> lock(cap.mutex);ready=cap.color_ready&&cap.depth_ready;}
      if(ready)break;
      std::this_thread::sleep_for(std::chrono::milliseconds(50));
    }
    device->stop();
    if(!ready){
      bool c,d;{std::lock_guard<std::mutex> lock(cap.mutex);c=cap.color_ready;d=cap.depth_ready;}
      device->close();std::cerr<<"TARGET FRAME MISSING: color="<<c<<" depth="<<d<<"; no 3D data emitted\n";return 3;
    }
    const auto color_params=device->getColorCameraParams();
    const auto depth_params=device->getIrCameraParams();
    device->close();
    libfreenect2::Frame rgb(1920,1080,4,nullptr,cap.color_format);
    libfreenect2::Frame dep(512,424,4,nullptr,libfreenect2::Frame::Float);
    std::memcpy(rgb.data,cap.color.data(),cap.color.size());std::memcpy(dep.data,cap.depth.data(),cap.depth.size());
    libfreenect2::Frame undistorted(512,424,4,nullptr,libfreenect2::Frame::Float);
    libfreenect2::Frame registered(512,424,4,nullptr,cap.color_format);
    std::vector<int> map(512*424,-1);
    libfreenect2::Registration reg(depth_params,color_params);
    reg.apply(&rgb,&dep,&undistorted,&registered,true,nullptr,map.data());
    const float* und=reinterpret_cast<const float*>(undistorted.data);
    std::ofstream out(argv[5]);if(!out)throw std::runtime_error("Cannot write results CSV");
    out<<"joint,u_rgb_px,v_rgb_px,pose_confidence,valid,reason,depth_u_px,depth_v_px,match_distance_px,depth_mm,x_depth_m,y_depth_m,z_depth_m\n";
    out<<std::setprecision(10);
    size_t accepted=0;double min_d=std::numeric_limits<double>::infinity(),max_d=0;
    for(const auto& kp:keypoints){
      double best=std::numeric_limits<double>::infinity();int best_idx=-1;float x=0,y=0,z=0;int mapped=0;
      const bool in_bounds=std::isfinite(kp.u)&&std::isfinite(kp.v)&&kp.u>=0&&kp.u<1920&&kp.v>=0&&kp.v<1080;
      if(in_bounds){
        for(int i=0;i<512*424;++i){
          if(!std::isfinite(und[i])||und[i]<=0||map[i]<0||map[i]>=1920*1080)continue;
          const int u=map[i]%1920,v=map[i]/1920;
          const double dist2=(kp.u-u)*(kp.u-u)+(kp.v-v)*(kp.v-v);
          if(dist2>double(radius)*radius||dist2>=best)continue;
          float tx=0,ty=0,tz=0;
          reg.getPointXYZ(&undistorted,i/512,i%512,tx,ty,tz);
          if(!std::isfinite(tx)||!std::isfinite(ty)||!std::isfinite(tz)||tz<=0)continue;
          best=dist2;best_idx=i;x=tx;y=ty;z=tz;mapped=map[i];
        }
      }
      out<<kp.name<<','<<kp.u<<','<<kp.v<<','<<kp.confidence<<',';
      if(best_idx>=0){
        out<<"1,OK,"<<best_idx%512<<','<<best_idx/512<<','<<std::sqrt(best)<<','<<und[best_idx]<<','<<x<<','<<y<<','<<z<<'\n';
        ++accepted;min_d=std::min(min_d,std::sqrt(best));max_d=std::max(max_d,std::sqrt(best));
      }else{
        out<<"0,"<<(in_bounds?"NO_REGISTERED_DEPTH_WITHIN_RADIUS":"INVALID_RGB_LOCATION")<<",,,,,,\n";
      }
    }
    out.close();if(!out)throw std::runtime_error("Results CSV write failed");
    std::ofstream meta(argv[6]);if(!meta)throw std::runtime_error("Cannot write metadata");
    meta<<"recording="<<recording<<"\ncolor_timestamp_ticks="<<color_t<<"\ndepth_timestamp_ticks="<<depth_t
        <<"\ncolor_sequence_replay="<<cap.color_seq<<"\ndepth_sequence_replay="<<cap.depth_seq
        <<"\nregistration=libfreenect2 Registration::apply enable_filter=true + color_depth_map + getPointXYZ\n"
        <<"\ncoordinate_system=depth_camera\nxyz_unit=m\ndepth_unit=mm\nmax_registered_color_distance_px="<<radius
        <<"\nkeypoints="<<keypoints.size()<<"\nvalid_xyz="<<accepted<<"\n";
    meta.close();if(!meta)throw std::runtime_error("Metadata write failed");
    std::cout<<"NATIVE RGB/DEPTH REGISTRATION: COMPLETE\nVALID XYZ JOINTS: "<<accepted<<"/"<<keypoints.size()<<"\nRESULT: "<<argv[5]<<"\n";
    return accepted?0:4;
  }catch(const std::exception& e){std::cerr<<"ERROR: "<<e.what()<<'\n';return 1;}
}
