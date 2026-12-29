"""Native bounded evidence recording adapter; consumes existing KinectCamera buffers.

Capture backend uses the existing native bridge reader. No Python full-frame copies, per-frame hashes or disk writes.
The native writer is an opt-in extension of libfreenect2 RecordingWriter.
"""
from __future__ import annotations

import ctypes as ct
import hashlib
import json
import math
import os
import statistics
from pathlib import Path


class NativeHardwareEvidenceWriter:
    STREAMS = ("color_bgra", "color_device", "depth_native", "ir_native")

    def __init__(self, folder, calibration, source_bridge_sha256, capacity=16):
        self.folder = Path(folder)
        self.calibration = calibration
        self.bridge_sha256 = source_bridge_sha256
        # Resolve the exact loaded instrumented library, not an unrelated system build.
        # This is a Linux SDK capability; fail closed on ambiguity.
        loaded = set()
        for line in Path("/proc/self/maps").read_text().splitlines():
            name = line.split()[-1]
            if "libfreenect2.so.0.4" in Path(name).name and Path(name).is_file():
                loaded.add(str(Path(name).resolve()))
        if len(loaded) != 1:
            raise RuntimeError("Cannot uniquely identify loaded native Kinect driver: " + repr(sorted(loaded)))
        self.native_driver_path = next(iter(loaded))
        self.native_driver_sha256 = hashlib.sha256(Path(self.native_driver_path).read_bytes()).hexdigest()
        self.lib = ct.CDLL(self.native_driver_path)
        if not hasattr(self.lib, "kinecttrace_native_writer_open"):
            raise RuntimeError("Driver does not expose native KinectTrace RecordingWriter extension")
        self.lib.kinecttrace_native_writer_open.argtypes = [ct.c_char_p, ct.c_uint]
        self.lib.kinecttrace_native_writer_open.restype = ct.c_void_p
        self.lib.kinecttrace_native_writer_submit.argtypes = [
            ct.c_void_p, ct.c_void_p, ct.c_size_t,
            ct.c_void_p, ct.c_size_t,
            ct.c_void_p, ct.c_size_t,
            ct.c_void_p, ct.c_size_t,
            ct.c_int, ct.c_char_p, ct.c_uint,
        ]
        self.lib.kinecttrace_native_writer_submit.restype = ct.c_int
        self.lib.kinecttrace_native_writer_close.argtypes = [ct.c_void_p]
        self.lib.kinecttrace_native_writer_close.restype = ct.c_int
        self.lib.kinecttrace_native_writer_destroy.argtypes = [ct.c_void_p]
        self.lib.kinecttrace_native_writer_destroy.restype = None
        self.lib.kinecttrace_native_writer_status.argtypes = [ct.c_void_p, ct.c_void_p, ct.c_uint]
        self.lib.kinecttrace_native_writer_status.restype = ct.c_uint
        self.handle = self.lib.kinecttrace_native_writer_open(
            os.fsencode(str(self.folder)), int(capacity))
        if not self.handle:
            raise RuntimeError("Native evidence writer could not create a new archive directory")
        self.submit_failures = 0
        self.metadata_rejections = 0
        self.metadata_errors = []
        self._closed = False

    def submit(self, camera, host_ns):
        if self._closed:
            raise RuntimeError("Native evidence writer already closed")
        # ctypes forwards numpy's existing raw buffers to C++, with no tobytes() copies.
        meta = {name: getattr(camera.meta, name) for name, _ in type(camera.meta)._fields_}
        # Frame-level forensic contract is enforced AT ACQUISITION, before writing.
        # Retain every sensor-reported value; reject missing/invalid metadata, never
        # manufacture zeros/defaults or silently write a frame without attribution.
        required = ('size', 'version', 'color_seq', 'depth_seq', 'ir_seq',
                    'color_timestamp', 'depth_timestamp', 'ir_timestamp',
                    'color_arrival_us', 'depth_arrival_us', 'ir_arrival_us',
                    'color_exposure', 'color_gain', 'color_gamma', 'color_format')
        invalid = []
        for key in required:
            value = meta.get(key)
            if value is None or isinstance(value, bool):
                invalid.append(key)
            elif key in ('color_exposure', 'color_gain', 'color_gamma'):
                if not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                    invalid.append(key)
            elif not isinstance(value, int) or value < 0:
                invalid.append(key)
        if meta.get('version') != 1 or meta.get('size') != ct.sizeof(type(camera.meta)):
            invalid.append('frame_evidence_abi')
        if invalid:
            self.metadata_rejections += 1
            self.metadata_errors.append({'capture_monotonic_ns': int(host_ns), 'fields': invalid})
            raise RuntimeError('Kinect hardware frame metadata missing/invalid: ' + ', '.join(invalid))
        meta.update({
            "capture_return_monotonic_ns": int(host_ns),
            "metadata_schema": "kinecttrace.frame_evidence.v1",
        })
        # Metadata appended to the native index object after the four stream hashes.
        payload = json.dumps(meta, separators=(",", ":"), allow_nan=False)[1:-1].encode()
        result = self.lib.kinecttrace_native_writer_submit(
            self.handle, camera.bgra.ctypes.data, camera.bgra.nbytes,
            camera.source_color.ctypes.data, camera.source_color.nbytes,
            camera.source_depth.ctypes.data, camera.source_depth.nbytes,
            camera.source_ir.ctypes.data, camera.source_ir.nbytes,
            0, payload, len(payload))
        if result != 1:
            self.submit_failures += 1
            # Do not obstruct V7's pulse processing; native error is recorded
            # and the final evidence acceptance must fail if ANY frame was lost.

    def finish(self):
        if self._closed:
            raise RuntimeError("Native evidence writer already finalized")
        self._closed = True
        result = self.lib.kinecttrace_native_writer_close(self.handle)
        buf = ct.create_string_buffer(8192)
        count = self.lib.kinecttrace_native_writer_status(self.handle, buf, len(buf))
        try:
            stats = json.loads(buf.value[:count]) if count else {}
            summary = json.loads((self.folder / "native_writer_summary.json").read_text())
        finally:
            self.lib.kinecttrace_native_writer_destroy(self.handle)
            self.handle = None
        status = "COMPLETE" if result == 1 and not self.submit_failures and not self.metadata_rejections and summary["status"] == "COMPLETE" else "INCOMPLETE"
        continuity = {key: 0 for key in ("color_seq", "depth_seq", "ir_seq")}
        last = {}
        host_intervals_s = []
        last_ns = None
        with (self.folder / "frames.ndjson").open(encoding="utf-8") as source:
            for line in source:
                item = json.loads(line)
                for key in continuity:
                    value = item.get(key)
                    if isinstance(value, int):
                        if key in last and value > last[key]:
                            continuity[key] += max(0, value - last[key] - 1)
                        last[key] = value
                ns = item.get("capture_return_monotonic_ns")
                if isinstance(ns, int):
                    if last_ns is not None and ns > last_ns:
                        host_intervals_s.append((ns - last_ns) / 1e9)
                    last_ns = ns
        delivered_fps = (1 / statistics.median(host_intervals_s)) if host_intervals_s else None
        manifest = {
            "schema": "kinecttrace.rgb_evidence.v1", "status": status,
            "storage_codec": summary.get("storage_codec", "raw"),
            "stream_files": {name: name + ".frames.zst" for name in self.STREAMS},
            "record_layout": "uint64_le compressed length, followed by one Zstandard frame",
            "hash_semantics": "stream_sha256 and per-frame hashes are of original uncompressed bytes",
            "frames": summary["frames"], "bytes_per_frame": 1920 * 1080 * 4,
            "queue_overflow_frames": summary["queue_overflow_frames"],
            "failed_writes": summary["failed_writes"],
            "submit_failures": self.submit_failures,
            "metadata_rejections": self.metadata_rejections,
            "metadata_errors": self.metadata_errors,
            "peak_queue": summary["peak_queue"],
            "missing_source_sequence_values": continuity,
            "median_delivered_fps": delivered_fps,
            "queue_capacity": summary["queue_capacity"],
            "native_writer": "libfreenect2 RecordingWriter extension: bounded nonblocking decoded frame sets",
            "backpressure_events": 0, "backpressure_seconds": 0.0,
            "index_sha256": summary["index_sha256"],
            "stream_sha256": summary["stream_sha256"],
            "color_bgra_storage": summary["color_bgra_storage"],
            "native_bridge_sha256": self.bridge_sha256,
            "native_driver_sha256": self.native_driver_sha256,
            "native_driver_path": self.native_driver_path,
            "calibration": self.calibration,
            "source_preservation": "Decoded Kinect source pixels, no ROI, no annotations",
            "color_bgra_note": "OpenCV BGRX; source color bytes preserved independently unless identical",
            "depth_native_note": "Unregistered 512x424 float depth millimeters",
            "ir_native_note": "Unregistered 512x424 float infrared samples",
            "capture_return_timebase": "Host CLOCK_MONOTONIC after frame listener return",
            "limits": "Loss-free delivery cannot be claimed without frame-sequence reconciliation",
            "errors": [] if status == "COMPLETE" else [stats.get("error", "native acquisition incomplete")],
        }
        (self.folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        print("KINECTTRACE NATIVE EVIDENCE | MEASURED", flush=True)
        print("  Frame sets:", manifest["frames"], "overflow:", manifest["queue_overflow_frames"], flush=True)
        print("  Peak queue:", manifest["peak_queue"], "failures:", manifest["failed_writes"], flush=True)
        print("  Median delivered FPS:", round(delivered_fps, 2) if delivered_fps else "NOT_MEASURED", flush=True)
        print("  Internal sequence gaps:", continuity, flush=True)
        print("  Archive:", status, flush=True)
        return status
