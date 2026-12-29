"""Kinect v2 capture from the validated native evidence bridge; independent of research scripts."""
from __future__ import annotations
import ctypes as ct
import json
import numpy as np
H, W = 1080, 1920
class FrameEvidenceV1(ct.Structure):
    _fields_ = [
        ('size', ct.c_uint32), ('version', ct.c_uint32),
        ('color_seq', ct.c_uint32), ('depth_seq', ct.c_uint32), ('ir_seq', ct.c_uint32),
        ('color_format', ct.c_uint32), ('color_timestamp', ct.c_uint32),
        ('depth_timestamp', ct.c_uint32), ('ir_timestamp', ct.c_uint32),
        ('color_arrival_us', ct.c_uint64), ('depth_arrival_us', ct.c_uint64),
        ('ir_arrival_us', ct.c_uint64), ('color_exposure', ct.c_float),
        ('color_gain', ct.c_float), ('color_gamma', ct.c_float),
    ]


class KinectCamera:
    def __init__(self, library, evidence=False):
        self.lib = ct.CDLL(str(library))
        self.lib.limb_open.argtypes = [ct.POINTER(ct.c_float), ct.c_void_p, ct.c_int]
        self.lib.limb_open.restype = ct.c_void_p
        self.lib.limb_next.argtypes = [ct.c_void_p, ct.c_void_p, ct.c_void_p,
                                      ct.POINTER(ct.c_uint32), ct.POINTER(ct.c_uint32), ct.c_int]
        self.lib.limb_next.restype = ct.c_int
        self.lib.limb_close.argtypes = [ct.c_void_p]
        self.lib.limb_close.restype = None
        self.evidence = evidence
        self.meta = FrameEvidenceV1()
        self.meta.size = ct.sizeof(FrameEvidenceV1)
        self.meta.version = 1
        if evidence:
            # Version check must precede opening the device.
            try:
                version_fn = self.lib.limb_evidence_contract_version
            except AttributeError as exc:
                raise RuntimeError('STALE_EVIDENCE_BRIDGE: v2 ABI missing') from exc
            version_fn.argtypes = []
            version_fn.restype = ct.c_uint32
            if version_fn() != 2:
                raise RuntimeError('UNSUPPORTED_EVIDENCE_BRIDGE_VERSION: expected v2')
            for name in ('limb_open_evidence', 'limb_next_evidence', 'limb_get_calibration_json'):
                if not hasattr(self.lib, name):
                    raise RuntimeError(f'Native evidence bridge ABI missing: {name}; install validated evidence bridge first')
            self.lib.limb_open_evidence.argtypes = self.lib.limb_open.argtypes
            self.lib.limb_open_evidence.restype = ct.c_void_p
            self.lib.limb_next_evidence.argtypes = self.lib.limb_next.argtypes + [
                ct.c_void_p,ct.c_void_p,ct.c_void_p,ct.POINTER(FrameEvidenceV1)]
            self.lib.limb_next_evidence.restype = ct.c_int
            self.lib.limb_get_calibration_json.argtypes = [ct.c_void_p,ct.c_void_p,ct.c_int]
            self.lib.limb_get_calibration_json.restype = ct.c_int
        k = (ct.c_float * 4)()
        err = ct.create_string_buffer(512)
        self.handle = (self.lib.limb_open_evidence if evidence else self.lib.limb_open)(k, err, len(err))
        if not self.handle:
            raise RuntimeError(f'Kinect open: {err.value.decode(errors="replace")}')
        self.bgra = np.empty((H, W, 4), np.uint8)
        self.depth = np.empty((424, 512), np.float32)
        if evidence:
            self.source_color = np.empty((H,W,4), np.uint8)
            self.source_depth = np.empty((424,512), np.float32)
            self.source_ir = np.empty((424,512), np.float32)
            buf = ct.create_string_buffer(4096)
            result = self.lib.limb_get_calibration_json(self.handle, buf, len(buf))
            if result < 0:
                self.close()
                raise RuntimeError(f'Native calibration readback failed: {result}')
            self.calibration = json.loads(buf.value.decode())

    def read(self):
        depth_seq, color_seq = ct.c_uint32(), ct.c_uint32()
        args = (self.handle, self.bgra.ctypes.data,
                self.depth.ctypes.data, ct.byref(depth_seq), ct.byref(color_seq), 250)
        if self.evidence:
            status = self.lib.limb_next_evidence(
                *args, self.source_color.ctypes.data, self.source_depth.ctypes.data,
                self.source_ir.ctypes.data, ct.byref(self.meta))
        else:
            status = self.lib.limb_next(*args)
        # KINECTTRACE_FPS_WATCHDOG_MONITOR_V1: no estimator changes.
        if status == -20:
            details = 'NATIVE_REPORT_UNAVAILABLE'
            try:
                report_fn = self.lib.limb_fps_watchdog_report_json
                report_fn.argtypes = [ct.c_void_p, ct.c_void_p, ct.c_int]
                report_fn.restype = ct.c_int
                report_buffer = ct.create_string_buffer(2048)
                if report_fn(self.handle, report_buffer, len(report_buffer)) > 0:
                    details = report_buffer.value.decode('utf-8')
            except (AttributeError, UnicodeError, ValueError) as exc:
                details = f'REPORT_ERROR: {exc}'
            raise RuntimeError(f'FPS_WATCHDOG_STOP {details}')
        if status < 0:
            raise RuntimeError(f'Native Kinect capture error {status}')
        if status == 0:
            return None
        return self.bgra[:, :, :3].copy(), depth_seq.value, color_seq.value

    def close(self):
        if self.handle:
            self.lib.limb_close(self.handle)
            self.handle = None

