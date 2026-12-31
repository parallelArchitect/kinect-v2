#pragma once
// KinectTrace research bridge: callback-time decoded source-frame preservation.
// Based on the existing sustained recorder's fixed-slot/ring/worker architecture.
// This adapter does NOT change the live SyncMultiFrameListener semantics.
// The only supported mode is opt-in, independent raw BGRX/RGBX/Depth/IR evidence.
#include <libfreenect2/frame_listener.hpp>
#include <libfreenect2/frame_listener_impl.h>
#include <algorithm>
#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>
#include <array>
#include <cstdio>

namespace kinecttrace_queue_fix {
namespace lf = libfreenect2;
constexpr size_t COLOR_BYTES = 1920u * 1080u * 4u;
constexpr size_t DEPTH_BYTES = 512u * 424u * 4u;
constexpr size_t MAX_CAPACITY = 32;
constexpr size_t DEFAULT_CAPACITY = 16;

struct SampleMeta {
  uint32_t sequence=0, timestamp=0, format=0, status=0;
  uint64_t arrival_us=0;
  float exposure=0, gain=0, gamma=0;
};
struct Slot {
  int type = 0;
  SampleMeta meta;
  size_t length = 0;
  std::vector<unsigned char> payload;
  Slot(int t):type(t),payload(t==0?COLOR_BYTES:DEPTH_BYTES){}
};
class Ring {
  std::vector<size_t> entries_;
  size_t head_=0,tail_=0,count_=0;
public:
  explicit Ring(size_t n):entries_(n){if(n==0)throw std::invalid_argument("empty ring");}
  bool pop(size_t& id){if(!count_)return false;id=entries_[head_];head_=(head_+1)%entries_.size();--count_;return true;}
  void push(size_t id){if(count_==entries_.size())throw std::logic_error("ring overflow");entries_[tail_]=id;tail_=(tail_+1)%entries_.size();++count_;}
  size_t size()const noexcept{return count_;}
};

class IndependentStreamRecorder {
  std::filesystem::path root_;
  size_t capacity_;
  std::vector<Slot> slots_;
  std::array<std::unique_ptr<Ring>,3> free_;
  Ring ready_;
  std::mutex mu_;
  std::condition_variable cv_;
  std::thread worker_;
  std::array<std::ofstream,3> files_;
  std::ofstream index_;
  bool stopping_=false,finished_=false,complete_=false;
  std::atomic<bool> failed_{false};
  std::atomic<uint64_t> invalid_{0};
  std::array<std::atomic<uint64_t>,3> overflows_{};
  std::array<uint64_t,3> written_{},gaps_{};
  std::array<uint32_t,3> last_{};
  std::array<bool,3> seen_{};
  std::array<uint64_t,3> offsets_{};
  size_t peak_=0;

  static int slotType(lf::Frame::Type type) noexcept {
    return type==lf::Frame::Color?0:type==lf::Frame::Depth?1:type==lf::Frame::Ir?2:-1;
  }
  static void require(bool ok,const char* why){if(!ok)throw std::runtime_error(why);}
  static const char* name(int k) {return k==0?"color":k==1?"depth":"ir";}
  static const char* filename(int k){return k==0?"color_device.frames":k==1?"depth_native.frames":"ir_native.frames";}

  void work() noexcept {
    try {
      for (;;) {
        size_t id = 0;
        {
          std::unique_lock<std::mutex> lock(mu_);
          cv_.wait(lock,[this]{return stopping_ || ready_.size()!=0;});
          if (!ready_.pop(id))break;
        }
        Slot& s = slots_[id];
        const int k=s.type;
        files_[k].write(reinterpret_cast<const char*>(s.payload.data()),static_cast<std::streamsize>(s.length));
        require(bool(files_[k]),"stream write failure");
        if(seen_[k]){
          const uint32_t delta=s.meta.sequence-last_[k];
          require(delta>0 && delta<0x80000000u,"duplicate or regressing source sequence");
          if(delta>1)gaps_[k]+=static_cast<uint64_t>(delta-1);
        }
        last_[k]=s.meta.sequence;seen_[k]=true;
        const auto m=s.meta;
        // C++ built JSONL only from primitive numeric fields; no untrusted strings.
        index_<<"{\"stream\":\""<<name(k)<<"\",\"sequence\":"<<m.sequence
              <<",\"device_timestamp\":"<<m.timestamp
              <<",\"arrival_timestamp_us\":"<<m.arrival_us
              <<",\"format\":"<<m.format<<",\"status\":"<<m.status
              <<",\"offset\":"<<offsets_[k]<<",\"bytes\":"<<s.length;
        if(k==0) index_<<",\"exposure\":"<<m.exposure<<",\"gain\":"<<m.gain<<",\"gamma\":"<<m.gamma;
        index_<<"}\n";
        require(bool(index_),"stream index write failure");
        offsets_[k]+=s.length;
        ++written_[k];
        {
          std::lock_guard<std::mutex> lock(mu_);
          free_[k]->push(id);
        }
      }
    }catch(...){failed_.store(true);}
  }
public:
  explicit IndependentStreamRecorder(const std::filesystem::path& root,size_t cap=DEFAULT_CAPACITY)
    :root_(root),capacity_(cap),ready_(3*cap) {
    require(cap>0&&cap<=MAX_CAPACITY,"invalid bounded capacity");
    require(std::filesystem::create_directory(root_),"archive directory exists or could not be created");
    for(int k=0;k<3;++k){
      files_[k].open(root_/filename(k),std::ios::binary|std::ios::out|std::ios::trunc);
      require(bool(files_[k]),"cannot create original stream file");
      free_[k]=std::make_unique<Ring>(cap);
    }
    index_.open(root_/"stream_events.ndjson",std::ios::out|std::ios::binary|std::ios::trunc);
    require(bool(index_),"cannot create original stream index");
    slots_.reserve(3*cap);
    for(int k=0;k<3;++k){
      for(size_t n=0;n<cap;++n){
        slots_.emplace_back(k);
        free_[k]->push(slots_.size()-1);
      }
    }
    worker_=std::thread([this]{work();});
  }
  IndependentStreamRecorder(const IndependentStreamRecorder&)=delete;
  IndependentStreamRecorder& operator=(const IndependentStreamRecorder&)=delete;
  ~IndependentStreamRecorder(){finish();}

  // Callable on libfreenect2 decoder thread. Exactly one preallocated copy.
  // Never blocks on SSD or per-frame heap allocation. Returns false on loss.
  bool submit(lf::Frame::Type type,const lf::Frame* frame) noexcept {
    const int k=slotType(type);
    if(k<0 || !frame || !frame->data || frame->status != 0 ||
       (k==0 ? (frame->width!=1920 || frame->height!=1080 || frame->bytes_per_pixel!=4 ||
                 (frame->format!=lf::Frame::BGRX && frame->format!=lf::Frame::RGBX)) :
                (frame->width!=512 || frame->height!=424 || frame->bytes_per_pixel!=4 ||
                 frame->format!=lf::Frame::Float))){invalid_.fetch_add(1);return false;}
    size_t id=0;
    {
      std::lock_guard<std::mutex> lock(mu_);
      if(stopping_ || failed_.load())return false;
      if(!free_[k]->pop(id)){overflows_[k].fetch_add(1);return false;}
    }
    Slot& s=slots_[id];
    s.meta={frame->sequence,frame->timestamp,static_cast<uint32_t>(frame->format),frame->status,
            frame->arrival_timestamp_us,frame->exposure,frame->gain,frame->gamma};
    s.length = k==0 ? COLOR_BYTES:DEPTH_BYTES;
    std::memcpy(s.payload.data(),frame->data,s.length);
    {
      std::lock_guard<std::mutex> lock(mu_);
      ready_.push(id);
      size_t used=0;
      for(int t=0;t<3;++t)used+=capacity_-free_[t]->size();
      peak_=std::max(peak_,used);
    }
    cv_.notify_one();
    return true;
  }

  bool finish() noexcept {
    {
      std::lock_guard<std::mutex> lock(mu_);
      if(finished_) return complete_ && !failed_.load();
      stopping_=true;
    }
    cv_.notify_all();
    if(worker_.joinable()) worker_.join();
    for(auto& f:files_){f.flush();if(!f)failed_.store(true);f.close();}
    index_.flush();if(!index_)failed_.store(true);index_.close();
    uint64_t total_overflows=0,total_gaps=0;
    for(int k=0;k<3;++k){total_overflows+=overflows_[k].load();total_gaps+=gaps_[k];}
    // A source sequence gap makes the archive incomplete even if the sink itself never overflowed.
    const bool complete=!failed_.load() && !invalid_.load() && !total_overflows &&
       !total_gaps && written_[0] && written_[1] && written_[2];
    try {
      std::ofstream summary(root_/"recording_summary.json",std::ios::out|std::ios::binary|std::ios::trunc);
      summary<<"{\"schema\":\"kinecttrace.native_independent_streams.v1\","
             "\"status\":\""<<(complete?"COMPLETE":"INCOMPLETE")<<"\","
             "\"source_policy\":\"ORIGINAL_DECODED_STREAMS\","
             "\"color_frames\":"<<written_[0]<<",\"depth_frames\":"<<written_[1]
             <<",\"ir_frames\":"<<written_[2]<<",\"color_gaps\":"<<gaps_[0]
             <<",\"depth_gaps\":"<<gaps_[1]<<",\"ir_gaps\":"<<gaps_[2]
             <<",\"color_overflow\":"<<overflows_[0].load()
             <<",\"depth_overflow\":"<<overflows_[1].load()
             <<",\"ir_overflow\":"<<overflows_[2].load()<<",\"invalid_samples\":"<<invalid_.load()
             <<",\"peak_queue\":"<<peak_<<",\"capacity_per_stream\":"<<capacity_
             <<",\"integrity\":\"POST_CAPTURE_SHA256_VALIDATION_REQUIRED\"}\n";
      summary.flush();if(!summary)failed_.store(true);
      summary.close();
    }catch(...){failed_.store(true);}
    std::fprintf(stdout,
      "KINECTTRACE_INDEPENDENT_STREAMS | color=%llu depth=%llu ir=%llu gaps=%llu overflows=%llu invalid=%llu status=%s\n",
      static_cast<unsigned long long>(written_[0]),static_cast<unsigned long long>(written_[1]),
      static_cast<unsigned long long>(written_[2]),static_cast<unsigned long long>(total_gaps),
      static_cast<unsigned long long>(total_overflows),static_cast<unsigned long long>(invalid_.load()),
      (complete&&!failed_.load())?"COMPLETE":"INCOMPLETE");
    std::fflush(stdout);
    complete_ = complete&&!failed_.load();
    finished_=true;
    return complete_;
  }
};

class EvidenceTeeListener final : public lf::FrameListener {
  lf::FrameListener& consumer_;
  IndependentStreamRecorder& recorder_;
public:
  EvidenceTeeListener(lf::FrameListener& live,IndependentStreamRecorder& archive)
    :consumer_(live),recorder_(archive){}
  bool onNewFrame(lf::Frame::Type type,lf::Frame* frame) override {
    // Independent preservation precedes replacement / consumer delivery.
    recorder_.submit(type,frame);
    // Retain exact live listener behavior and its existing ownership contract.
    return consumer_.onNewFrame(type,frame);
  }
};
} // namespace kinecttrace_queue_fix
