// KinectTrace: extract one actual decoded Kinect v2 depth frame (512x424 Float mm).
// Read-only replay. No fake depth, smoothing, registration, or RGB inference.
// Compile against user's existing libfreenect2-metal build (see README).
#include <libfreenect2/libfreenect2.hpp>
#include <libfreenect2/frame_listener.hpp>
#include <libfreenect2/packet_pipeline.h>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <thread>

class DepthListener : public libfreenect2::FrameListener {
 public:
  DepthListener(uint32_t wanted, const std::string& destination)
      : wanted_(wanted), destination_(destination) {}
  bool onNewFrame(libfreenect2::Frame::Type type, libfreenect2::Frame* frame) override {
    if (done_ || type != libfreenect2::Frame::Depth || frame == nullptr || frame->timestamp != wanted_)
      return false;
    if (!frame->data || frame->width != 512 || frame->height != 424 ||
        frame->bytes_per_pixel != 4 || frame->format != libfreenect2::Frame::Float) {
      error_ = true;
      done_ = true;
      return false;
    }
    // libfreenect2 Float depth is native millimeters. Keep original 32-bit samples.
    std::ofstream output(destination_, std::ios::binary | std::ios::trunc);
    if (!output) { error_ = true; done_ = true; return false; }
    output.write(reinterpret_cast<const char*>(frame->data), 512 * 424 * 4);
    if (!output) error_ = true;
    done_ = true;
    return false; // Replay owns frame.
  }
  bool done() const { return done_.load(); }
  bool ok() const { return done_.load() && !error_.load(); }
 private:
  const uint32_t wanted_;
  const std::string destination_;
  std::atomic<bool> done_{false};
  std::atomic<bool> error_{false};
};

int main(int argc, char** argv) {
  if (argc != 5) {
    std::cerr << "usage: kinecttrace_depth_export RECORDING DEPTH_TIMESTAMP_TICKS OUTPUT.f32 TIMEOUT_SECONDS\n";
    return 2;
  }
  try {
    const unsigned long long value = std::stoull(argv[2]);
    if (value > UINT32_MAX) throw std::runtime_error("Invalid depth timestamp");
    const int timeout = std::stoi(argv[4]);
    if (timeout < 1 || timeout > 600) throw std::runtime_error("Invalid timeout");
    libfreenect2::Freenect2Replay replay;
    libfreenect2::Freenect2Device* device = replay.openRecording(
        argv[1], new libfreenect2::CpuPacketPipeline(), libfreenect2::ReplayOptions());
    if (!device) throw std::runtime_error("Cannot open original recording");
    DepthListener listener(static_cast<uint32_t>(value), argv[3]);
    device->setIrAndDepthFrameListener(&listener);
    // Exactly the requested recorded depth frame; RGB decoding unnecessary.
    if (!device->startStreams(false, true)) {
      device->close();
      throw std::runtime_error("Cannot start native depth replay");
    }
    const auto began = std::chrono::steady_clock::now();
    while (!listener.done()) {
      std::this_thread::sleep_for(std::chrono::milliseconds(50));
      if (std::chrono::duration_cast<std::chrono::seconds>(
              std::chrono::steady_clock::now() - began).count() >= timeout) break;
    }
    device->stop();
    device->close();
    if (!listener.ok()) throw std::runtime_error("Target depth frame not returned or invalid");
    std::cout << "DEPTH_EXPORTED timestamp=" << value << " width=512 height=424 unit=mm\n";
    return 0;
  } catch (const std::exception& e) {
    std::cerr << "ERROR: " << e.what() << "\n";
    return 1;
  }
}
