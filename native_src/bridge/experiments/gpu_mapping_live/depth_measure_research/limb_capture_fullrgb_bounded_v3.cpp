
#include <libfreenect2/libfreenect2.hpp>
#include <libfreenect2/frame_listener_impl.h>
#include "kinecttrace_independent_streams.hpp"
#include <libfreenect2/packet_pipeline.h>
#include <libfreenect2/registration.h>
#include <memory>
#include <cstdio>
#include <cstring>
#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <chrono>
#include <cmath>
#include "../../../tools/native/fps_watchdog/kinecttrace_fps_watchdog.hpp"
// KINECTTRACE_FPS_WATCHDOG_NATIVE_V1
namespace lf = libfreenect2;
namespace kt = kinecttrace_queue_fix;

// Reuse the same camera GET commands and driver statistics as KinectCapture.
// These are read-only observations; they do not set exposure or white balance.
static uint64_t monotonic_ns() {
    return static_cast<uint64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count());
}
static bool write_readbacks(lf::Freenect2Device* device, const char* phase) {
    const char* path = std::getenv("KINECTTRACE_HARDWARE_READBACKS_JSONL");
    if (!path || !*path) return true; // Only enabled for instrumented captures.
    std::ofstream out(path, std::ios::app | std::ios::binary);
    if (!out) return false;
    struct Setting { const char* name; unsigned id; };
    const Setting settings[] = {
        {"integration_time", 2}, {"red_channel_gain", 14},
        {"green_channel_gain", 15}, {"blue_channel_gain", 16},
        {"exposure_time_ms", 18}, {"digital_gain", 20},
        {"analog_gain", 22}, {"exposure_compensation", 24},
        {"acs", 26}, {"exposure_mode", 80}
    };
    for (const auto& setting : settings) {
        uint32_t value = 0;
        const uint64_t start = monotonic_ns();
        const bool valid = device->tryGetColorSetting(
            static_cast<lf::ColorSettingCommandType>(setting.id), value);
        const uint64_t end = monotonic_ns();
        out << "{\"event\":\"camera_readback\",\"phase\":\"" << phase
            << "\",\"setting\":\"" << setting.name
            << "\",\"command_id\":" << setting.id
            << ",\"start_monotonic_ns\":" << start
            << ",\"end_monotonic_ns\":" << end
            << ",\"status\":\"" << (valid ? "VALID_RESPONSE" : "FAILED_OR_INVALID") << "\"";
        if (valid) out << ",\"value_bits\":" << value;
        out << "}\n";
    }
    const lf::DeviceRuntimeStatistics stats = device->getRuntimeStatistics();
    const lf::StreamRuntimeStatistics* streams[] = {&stats.color, &stats.ir, &stats.depth};
    const char* names[] = {"color", "ir", "depth"};
    for (int i = 0; i < 3; ++i) {
        const auto& v = *streams[i];
        out << "{\"event\":\"runtime_stream_statistics\",\"phase\":\"" << phase
            << "\",\"stream\":\"" << names[i]
            << "\",\"decoded_frames\":" << v.decoded_frames
            << ",\"status_error_frames\":" << v.status_error_frames
            << ",\"sequence_gaps\":" << v.sequence_gaps
            << ",\"last_sequence\":" << v.last_sequence
            << ",\"last_device_timestamp\":" << v.last_device_timestamp
            << ",\"last_arrival_timestamp_us\":" << v.last_arrival_timestamp_us << "}\n";
    }
    out << "{\"event\":\"runtime_device_statistics\",\"phase\":\"" << phase
        << "\",\"start_attempts\":" << stats.start_attempts
        << ",\"successful_starts\":" << stats.successful_starts
        << ",\"stop_calls\":" << stats.stop_calls
        << ",\"disconnect_events\":" << stats.disconnect_events
        << ",\"transfer_stall_events\":" << stats.transfer_stall_events << "}\n";
    out.flush();
    return out.good();
}

struct Capture {
    lf::Freenect2 context;
    lf::Freenect2Device* device = nullptr;
    std::unique_ptr<lf::SyncMultiFrameListener> listener;
    std::unique_ptr<lf::TimestampAlignedFrameListener> bounded_listener;
    std::unique_ptr<kt::IndependentStreamRecorder> independent_recorder;
    std::unique_ptr<kt::EvidenceTeeListener> independent_tee;
    std::unique_ptr<lf::Registration> registration;
    std::unique_ptr<lf::Frame> depth, color;
    bool started = false;
    bool evidence = false;
    // One owner; no heap allocation or additional USB reader.
    bool fps_watchdog_enabled = false;
    bool fps_watchdog_started = false;
    kinecttrace::FpsWatchdog fps_watchdog;
    kinecttrace::FpsWatchdogReport fps_last;

    ~Capture() {
        // KINECTTRACE_NATIVE_STOP_BEFORE_READBACKS_V1
        // The capture clock has elapsed: halt USB/frame streaming BEFORE
        // synchronous forensic readback queries and archive finalization.
        if (device) {
            if (started) {
                const uint64_t stop_begin_ns = monotonic_ns();
                device->stop();
                const uint64_t stop_end_ns = monotonic_ns();
                std::fprintf(stdout,
                    "KINECTTRACE_CAMERA_STREAM_STOPPED | begin_monotonic_ns=%llu | end_monotonic_ns=%llu\n",
                    static_cast<unsigned long long>(stop_begin_ns),
                    static_cast<unsigned long long>(stop_end_ns));
                std::fflush(stdout);
            }
            // This event is AFTER the stream is stopped, not before it.
            if (independent_recorder) independent_recorder->finish();
            if (started && evidence) write_readbacks(device, "after_stop");
            device->close();
            std::fprintf(stdout, "KINECTTRACE_CAMERA_DEVICE_CLOSED | OK\n");
            std::fflush(stdout);
        }
    }
};

static void* open_impl(float* k, char* error, int n, bool evidence) {
    try {
        std::unique_ptr<Capture> c(new Capture());
        c->evidence = evidence;
        const char* enabled = std::getenv("KINECTTRACE_FPS_WATCHDOG_ENABLE");
        c->fps_watchdog_enabled = evidence && enabled && std::strcmp(enabled, "1") == 0;
        // Disabled unless explicitly enabled by the research acceptance launcher.
        if (c->fps_watchdog_enabled) {
            kinecttrace::FpsWatchdogConfig cfg;
            const char* value = std::getenv("KINECTTRACE_FPS_MINIMUM");
            if (value && *value) {
                char* end = nullptr;
                const double parsed = std::strtod(value, &end);
                if (!end || *end || !std::isfinite(parsed) || parsed < 1.0 || parsed > 120.0) {
                    std::snprintf(error, n, "Invalid KINECTTRACE_FPS_MINIMUM (1..120)");
                    return nullptr;
                }
                cfg.minimum_fps = parsed;
            }
            const char* warn = std::getenv("KINECTTRACE_FPS_WARN_ONLY");
            cfg.warn_only_low_fps = warn && std::strcmp(warn, "1") == 0;
            c->fps_watchdog = kinecttrace::FpsWatchdog(cfg);
        }
        if (c->context.enumerateDevices() == 0) {
            snprintf(error,n,"Kinect v2 not found");
            return nullptr;
        }

        c->device = c->context.openDefaultDevice(
            new lf::OpenGLPacketPipeline());

        if (!c->device) {
            snprintf(error,n,"Kinect open failed");
            return nullptr;
        }

        // Experimental path only; the known-good default remains unchanged.
        const char* opt = std::getenv("KINECTTRACE_PULSE_BOUNDED_LISTENER");
        const bool bounded = evidence && opt && opt[0] == '1' && opt[1] == '\0';
        const unsigned int types = lf::Frame::Color | lf::Frame::Depth |
            (evidence ? lf::Frame::Ir : 0);
        if (bounded) {
            // The independent tee binds SyncMultiFrameListener; refuse mismatch.
            const char* tee = std::getenv("KINECTTRACE_INDEPENDENT_STREAM_DIR");
            if (tee && *tee) {
                std::snprintf(error, n, "Bounded mode incompatible with independent tee");
                return nullptr;
            }
            // 300 ticks = 37.5 ms; bound CPU alignment search to 4^3.
            c->bounded_listener.reset(
                new lf::TimestampAlignedFrameListener(types, 300u, 4u));
        } else {
            c->listener.reset(new lf::SyncMultiFrameListener(types));
        }

        // KINECTTRACE_INDEPENDENT_CALLBACK_TEE_V1
        // Opt-in *additional* independent forensic archive, not a replacement
        // for the live pulse SyncMultiFrameListener or legacy evidence writer.
        if (evidence) {
            const char* output = std::getenv("KINECTTRACE_INDEPENDENT_STREAM_DIR");
            if (output && *output) {
                c->independent_recorder.reset(new kt::IndependentStreamRecorder(output));
                c->independent_tee.reset(new kt::EvidenceTeeListener(
                    *c->listener, *c->independent_recorder));
            }
        }
        lf::FrameListener* active_listener = c->bounded_listener
            ? static_cast<lf::FrameListener*>(c->bounded_listener.get())
            : (c->independent_tee
                ? static_cast<lf::FrameListener*>(c->independent_tee.get())
                : static_cast<lf::FrameListener*>(c->listener.get()));
        c->device->setColorFrameListener(active_listener);
        c->device->setIrAndDepthFrameListener(active_listener);

        if (!c->device->start()) {
            snprintf(error,n,"Kinect start failed");
            return nullptr;
        }
        c->started = true;
        if (evidence) {
            const char* p0_path = std::getenv("KINECTTRACE_CALIBRATION_P0_BIN");
            if (!p0_path || !*p0_path) {
                snprintf(error,n,"KinectTrace P0 destination required");
                return nullptr;
            }
            lf::CalibrationData calibration;
            if (!c->device->getCalibrationData(calibration) || calibration.p0_tables.empty()) {
                snprintf(error,n,"Factory P0 calibration read failed");
                return nullptr;
            }
            std::ofstream p0(p0_path, std::ios::binary | std::ios::trunc);
            if (!p0 || !p0.write(reinterpret_cast<const char*>(calibration.p0_tables.data()),
                                 static_cast<std::streamsize>(calibration.p0_tables.size()))) {
                snprintf(error,n,"Factory P0 calibration write failed");
                return nullptr;
            }
            p0.close();
            if (!p0) {
                snprintf(error,n,"Factory P0 calibration close failed");
                return nullptr;
            }
        }
        if (evidence && !write_readbacks(c->device, "after_start")) {
            snprintf(error,n,"Cannot persist camera readbacks");
            return nullptr;
        }

        auto ir = c->device->getIrCameraParams();
        auto rgb = c->device->getColorCameraParams();

        if (!(ir.fx > 0 && ir.fy > 0)) {
            snprintf(error,n,"Invalid camera calibration");
            return nullptr;
        }

        k[0] = ir.fx;
        k[1] = ir.fy;
        k[2] = ir.cx;
        k[3] = ir.cy;

        c->registration.reset(new lf::Registration(ir,rgb));
        c->depth.reset(new lf::Frame(512,424,4));
        c->color.reset(new lf::Frame(512,424,4));

        return c.release();
    } catch (...) {
        snprintf(error,n,"Native initialization failed");
        return nullptr;
    }
}

extern "C" void* limb_open(float* k, char* error, int n) {
    return open_impl(k,error,n,false);
}
extern "C" void* limb_open_evidence(float* k, char* error, int n) {
    return open_impl(k,error,n,true);
}

// Stable C ABI. Source frames and all metadata are copied within the same
// SyncMultiFrameListener callback; there is no second USB sensor reader.
struct LimbFrameEvidenceV1 {
    uint32_t size, version;
    uint32_t color_seq, depth_seq, ir_seq;
    uint32_t color_format, color_timestamp, depth_timestamp, ir_timestamp;
    uint64_t color_arrival_us, depth_arrival_us, ir_arrival_us;
    float color_exposure, color_gain, color_gamma;
};
static int next_impl(
    void* ptr, unsigned char* bgra, float* depth,
    unsigned int* depth_seq, unsigned int* color_seq, int timeout,
    unsigned char* source_color, float* source_depth, float* source_ir,
    LimbFrameEvidenceV1* meta
) {
    if (!ptr) return -1;

    auto* c = static_cast<Capture*>(ptr);

    try {
        // KINECTTRACE_WATCHDOG_COMPLETE_FIX_V2: measure real wait duration, not time in Python.
        const std::uint64_t wait_start_ns = monotonic_ns();
        lf::FrameMap frames;
        const bool received = c->bounded_listener
            ? c->bounded_listener->waitForNewFrame(frames, timeout)
            : c->listener->waitForNewFrame(frames, timeout);
        if (!received) {
            if (c->fps_watchdog_enabled) {
                const std::uint64_t wait_end_ns = monotonic_ns();
                c->fps_last = c->fps_watchdog.on_wait_timeout(
                    wait_end_ns >= wait_start_ns ? wait_end_ns - wait_start_ns : 0);
                if (c->fps_watchdog.stopped()) return -20;
            }
            return 0;
        }

        struct Release {
            lf::SyncMultiFrameListener* listener;
            lf::TimestampAlignedFrameListener* bounded_listener;
            lf::FrameMap& frames;
            ~Release() {
                if (bounded_listener) bounded_listener->release(frames);
                else listener->release(frames);
            }
        } release{c->listener.get(),c->bounded_listener.get(),frames};

        auto rgb = frames[lf::Frame::Color];
        auto d = frames[lf::Frame::Depth];

        auto ir = c->evidence ? frames[lf::Frame::Ir] : nullptr;
        if (!rgb || !d || (c->evidence && !ir)) return -2;
        if (c->fps_watchdog_enabled) {
            // Native decoder host arrival timestamp, not the Python caller clock.
            // Missing timestamps fail explicitly rather than silently guessing.
            const std::uint64_t arrival_ns =
                static_cast<std::uint64_t>(rgb->arrival_timestamp_us) * 1000ULL;
            if (!c->fps_watchdog_started) {
                c->fps_watchdog.reset(arrival_ns);
                c->fps_watchdog_started = true;
            }
            c->fps_last = c->fps_watchdog.on_frame(arrival_ns);
            if (c->fps_watchdog.stopped()) return -20;
        }
        if (meta) {
            if (!c->evidence || !source_color || !source_depth || !source_ir ||
                meta->size != sizeof(LimbFrameEvidenceV1) || meta->version != 1)
                return -5;
            if (d->width != 512 || d->height != 424 ||
                ir->width != 512 || ir->height != 424 ||
                rgb->width != 1920 || rgb->height != 1080 ||
                rgb->bytes_per_pixel != 4 || d->bytes_per_pixel != 4 ||
                ir->bytes_per_pixel != 4) return -6;
            memcpy(source_color,rgb->data,1920u*1080u*4u);
            memcpy(source_depth,d->data,512u*424u*4u);
            memcpy(source_ir,ir->data,512u*424u*4u);
            meta->color_seq=rgb->sequence; meta->depth_seq=d->sequence; meta->ir_seq=ir->sequence;
            meta->color_format=static_cast<uint32_t>(rgb->format);
            meta->color_timestamp=rgb->timestamp; meta->depth_timestamp=d->timestamp;
            meta->ir_timestamp=ir->timestamp;
            meta->color_arrival_us=rgb->arrival_timestamp_us;
            meta->depth_arrival_us=d->arrival_timestamp_us;
            meta->ir_arrival_us=ir->arrival_timestamp_us;
            meta->color_exposure=rgb->exposure; meta->color_gain=rgb->gain;
            meta->color_gamma=rgb->gamma;
        }

        c->registration->apply(
            rgb,d,c->depth.get(),c->color.get(),true);

        // The original sensor RGB frame, not a depth-registered image.
        if (rgb->width != 1920 || rgb->height != 1080 ||
            (rgb->format != lf::Frame::BGRX && rgb->format != lf::Frame::RGBX)) return -4;
        if (rgb->format == lf::Frame::BGRX) {
            memcpy(bgra, rgb->data, 1920u*1080u*4u);
        } else {
            // Normalize RGBX to BGRX for OpenCV; preserve raw channel intensity.
            for (size_t i=0; i<1920u*1080u; ++i) {
                bgra[i*4+0] = rgb->data[i*4+2];
                bgra[i*4+1] = rgb->data[i*4+1];
                bgra[i*4+2] = rgb->data[i*4+0];
                bgra[i*4+3] = rgb->data[i*4+3];
            }
        }
        memcpy(depth,c->depth->data,512u*424u*sizeof(float));

        *depth_seq = static_cast<unsigned int>(d->sequence);
        *color_seq = static_cast<unsigned int>(rgb->sequence);

        return 1;
    } catch (...) {
        return -3;
    }
}

extern "C" int limb_next(
    void* ptr, unsigned char* bgra, float* depth,
    unsigned int* depth_seq, unsigned int* color_seq, int timeout) {
    return next_impl(ptr,bgra,depth,depth_seq,color_seq,timeout,
                     nullptr,nullptr,nullptr,nullptr);
}
extern "C" int limb_next_evidence(
    void* ptr, unsigned char* bgra, float* depth,
    unsigned int* depth_seq, unsigned int* color_seq, int timeout,
    unsigned char* source_color, float* source_depth, float* source_ir,
    LimbFrameEvidenceV1* meta) {
    return next_impl(ptr,bgra,depth,depth_seq,color_seq,timeout,
                     source_color,source_depth,source_ir,meta);
}
extern "C" int limb_get_calibration_json(void* ptr, char* out, int n) {
    if (!ptr || !out || n<=0) return -1;
    auto* c=static_cast<Capture*>(ptr);
    try {
        auto ir=c->device->getIrCameraParams();
        auto rgb=c->device->getColorCameraParams();
        auto serial=c->device->getSerialNumber();
        int written=snprintf(out,n,
            "{\"serial\":\"%s\",\"ir\":{\"fx\":%.9g,\"fy\":%.9g,\"cx\":%.9g,\"cy\":%.9g},"
            "\"color\":{\"fx\":%.9g,\"fy\":%.9g,\"cx\":%.9g,\"cy\":%.9g},"
            "\"white_balance_readback\":\"NOT_EXPOSED_BY_BRIDGE\"}",
            serial.c_str(),ir.fx,ir.fy,ir.cx,ir.cy,rgb.fx,rgb.fy,rgb.cx,rgb.cy);
        return written>=0 && written<n ? written : -2;
    } catch (...) { return -3; }
}
// Additive C ABI. Retains v2 evidence struct and existing exported symbols.
extern "C" int limb_fps_watchdog_report_json(void* ptr, char* out, int n) {
    if (!ptr || !out || n <= 0) return -1;
    auto* c = static_cast<Capture*>(ptr);
    const auto r = c->fps_last;
    const char* reason = "WARMUP";
    switch (r.decision) {
        case kinecttrace::FpsDecision::PASS: reason = "PASS"; break;
        case kinecttrace::FpsDecision::STOP_LOW_FPS: reason = "STOP_LOW_FPS"; break;
        case kinecttrace::FpsDecision::WARN_LOW_FPS: reason = "WARN_LOW_FPS"; break;
        case kinecttrace::FpsDecision::STOP_FRAME_STALL: reason = "STOP_FRAME_STALL"; break;
        case kinecttrace::FpsDecision::STOP_BAD_CLOCK: reason = "STOP_BAD_CLOCK"; break;
        default: break;
    }
    const int written = std::snprintf(out, static_cast<size_t>(n),
        "{\"reason\":\"%s\",\"measured_fps\":%.6f,\"window_frames\":%zu,"
        "\"window_span_ns\":%llu,\"last_frame_ns\":%llu,\"observed_frames\":%llu}",
        reason, r.measured_fps, r.window_frames,
        static_cast<unsigned long long>(r.window_span_ns),
        static_cast<unsigned long long>(r.last_frame_ns),
        static_cast<unsigned long long>(r.observed_frames));
    return written >= 0 && written < n ? written : -2;
}

extern "C" void limb_close(void* ptr) {
    delete static_cast<Capture*>(ptr);
}

extern "C" uint32_t limb_evidence_contract_version() { return 2u; }
