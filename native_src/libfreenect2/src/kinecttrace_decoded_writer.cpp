/* Modified for KinectTrace distribution, 2026: this notice was added. Earlier upstream changes to this file have not been independently established. */
// KinectTrace decoded frame archive extension for the existing native recording module.
// Copyright 2026; integration is opt-in. Preserve old RecordingWriter unchanged.
#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>  // KINECTTRACE_NATIVE_TIMING_PROBE_V1
#include <condition_variable>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <deque>
#include <sys/stat.h>
#include <unistd.h>
#include <cerrno>
#include <fstream>
#include <iomanip>
#include <memory>
#include <mutex>
#include <sstream>
#include <string>
#include <thread>
#include <vector>
#include "kt_sha256_native.hpp"
#include <libfreenect2/libfreenect2.hpp>

// KINECTTRACE_ZSTD_FRAMES_V1: record = uint64_le(compressed_size) + Zstandard frame.
// Each .frames.zst file is independently decodable, with no color/depth precision loss.
#include <dlfcn.h>
#include <limits>
struct KT_ZstdApi {
  void* handle=nullptr;
  size_t (*bound)(size_t)=nullptr;
  size_t (*compress)(void*,size_t,const void*,size_t,int)=nullptr;
  unsigned (*is_error)(size_t)=nullptr;
  size_t (*decompress)(void*,size_t,const void*,size_t)=nullptr;
  bool available=false;
  KT_ZstdApi() {
    handle=dlopen("libzstd.so.1",RTLD_NOW|RTLD_LOCAL);
    if(!handle)return;
    bound=reinterpret_cast<size_t(*)(size_t)>(dlsym(handle,"ZSTD_compressBound"));
    compress=reinterpret_cast<size_t(*)(void*,size_t,const void*,size_t,int)>(dlsym(handle,"ZSTD_compress"));
    is_error=reinterpret_cast<unsigned(*)(size_t)>(dlsym(handle,"ZSTD_isError"));
    decompress=reinterpret_cast<size_t(*)(void*,size_t,const void*,size_t)>(dlsym(handle,"ZSTD_decompress"));
    available=bound && compress && decompress && is_error;
  }
  ~KT_ZstdApi(){ if(handle)dlclose(handle); }
};
KT_ZstdApi& kt_zstd() { static KT_ZstdApi api; return api; }
bool kt_write_zstd(std::ofstream& out, const unsigned char* raw, size_t count,
                   std::vector<char>& scratch) {
  auto& api=kt_zstd();
  if(!api.available || count==0 || !out)return false;
  const size_t needed=api.bound(count);
  if(scratch.size()<needed)scratch.resize(needed);
  const size_t n=api.compress(scratch.data(),scratch.size(),raw,count,1);
  if(api.is_error(n) || n>std::numeric_limits<uint64_t>::max())return false;
  const uint64_t value=static_cast<uint64_t>(n);
  unsigned char prefix[8];
  for(unsigned i=0;i<8;++i) prefix[i]=static_cast<unsigned char>((value>>(i*8))&255);
  out.write(reinterpret_cast<const char*>(prefix),8);
  out.write(scratch.data(),static_cast<std::streamsize>(n));
  return static_cast<bool>(out);
}

// KINECTTRACE_OPTUNA_POOL_V1: persistent four-thread compression stage.
// Data buffers are only written by their assigned worker; caller waits for all
// results before reusing the uncompressed frame and before writing on disk.
class KT_ZstdPool {
 public:
  KT_ZstdPool() {
    for(unsigned j=0;j<4;++j) threads_[j]=std::thread(&KT_ZstdPool::work,this,j);
  }
  KT_ZstdPool(const KT_ZstdPool&)=delete;
  KT_ZstdPool& operator=(const KT_ZstdPool&)=delete;
  ~KT_ZstdPool() {
    { std::lock_guard<std::mutex> g(mu_); stop_=true; }
    cv_start_.notify_all();
    for(auto& t:threads_)if(t.joinable())t.join();
  }
  bool compress(const unsigned char* color,const unsigned char* depth,
                const unsigned char* ir,const unsigned char* bgra,bool alias) {
    if(!kt_zstd().available)return false;
    {
      std::lock_guard<std::mutex> g(mu_);
      for(unsigned j=0;j<4;++j)
        if(task_[j].bytes.empty() && !spare_[j].empty())task_[j].bytes.swap(spare_[j]);
      task_[0].ptr=color; task_[0].len=1920u*1080u*4u; task_[0].level=1;
      task_[1].ptr=depth; task_[1].len=512u*424u*4u; task_[1].level=-3;
      task_[2].ptr=ir; task_[2].len=512u*424u*4u; task_[2].level=1;
      task_[3].ptr=alias?nullptr:bgra; task_[3].len=1920u*1080u*4u;task_[3].level=1;
      finished_=0;
      ++generation_;
    }
    cv_start_.notify_all();
    std::unique_lock<std::mutex> lk(mu_);
    cv_done_.wait(lk,[this]{return finished_==4;});
    for(const auto& t:task_)if(!t.ok)return false;
    return true;
  }
  // KINECT_PULSE_ASYNC_COMPRESS_WRITE_V1: detachable compressed evidence, independent of worker task buffers.
  struct Encoded {
    bool alias=false;
    std::array<std::vector<char>,4> payload;
    std::array<size_t,4> size{{0,0,0,0}};
  };
  Encoded release(bool alias) {
    Encoded packet;
    packet.alias=alias;
    for(unsigned j=0;j<4;++j) {
      packet.size[j]=task_[j].size;
      packet.payload[j].swap(task_[j].bytes);
    }
    return packet;
  }
  void reclaim(Encoded&& packet) {
    std::lock_guard<std::mutex> g(mu_);
    for(unsigned j=0;j<4;++j) {
      if(spare_[j].capacity()<packet.payload[j].capacity())
        spare_[j].swap(packet.payload[j]);
    }
  }
  static bool write_encoded(std::ofstream& out,const Encoded& packet,unsigned j) {
    if(j>=4||!out)return false;
    if(j==3&&packet.alias)return true;
    const uint64_t n=static_cast<uint64_t>(packet.size[j]);
    unsigned char prefix[8];
    for(unsigned k=0;k<8;++k)prefix[k]=static_cast<unsigned char>((n>>(8*k))&255);
    out.write(reinterpret_cast<const char*>(prefix),8);
    out.write(packet.payload[j].data(),static_cast<std::streamsize>(n));
    return static_cast<bool>(out);
  }
  bool write(std::ofstream& out,unsigned j) const {
    if(j>=4||!out)return false;
    const auto& t=task_[j];
    if(!t.ok)return false;
    if(!t.ptr)return true; // aliased BGRA: the same compressed file is hard-linked on seal
    const uint64_t n=static_cast<uint64_t>(t.size);
    unsigned char prefix[8];
    for(unsigned k=0;k<8;++k)prefix[k]=static_cast<unsigned char>((n>>(8*k))&255);
    out.write(reinterpret_cast<const char*>(prefix),8);
    out.write(t.bytes.data(),static_cast<std::streamsize>(t.size));
    return static_cast<bool>(out);
  }
 private:
  struct Task {
    const unsigned char* ptr=nullptr;
    size_t len=0,size=0;
    int level=1;
    bool ok=true;
    std::vector<char> bytes;
    uint64_t last_compression_ns=0; // KINECT_PULSE_STREAM_COMPRESSION_TIMING_V1
  };
 public:
  // Read only after compress() has waited for all workers to complete.
  uint64_t stream_duration_ns(unsigned j) const {
    return j<4 ? task_[j].last_compression_ns : 0;
  }
 private:
  void work(unsigned j) {
    uint64_t observed=0;
    for(;;) {
      {
        std::unique_lock<std::mutex> lk(mu_);
        cv_start_.wait(lk,[this,observed]{return stop_||generation_!=observed;});
        if(stop_)return;
        observed=generation_;
      }
      Task& t=task_[j];
      t.ok=true;t.size=0;t.last_compression_ns=0;
      if(t.ptr) {
        const auto stream_start=std::chrono::steady_clock::now();
        auto& api=kt_zstd();
        const size_t cap=api.bound(t.len);
        if(t.bytes.size()<cap)t.bytes.resize(cap);
        t.size=api.compress(t.bytes.data(),t.bytes.size(),t.ptr,t.len,t.level);
        t.ok=!api.is_error(t.size);
        t.last_compression_ns=static_cast<uint64_t>(
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                std::chrono::steady_clock::now()-stream_start).count());
      }
      {
        std::lock_guard<std::mutex> g(mu_);
        ++finished_;
        if(finished_==4)cv_done_.notify_one();
      }
    }
  }
  std::array<std::vector<char>,4> spare_;
  Task task_[4];
  std::thread threads_[4];
  mutable std::mutex mu_;
  std::condition_variable cv_start_,cv_done_;
  uint64_t generation_=0;
  unsigned finished_=0;
  bool stop_=false;
};

bool kt_read_zstd(std::istream& in, unsigned char* raw, size_t count) {
  auto& api=kt_zstd();
  if(!api.available || !in || !raw)return false;
  unsigned char prefix[8]={};
  if(!in.read(reinterpret_cast<char*>(prefix),8))return false;
  uint64_t n=0;
  for(unsigned i=0;i<8;++i)n|=uint64_t(prefix[i])<<(8*i);
  if(n==0 || n>api.bound(count))return false;
  std::vector<char> encoded(static_cast<size_t>(n));
  if(!in.read(encoded.data(),static_cast<std::streamsize>(n)))return false;
  const size_t recovered=api.decompress(raw,count,encoded.data(),encoded.size());
  return !api.is_error(recovered) && recovered==count;
}


namespace {
constexpr size_t RGB = 1920u*1080u*4u;
constexpr size_t DEPTH = 512u*424u*4u;
constexpr size_t RAW_FRAME_BYTES = RGB+DEPTH+DEPTH;

std::string hexdigest(const unsigned char* p, size_t n) {
  kt_sha256::Context ctx; ctx.update(p,n);
  auto digest=ctx.finish();
  std::ostringstream o;
  o << std::hex << std::setfill('0');
  for (unsigned char v: digest) o << std::setw(2) << static_cast<unsigned>(v);
  return o.str();
}
std::string hex_digest(const std::array<uint8_t,32>& d) {
  std::ostringstream o; o << std::hex << std::setfill('0');
  for (size_t i = 0; i < 32; ++i) o << std::setw(2) << static_cast<unsigned>(d[i]);
  return o.str();
}
std::string esc(const std::string& s) {
  std::string out;
  for (char c: s) {
    if (c=='\\'||c=='"') out+='\\';
    if (c=='\n'||c=='\r') out+=' ';
    else out+=c;
  }
  return out;
}
struct FrameSet {
  std::vector<unsigned char> bytes;
  std::string metadata;
  bool color_alias = false;
  std::chrono::steady_clock::time_point queued_at;
};

class NativeDecodedWriter {
 public:
  explicit NativeDecodedWriter(const std::string& folder, unsigned capacity)
  : root_(folder), capacity_(capacity) {
    if (!capacity || capacity>64) { error_="invalid queue capacity"; return; }
    try {
      if (access(root_.c_str(), F_OK)==0) { error_="evidence folder exists"; return; }
      if (::mkdir(root_.c_str(), 0755) != 0) { error_=std::string("cannot create evidence folder: ")+std::strerror(errno); return; }
      native_.open(root_+"/color_device.frames.zst", std::ios::binary|std::ios::out|std::ios::trunc);
      depth_.open(root_+"/depth_native.frames.zst", std::ios::binary|std::ios::out|std::ios::trunc);
      ir_.open(root_+"/ir_native.frames.zst", std::ios::binary|std::ios::out|std::ios::trunc);
      index_.open(root_+"/frames.ndjson", std::ios::binary|std::ios::out|std::ios::trunc);
      if (!native_||!depth_||!ir_||!index_) { error_="cannot open archive streams"; return; }

      ready_=true;
      worker_=std::thread(&NativeDecodedWriter::run,this);
    } catch (const std::exception& e) { error_=e.what(); }
  }
  ~NativeDecodedWriter(){ close(); }
  bool ready() const { return ready_; }
  // Drop-on-full is deliberate: never block the sensor thread or silently lose evidence.
  // Any lost frame makes the final manifest INCOMPLETE and acceptance FAIL.
  int submit(const void* converted, size_t converted_len,
             const void* color, size_t color_len,
             const void* depth, size_t depth_len,
             const void* ir, size_t ir_len,
             bool color_alias, const char* meta, size_t meta_len) {
    if (!ready_||!converted||!color||!depth||!ir||!meta||meta_len>8192 ||
        converted_len!=RGB || color_len!=RGB || depth_len!=DEPTH || ir_len!=DEPTH)
      return -1;
    const auto submit_begin=std::chrono::steady_clock::now();
    {
      std::lock_guard<std::mutex> lock(mutex_);
      if (stopping_||!error_.empty()) return -1;
      if (pending_>=capacity_) { ++overflow_; return 0; }
      ++pending_; // reserve slot BEFORE copying ~10 MiB
    }
    FrameSet f;
    {
      std::lock_guard<std::mutex> lock(mutex_);
      if (!free_.empty()) {
        buffer_reuse_frames_.fetch_add(1,std::memory_order_relaxed);
        f = std::move(free_.front());
        free_.pop_front();
      }
    }
    try {
      const auto compare_begin=std::chrono::steady_clock::now();
      if (!color_alias) full_color_compare_frames_.fetch_add(1,std::memory_order_relaxed);
      const bool effective_alias=color_alias || std::memcmp(converted,color,RGB)==0;
      comparison_ns_.fetch_add(std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now()-compare_begin).count(),std::memory_order_relaxed);
      const auto copy_begin=std::chrono::steady_clock::now();
      const size_t needed_bytes=RAW_FRAME_BYTES+(effective_alias?0:RGB);
      if (f.bytes.capacity()<needed_bytes) buffer_grow_frames_.fetch_add(1,std::memory_order_relaxed);
      f.bytes.resize(needed_bytes);
      std::memcpy(f.bytes.data(),color,RGB);
      std::memcpy(f.bytes.data()+RGB,depth,DEPTH);
      std::memcpy(f.bytes.data()+RGB+DEPTH,ir,DEPTH);
      if(!effective_alias) std::memcpy(f.bytes.data()+RAW_FRAME_BYTES,converted,RGB);
      f.metadata.assign(meta,meta_len);
      copy_ns_.fetch_add(std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now()-copy_begin).count(),std::memory_order_relaxed);
      f.color_alias=effective_alias;
    } catch (...) {
      std::lock_guard<std::mutex> lock(mutex_);
      --pending_; ++overflow_;
      return -1;
    }
    {
      std::lock_guard<std::mutex> lock(mutex_);
      f.queued_at=std::chrono::steady_clock::now();
      queue_.push_back(std::move(f));
      peak_=std::max(peak_,pending_);
    }
    cv_.notify_one();
    submit_ns_.fetch_add(std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now()-submit_begin).count(),std::memory_order_relaxed);
    return 1;
  }
  bool close() {
    if(!ready_) return false;
    {
      std::lock_guard<std::mutex> lock(mutex_);
      stopping_=true;
    }
    cv_.notify_all();
    const auto kt_close_join_begin=std::chrono::steady_clock::now();
    if(worker_.joinable())worker_.join();
    const auto kt_close_join_end=std::chrono::steady_clock::now();
    {
      std::ofstream diagnostic(root_+"/writer_close_timing.json",std::ios::out|std::ios::trunc);
      diagnostic << "{\"schema\":\"kinecttrace.native_close_timing.v1\",\"close_join_wait_ms\":"
          << (std::chrono::duration_cast<std::chrono::nanoseconds>(kt_close_join_end-kt_close_join_begin).count()/1e6) << "}\n";
      diagnostic.close();
      // Optional diagnostics must never change archived evidence status.
    }
    return error_.empty() && overflow_==0 && written_>0;
  }
  std::string stats_json() const {
    std::lock_guard<std::mutex> lock(mutex_);
    std::ostringstream s;
    s << "{\"frames\":"<<written_<<",\"queue_overflow_frames\":"<<overflow_
      <<",\"failed_writes\":"<<(error_.empty()?0:1)
      <<",\"peak_queue\":"<<peak_<<",\"queue_capacity\":"<<capacity_
      <<",\"error\":\""<<esc(error_)<<"\"}";
    return s.str();
  }
 private:
  void fail(const std::string& why) {
    std::lock_guard<std::mutex> lock(mutex_);
    if(error_.empty()) error_=why;
  }
  void run() {
    // KINECT_PULSE_ASYNC_COMPRESS_WRITE_V1: bounded handoff; writes remain ordered by a single IO worker.
    KT_ZstdPool compressor;
    std::ofstream bgra;
    bool alias_all=true;
    struct Ready {
      FrameSet frame;
      KT_ZstdPool::Encoded packet;
    };
    std::mutex io_mu;
    std::condition_variable io_cv;
    std::deque<Ready> io_queue;
    bool producer_done=false, io_failed=false;
    const size_t compressed_queue_max=2; // small bounded pipeline, NOT an FPS/data cap.
    std::thread io_thread([&]() {
      try {
      for(;;) {
        Ready job;
        {
          std::unique_lock<std::mutex> lk(io_mu);
          io_cv.wait(lk,[&]{return producer_done||!io_queue.empty();});
          if(io_queue.empty())break;
          job=std::move(io_queue.front());io_queue.pop_front();
        }
        io_cv.notify_all();
        FrameSet& f=job.frame;
        bool ok=true;
        if(!f.color_alias&&!bgra.is_open()) {
          try { bgra.open(root_+"/color_bgra.frames.zst",std::ios::binary|std::ios::out|std::ios::trunc);
                if(!bgra)ok=false; }
          catch (...) {ok=false;}
        }
        if(written_>0 && alias_all!=f.color_alias)ok=false;
        if(!ok) {
          fail("color layout changed or color file open failed");
          {std::lock_guard<std::mutex> lk(io_mu);io_failed=true;}
          io_cv.notify_all();break;
        }
        alias_all=f.color_alias;
        const auto write_begin=std::chrono::steady_clock::now();
        const uint64_t z_color_offset=static_cast<uint64_t>(native_.tellp());
        const uint64_t z_depth_offset=static_cast<uint64_t>(depth_.tellp());
        const uint64_t z_ir_offset=static_cast<uint64_t>(ir_.tellp());
        const uint64_t z_bgra_offset=f.color_alias?z_color_offset:static_cast<uint64_t>(bgra.tellp());
        const bool write_ok=KT_ZstdPool::write_encoded(native_,job.packet,0) &&
              KT_ZstdPool::write_encoded(depth_,job.packet,1) &&
              KT_ZstdPool::write_encoded(ir_,job.packet,2) &&
              (f.color_alias||KT_ZstdPool::write_encoded(bgra,job.packet,3));
        const uint64_t z_color_bytes=static_cast<uint64_t>(native_.tellp())-z_color_offset;
        const uint64_t z_depth_bytes=static_cast<uint64_t>(depth_.tellp())-z_depth_offset;
        const uint64_t z_ir_bytes=static_cast<uint64_t>(ir_.tellp())-z_ir_offset;
        const uint64_t z_bgra_bytes=f.color_alias?z_color_bytes:static_cast<uint64_t>(bgra.tellp())-z_bgra_offset;
        const auto write_elapsed=std::chrono::duration_cast<std::chrono::nanoseconds>(
            std::chrono::steady_clock::now()-write_begin).count();
        disk_write_ns_.fetch_add(write_elapsed,std::memory_order_relaxed);
        worker_ns_.fetch_add(write_elapsed,std::memory_order_relaxed);
        if(!write_ok||!native_||!depth_||!ir_||(!f.color_alias&&!bgra)) {
          fail("Zstandard compressed stream write failure");
          {std::lock_guard<std::mutex> lk(io_mu);io_failed=true;}
          io_cv.notify_all();break;
        }
        compressed_positions_.push_back({{
          {{z_color_offset,z_color_bytes}},{{z_bgra_offset,z_bgra_bytes}},
          {{z_depth_offset,z_depth_bytes}},{{z_ir_offset,z_ir_bytes}}
        }});
        stored_metadata_.push_back(std::move(f.metadata));
        compressor.reclaim(std::move(job.packet));
        {
          std::lock_guard<std::mutex> lk(mutex_);
          ++written_;--pending_;
          free_.push_back(std::move(f));
        }
      }
      } catch (const std::exception& e) {
        fail(std::string("asynchronous write exception: ")+e.what());
        {std::lock_guard<std::mutex> lk(io_mu);io_failed=true;}
        io_cv.notify_all();
      } catch (...) {
        fail("asynchronous write unknown exception");
        {std::lock_guard<std::mutex> lk(io_mu);io_failed=true;}
        io_cv.notify_all();
      }
    });
    try {
    for(;;) {
      FrameSet f;
      {
        std::unique_lock<std::mutex> lk(mutex_);
        cv_.wait(lk,[this]{return stopping_||!queue_.empty();});
        if(queue_.empty()) {if(stopping_)break;else continue;}
        f=std::move(queue_.front());queue_.pop_front();
      }
      queue_wait_ns_.fetch_add(std::chrono::duration_cast<std::chrono::nanoseconds>(
          std::chrono::steady_clock::now()-f.queued_at).count(),std::memory_order_relaxed);
      const unsigned char* col=f.bytes.data();
      const unsigned char* dep=col+RGB;
      const unsigned char* infrared=dep+DEPTH;
      const unsigned char* converted=f.color_alias?col:infrared+DEPTH;
      const auto compression_begin=std::chrono::steady_clock::now();
      const bool compression_ok=compressor.compress(col,dep,infrared,converted,f.color_alias);
      const auto compression_elapsed=std::chrono::duration_cast<std::chrono::nanoseconds>(
          std::chrono::steady_clock::now()-compression_begin).count();
      compression_ns_.fetch_add(compression_elapsed,std::memory_order_relaxed);
      worker_ns_.fetch_add(compression_elapsed,std::memory_order_relaxed);
      if(!compression_ok) {
        fail("Zstandard compression failure");
        {std::lock_guard<std::mutex> lk(io_mu);io_failed=true;}
        io_cv.notify_all();break;
      }
      Ready job;
      job.frame=std::move(f);
      job.packet=compressor.release(job.frame.color_alias);
      {
        std::unique_lock<std::mutex> lk(io_mu);
        io_cv.wait(lk,[&]{return io_queue.size()<compressed_queue_max||io_failed;});
        if(io_failed)break;
        io_queue.push_back(std::move(job));
      }
      io_cv.notify_all();
    }
    } catch (const std::exception& e) {
      fail(std::string("compression producer exception: ")+e.what());
    } catch (...) {
      fail("compression producer unknown exception");
    }
    {
      std::lock_guard<std::mutex> lk(io_mu);
      producer_done=true;
    }
    io_cv.notify_all();
    const auto kt_io_join_begin=std::chrono::steady_clock::now(); // KINECT_PULSE_CLOSE_PHASE_PROFILE_V1
    if(io_thread.joinable())io_thread.join();
    const auto kt_io_join_end=std::chrono::steady_clock::now();
    // On any failure, existing error_ forces archive INCOMPLETE; never claim success.
    const auto kt_flush_begin=std::chrono::steady_clock::now();
    native_.flush();depth_.flush();ir_.flush();index_.flush();
    if(bgra.is_open()){bgra.flush();bgra.close();}
    native_.close();depth_.close();ir_.close();index_.close();
    if(alias_all && written_>0) {
      try { if(::link((root_+"/color_device.frames.zst").c_str(), (root_+"/color_bgra.frames.zst").c_str()) != 0)
            throw std::runtime_error(std::strerror(errno)); }
      catch(const std::exception& e){fail(std::string("color hardlink: ")+e.what());}
    }
    // Forensic sealing is performed AFTER acquisition. It reads the persisted
    // archive rather than relying on the source buffers, detecting short files.
    const std::string color_path=root_+"/color_device.frames.zst";
    const std::string bgra_path=root_+"/color_bgra.frames.zst";
    const std::string depth_path=root_+"/depth_native.frames.zst";
    const std::string ir_path=root_+"/ir_native.frames.zst";
    std::ifstream color_in(color_path,std::ios::binary);
    std::ifstream bgra_in;
    if(!alias_all) bgra_in.open(bgra_path,std::ios::binary);
    std::ifstream depth_in(depth_path,std::ios::binary);
    std::ifstream ir_in(ir_path,std::ios::binary);
    std::ofstream journal(root_+"/frames.ndjson",std::ios::binary|std::ios::trunc);
    kt_sha256::Context color_digest, bgra_digest, depth_digest, ir_digest, journal_digest;
    std::vector<unsigned char> color_bytes(RGB), bgra_bytes(alias_all?0:RGB);
    std::vector<unsigned char> depth_bytes(DEPTH), ir_bytes(DEPTH);
    if(!color_in||(!alias_all&&!bgra_in)||!depth_in||!ir_in||!journal)
      fail("evidence sealing input open failed");
    if(error_.empty() && stored_metadata_.size()!=written_)
      fail("metadata/frame count mismatch");
    for(uint64_t i=0; i<written_ && error_.empty(); ++i) {
      if(!kt_read_zstd(color_in,color_bytes.data(),RGB) ||
         (!alias_all && !kt_read_zstd(bgra_in,bgra_bytes.data(),RGB)) ||
         !kt_read_zstd(depth_in,depth_bytes.data(),DEPTH) ||
         !kt_read_zstd(ir_in,ir_bytes.data(),DEPTH)) {
        fail("short archived evidence during sealing");break;
      }
      const std::string color_frame_sha=hexdigest(color_bytes.data(),RGB);
      const std::string bgra_frame_sha=alias_all?color_frame_sha:hexdigest(bgra_bytes.data(),RGB);
      const std::string depth_frame_sha=hexdigest(depth_bytes.data(),DEPTH);
      const std::string ir_frame_sha=hexdigest(ir_bytes.data(),DEPTH);
      color_digest.update(color_bytes.data(),RGB);
      if(!alias_all)bgra_digest.update(bgra_bytes.data(),RGB);
      depth_digest.update(depth_bytes.data(),DEPTH);
      ir_digest.update(ir_bytes.data(),DEPTH);
      std::ostringstream entry;
      entry << "{\"index\":" << i << ",\"byte_offset\":" << (i*RGB)
            << ",\"bytes\":" << RGB << ",\"sha256_bgra\":\"" << bgra_frame_sha
            << "\",\"stream_sha256\":{\"color_bgra\":\"" << bgra_frame_sha
            << "\",\"color_device\":\"" << color_frame_sha
            << "\",\"depth_native\":\"" << depth_frame_sha
            << "\",\"ir_native\":\"" << ir_frame_sha << "\"},"
            << "\"zstd_record\":{"
            << "\"color_device\":["<<compressed_positions_[i][0][0]<<","<<compressed_positions_[i][0][1]<<"],"
            << "\"color_bgra\":["<<compressed_positions_[i][1][0]<<","<<compressed_positions_[i][1][1]<<"],"
            << "\"depth_native\":["<<compressed_positions_[i][2][0]<<","<<compressed_positions_[i][2][1]<<"],"
            << "\"ir_native\":["<<compressed_positions_[i][3][0]<<","<<compressed_positions_[i][3][1]<<"]},"
            << stored_metadata_[i] << "}\n";
      const std::string line=entry.str();
      journal.write(line.data(),line.size());
      if(!journal){fail("frame index sealing write failed");break;}
      journal_digest.update(line.data(),line.size());
    }
    journal.flush();journal.close();
    if(!journal)fail("frame index sealing flush failed");
    std::array<std::string,4> hashes;
    hashes[0]=hex_digest(color_digest.finish());
    hashes[1]=alias_all?hashes[0]:hex_digest(bgra_digest.finish());
    hashes[2]=hex_digest(depth_digest.finish());
    hashes[3]=hex_digest(ir_digest.finish());
    const std::string index_hash=hex_digest(journal_digest.finish());
    const auto kt_seal_end=std::chrono::steady_clock::now();
    std::ofstream summary(root_+"/native_writer_summary.json",std::ios::out|std::ios::trunc);
    summary << "{\"storage_codec\":\"zstd-frame-v1\",\"frames\":" << written_ << ",\"queue_overflow_frames\":" << overflow_
            << ",\"failed_writes\":" << (error_.empty()?0:1)
            << ",\"peak_queue\":" << peak_ << ",\"queue_capacity\":" << capacity_
            << ",\"index_sha256\":\""<<index_hash<<"\",\"stream_sha256\":{"
            << "\"color_bgra\":\""<<hashes[1]<<"\",\"color_device\":\""<<hashes[0]
            <<"\",\"depth_native\":\""<<hashes[2]<<"\",\"ir_native\":\""<<hashes[3]
            <<"\"},\"color_bgra_storage\":\""<<(alias_all?"HARDLINK_IDENTICAL_NATIVE":"INDEPENDENT")
            <<"\",\"status\":\""<<((error_.empty()&&overflow_==0&&written_)?"COMPLETE":"INCOMPLETE")<<"\"}\n";
    summary.close();
    if (!summary) fail("native writer summary publication failed");
    {
      const auto kt_timing_publish_begin=std::chrono::steady_clock::now();
      std::ofstream timing(root_+"/writer_timing.json",std::ios::out|std::ios::trunc);
      timing << "{\"schema\":\"kinecttrace.native_writer_timing.v1\","
             << "\"frames\":" << written_
             << ",\"async_io_join_wait_ms\":" << (std::chrono::duration_cast<std::chrono::nanoseconds>(kt_io_join_end-kt_io_join_begin).count()/1e6)
             << ",\"seal_before_summary_ms\":" << (std::chrono::duration_cast<std::chrono::nanoseconds>(kt_seal_end-kt_flush_begin).count()/1e6)
             << ",\"summary_publication_ms\":" << (std::chrono::duration_cast<std::chrono::nanoseconds>(kt_timing_publish_begin-kt_seal_end).count()/1e6) << ",\"overflows\":" << overflow_
             << ",\"submit_total_ms\":" << (submit_ns_.load()/1e6)
             << ",\"comparison_total_ms\":" << (comparison_ns_.load()/1e6)
             << ",\"frame_copy_total_ms\":" << (copy_ns_.load()/1e6)
             << ",\"queue_wait_total_ms\":" << (queue_wait_ns_.load()/1e6)
             << ",\"compression_total_ms\":" << (compression_ns_.load()/1e6)
             << ",\"color_device_compression_total_ms\":" << (color_compression_ns_.load()/1e6)
             << ",\"depth_native_compression_total_ms\":" << (depth_compression_ns_.load()/1e6)
             << ",\"ir_native_compression_total_ms\":" << (ir_compression_ns_.load()/1e6)
             << ",\"color_bgra_compression_total_ms\":" << (bgra_compression_ns_.load()/1e6)
             << ",\"stream_write_total_ms\":" << (disk_write_ns_.load()/1e6)
             << ",\"buffer_reuse_frames\":" << buffer_reuse_frames_.load()
             << ",\"buffer_grow_frames\":" << buffer_grow_frames_.load()
             << ",\"full_color_compare_frames\":" << full_color_compare_frames_.load()
             << ",\"worker_total_ms\":" << (worker_ns_.load()/1e6)
             << "}\n";
      timing.close();
      if(!timing) fail("writer timing journal publication failed");
    }
  }
  std::vector<std::array<std::array<uint64_t,2>,4>> compressed_positions_; // color_device,color_bgra,depth,ir
  std::string root_;
  unsigned capacity_;
  mutable std::mutex mutex_;
  std::condition_variable cv_;
  std::deque<FrameSet> queue_;
  // KINECTTRACE_RECYCLE_FRAME_BUFFERS_V1
  std::deque<FrameSet> free_;
  std::atomic<uint64_t> submit_ns_{0},comparison_ns_{0},copy_ns_{0};
  std::atomic<uint64_t> queue_wait_ns_{0},disk_write_ns_{0},worker_ns_{0},compression_ns_{0};
  std::atomic<uint64_t> buffer_reuse_frames_{0},buffer_grow_frames_{0},full_color_compare_frames_{0};
  std::atomic<uint64_t> color_compression_ns_{0},depth_compression_ns_{0},
      ir_compression_ns_{0},bgra_compression_ns_{0};
  unsigned pending_=0, peak_=0;
  uint64_t overflow_=0, written_=0;
  bool stopping_=false, ready_=false;
  std::string error_;
  std::thread worker_;
  std::ofstream native_,depth_,ir_,index_;
  std::vector<std::string> stored_metadata_;
};
} // namespace

// KINECTTRACE_MEMORY_TIMING_REPAIR_V1: stable read-only native capability; queue limit still enforced in constructor.
extern "C" LIBFREENECT2_API unsigned kinecttrace_native_writer_max_queue_capacity() { return 64u; }
extern "C" LIBFREENECT2_API void* kinecttrace_native_writer_open(const char* folder,unsigned capacity) {
  if(!folder)return nullptr;
  auto* writer=new NativeDecodedWriter(folder,capacity);
  if(!writer->ready()){delete writer;return nullptr;}
  return writer;
}
extern "C" LIBFREENECT2_API int kinecttrace_native_writer_submit(
    void* handle,const void* bgra,size_t bgra_len,
    const void* color,size_t color_len,
    const void* depth,size_t depth_len,
    const void* ir,size_t ir_len,
    int alias,const char* metadata,unsigned length) {
  if(!handle)return -1;
  return static_cast<NativeDecodedWriter*>(handle)->submit(
    bgra,bgra_len,color,color_len,depth,depth_len,ir,ir_len,alias!=0,metadata,length);
}
extern "C" LIBFREENECT2_API int kinecttrace_native_writer_close(void* handle) {
  if(!handle)return -1;
  return static_cast<NativeDecodedWriter*>(handle)->close()?1:0;
}
extern "C" LIBFREENECT2_API unsigned kinecttrace_native_writer_status(
    void* handle,char* dest,unsigned limit) {
  if(!handle||!dest||!limit)return 0;
  const std::string s=static_cast<NativeDecodedWriter*>(handle)->stats_json();
  if(s.size()+1>limit)return 0;
  std::memcpy(dest,s.c_str(),s.size()+1);
  return static_cast<unsigned>(s.size());
}
extern "C" LIBFREENECT2_API void kinecttrace_native_writer_destroy(void* handle) {
  delete static_cast<NativeDecodedWriter*>(handle);
}
