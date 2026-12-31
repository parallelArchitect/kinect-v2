#pragma once
// KinectTrace: allocation-free, single-thread-owned RGB delivered-FPS watchdog.
// Clock: host steady-clock nanoseconds. Call on_frame for each delivered RGB frame,
// poll while waiting for frames, and honor STOP by gracefully finalizing writer.
// Does not touch libfreenect2, V7, or camera settings.
#include <array>
#include <cstddef>
#include <cstdint>

namespace kinecttrace {

enum class FpsDecision { WARMUP, PASS, STOP_LOW_FPS, STOP_FRAME_STALL, STOP_BAD_CLOCK, WARN_LOW_FPS };

struct FpsWatchdogConfig {
  double minimum_fps = 27.0;
  bool warn_only_low_fps = false; // Opt-in; stalls and bad clocks still stop
  std::uint64_t warmup_ns = 2'000'000'000ULL;
  std::uint64_t window_ns = 2'000'000'000ULL;
  std::uint64_t stall_ns = 750'000'000ULL;
};

struct FpsWatchdogReport {
  FpsDecision decision = FpsDecision::WARMUP;
  double measured_fps = 0.0;
  std::size_t window_frames = 0;
  std::uint64_t window_span_ns = 0;
  std::uint64_t last_frame_ns = 0;
  std::uint64_t observed_frames = 0;
};

class FpsWatchdog {
 public:
  explicit FpsWatchdog(FpsWatchdogConfig cfg = {}) : config_(cfg) {}

  void reset(std::uint64_t started_ns) noexcept {
    head_ = 0; size_ = 0; started_ns_ = started_ns; last_ns_ = 0;
    observed_ = 0; wait_ns_ = 0; decision_ = FpsDecision::WARMUP;
  }

  FpsWatchdogReport on_frame(std::uint64_t host_ns) noexcept {
    if (stopped()) return snapshot();
    if (host_ns < started_ns_ || (last_ns_ && host_ns <= last_ns_)) {
      decision_ = FpsDecision::STOP_BAD_CLOCK;
      return snapshot();
    }
    last_ns_ = host_ns;
    wait_ns_ = 0; // A new sensor frame ends an actual wait stall.
    ++observed_;
    // Fixed capacity supports up to 127.5 frames/s in a 2-s window.
    if (size_ == times_.size()) { head_ = (head_ + 1) % times_.size(); --size_; }
    times_[(head_ + size_) % times_.size()] = host_ns;
    ++size_;
    while (size_ > 1 && host_ns - times_[head_] > config_.window_ns) {
      head_ = (head_ + 1) % times_.size(); --size_;
    }
    if (host_ns - started_ns_ < config_.warmup_ns) return snapshot();
    FpsWatchdogReport r = snapshot();
    // The window needs sufficient coverage to avoid a spurious high FPS from a
    // small cluster of frames after a long gap. Poll detects actual stalls.
    if (r.window_frames < 2 || r.window_span_ns < config_.window_ns / 2) {
      decision_ = FpsDecision::STOP_LOW_FPS;
    } else {
      decision_ = r.measured_fps + 1e-7 < config_.minimum_fps
                   ? FpsDecision::STOP_LOW_FPS : FpsDecision::PASS;
    }
    if (config_.warn_only_low_fps && decision_ == FpsDecision::STOP_LOW_FPS)
      decision_ = FpsDecision::WARN_LOW_FPS;
    return snapshot();
  }

  // KINECTTRACE_WATCHDOG_COMPLETE_FIX_V2: only time spent blocked in waitForNewFrame counts as a stall.
  // Inference/ROI time between calls is not camera wait time.
  FpsWatchdogReport on_wait_timeout(std::uint64_t elapsed_ns) noexcept {
    if (stopped()) return snapshot();
    if (UINT64_MAX - wait_ns_ < elapsed_ns) wait_ns_ = UINT64_MAX;
    else wait_ns_ += elapsed_ns;
    // Give the camera up to warmup_ns of actual wait time for its first frame.
    const std::uint64_t limit = observed_ == 0 ? config_.warmup_ns : config_.stall_ns;
    if (wait_ns_ >= limit) decision_ = FpsDecision::STOP_FRAME_STALL;
    return snapshot();
  }

  FpsWatchdogReport poll(std::uint64_t now_ns) noexcept {
    if (stopped()) return snapshot();
    if (now_ns < started_ns_ || (last_ns_ && now_ns < last_ns_)) {
      decision_ = FpsDecision::STOP_BAD_CLOCK;
    } else if (now_ns - (last_ns_ ? last_ns_ : started_ns_) >= config_.stall_ns) {
      decision_ = FpsDecision::STOP_FRAME_STALL;
    }
    return snapshot();
  }

  bool stopped() const noexcept {
    return decision_ == FpsDecision::STOP_LOW_FPS ||
           decision_ == FpsDecision::STOP_FRAME_STALL ||
           decision_ == FpsDecision::STOP_BAD_CLOCK;
  }

  FpsWatchdogReport snapshot() const noexcept {
    FpsWatchdogReport r;
    r.decision = decision_;
    r.window_frames = size_;
    r.last_frame_ns = last_ns_;
    r.observed_frames = observed_;
    if (size_ >= 2) {
      const auto newest = times_[(head_ + size_ - 1) % times_.size()];
      r.window_span_ns = newest - times_[head_];
      if (r.window_span_ns) r.measured_fps = (size_ - 1) * 1e9 / r.window_span_ns;
    }
    return r;
  }
 private:
  FpsWatchdogConfig config_;
  std::array<std::uint64_t, 256> times_{};
  std::size_t head_ = 0, size_ = 0;
  std::uint64_t started_ns_ = 0, last_ns_ = 0, observed_ = 0, wait_ns_ = 0;
  FpsDecision decision_ = FpsDecision::WARMUP;
};
} // namespace kinecttrace
