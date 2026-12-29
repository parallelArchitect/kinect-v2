#!/usr/bin/env python3
"""Live experimental Kinect v2 contactless pulse monitor.

Uses the existing libkinect_limb_capture.so native Kinect bridge.
Automatically detects a forehead ROI using existing YOLO pose landmarks; no mouse selection. No driver
changes, BLE dependency, or edits to source recordings.
NOT a medical monitor. Optical pulse values are unvalidated estimates.
"""
import argparse
import ctypes as ct
from collections import deque
from datetime import datetime, timezone
import json
import math
import statistics
import hashlib
import os
import queue
import threading
from pathlib import Path
import time

import cv2
import numpy as np
from scipy.signal import butter, sosfiltfilt, periodogram, detrend, welch

H, W = 1080, 1920  # Original color stream; BGRX packed 4 bytes/pixel.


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


class HardwareEvidenceWriter:
    """Bounded, immutable original-frame archive; never blocks on disk writes on capture thread."""
    STREAMS = ('color_bgra', 'color_device', 'depth_native', 'ir_native')

    def __init__(self, folder, calibration, source_bridge_sha256, capacity=8):
        self.folder = folder
        self.folder.mkdir(parents=True, exist_ok=False)
        self.calibration = calibration
        self.bridge_sha256 = source_bridge_sha256
        self.q = queue.Queue(maxsize=capacity)
        self.slots = threading.BoundedSemaphore(capacity)
        self.overflow = 0
        self.backpressure_events = 0
        self.backpressure_seconds = 0.0
        self.peak_queue = 0
        self.errors = []
        self.written = 0
        self.hashers = {stream: hashlib.sha256() for stream in self.STREAMS}
        self.frame_index_hash = hashlib.sha256()
        self.files = {}
        self.thread = threading.Thread(target=self._worker, daemon=False)
        self.thread.start()

    def submit(self, camera, host_ns):
        # Blocking backpressure: archive capacity is bounded, not drop-on-full.
        # A source-frame loss caused by reduced acquisition speed must still be
        # diagnosed from sequence numbers; a zero overflow is not zero loss.
        start = time.monotonic()
        while True:
            if self.errors or not self.thread.is_alive():
                raise RuntimeError('Evidence writer stopped: ' + repr(self.errors))
            try:
                if self.slots.acquire(timeout=0.05):
                    break
                self.backpressure_events += 1
            except (KeyboardInterrupt, SystemExit):
                raise
        self.backpressure_seconds += time.monotonic() - start
        try:
            meta = {key: getattr(camera.meta, key) for key, _ in FrameEvidenceV1._fields_}
            meta.update({'capture_return_monotonic_ns': host_ns,
                         'metadata_schema': 'kinecttrace.frame_evidence.v1'})
            data = {
                'color_bgra': camera.bgra.tobytes(),
                'color_device': camera.source_color.tobytes(),
                'depth_native': camera.source_depth.tobytes(),
                'ir_native': camera.source_ir.tobytes(),
            }
            self.q.put_nowait((meta, data))
            self.peak_queue = max(self.peak_queue, self.q.qsize())
        except BaseException:
            self.slots.release()
            raise

    def _worker(self):
        try:
            self.files = {stream: (self.folder / (stream + '.frames')).open('xb')
                          for stream in self.STREAMS}
            with (self.folder / 'frames.ndjson').open('x', encoding='utf-8') as index:
                while True:
                    item = self.q.get()
                    if item is None:
                        self.q.task_done()
                        break
                    meta, data = item
                    try:
                        record = dict(meta)
                        record.update({'index': self.written,
                                       'byte_offset': self.written * H * W * 4,
                                       'bytes': H * W * 4,
                                       'sha256_bgra': hashlib.sha256(data['color_bgra']).hexdigest(),
                                       'stream_sha256': {name:hashlib.sha256(buf).hexdigest()
                                                         for name,buf in data.items()}})
                        for name, buf in data.items():
                            self.files[name].write(buf)
                            self.hashers[name].update(buf)
                        line = (json.dumps(record, separators=(',', ':')) + '\n').encode()
                        index.buffer.write(line)
                        self.frame_index_hash.update(line)
                        self.written += 1
                    except Exception as exc:
                        self.errors.append(f'{type(exc).__name__}: {exc}')
                    finally:
                        self.slots.release()
                        self.q.task_done()
                index.flush()
            for fp in self.files.values():
                fp.flush()
        except Exception as exc:
            self.errors.append(f'{type(exc).__name__}: {exc}')
        finally:
            for fp in self.files.values():
                fp.close()

    def finish(self):
        sent = False
        while self.thread.is_alive() and not sent:
            try:
                self.q.put(None, timeout=0.25)
                sent = True
            except queue.Full:
                pass
        self.thread.join()
        status = 'COMPLETE' if not self.errors and self.overflow == 0 and self.written else 'INCOMPLETE'
        manifest = {
            'schema': 'kinecttrace.rgb_evidence.v1', 'status': status,
            'frames': self.written, 'bytes_per_frame': H*W*4,
            'failed_writes': len(self.errors), 'queue_overflow_frames': self.overflow,
            'backpressure_events': self.backpressure_events,
            'backpressure_seconds': round(self.backpressure_seconds, 6),
            'peak_queue': self.peak_queue,
            'index_sha256': self.frame_index_hash.hexdigest(),
            'stream_sha256': {name:h.hexdigest() for name,h in self.hashers.items()},
            'native_bridge_sha256': self.bridge_sha256,
            'calibration': self.calibration,
            'source_preservation': 'Decoded sensor frames, no ROI or image annotations',
            'color_bgra_note': 'BGRX converted for OpenCV; color_device.frames retains original decoded native channel order',
            'depth_native_note': 'Unregistered native 512x424 float millimeters, not undistorted registration output',
            'ir_native_note': 'Unregistered native 512x424 float samples',
            'capture_return_timebase': 'Host CLOCK_MONOTONIC after frame listener return',
            'errors': self.errors,
        }
        (self.folder / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
        print('KINECTTRACE HARDWARE EVIDENCE | MEASURED', flush=True)
        print('  RGB+Depth+IR frames:', self.written, flush=True)
        print('  Queue overflow:', self.overflow, flush=True)
        print('  Backpressure events:', self.backpressure_events, flush=True)
        print('  Backpressure seconds:', round(self.backpressure_seconds, 3), flush=True)
        print('  Peak queued frames:', self.peak_queue, flush=True)
        print('  Write failures:', len(self.errors), flush=True)
        print('  Archive status:', status, flush=True)
        print('  Manifest:', self.folder / 'manifest.json', flush=True)
        return status


if __package__:
    from .kinecttrace_native_writer_adapter import NativeHardwareEvidenceWriter
else:
    from kinecttrace_native_writer_adapter import NativeHardwareEvidenceWriter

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


def estimate_bpm(times, green, min_window=15.0, lo=0.7, hi=3.0):
    """Frequency analysis of irregularly timestamped ROI averages, no BPM guess on poor signal."""
    if len(times) < 100 or times[-1] - times[0] < min_window:
        return None
    t = np.asarray(times, dtype=float)
    x = np.asarray(green, dtype=float)
    good = np.isfinite(t) & np.isfinite(x)
    t, x = t[good], x[good]
    if len(t) < 100 or t[-1] - t[0] < min_window:
        return None
    unique = np.r_[True, np.diff(t) > 0]
    t, x = t[unique], x[unique]
    dt = np.diff(t)
    if len(dt) < 99 or np.median(dt) <= 0:
        return None
    fs = float(min(30.0, 1.0 / np.median(dt)))
    if fs <= 2.5 * hi:
        return None
    regular_t = np.arange(t[0], t[-1], 1.0 / fs)
    if len(regular_t) < 128:
        return None
    y = np.interp(regular_t, t, x)
    if np.std(y) < 1e-5:
        return None
    y = detrend(y)
    sos = butter(3, (lo, hi), btype='bandpass', fs=fs, output='sos')
    y = sosfiltfilt(sos, y)
    freq, power = periodogram(y, fs=fs, window='hann', nfft=max(4096, len(y)))
    band = (freq >= lo) & (freq <= hi)
    if not band.any():
        return None
    fb, pb = freq[band], power[band]
    idx = int(np.argmax(pb))
    # Diagnostic only; confidence ratio isn't a validated medical quality score.
    peak_fraction = float(pb[idx] / max(float(pb.sum()), 1e-15))
    return {'bpm': round(float(fb[idx] * 60), 1),
            'peak_fraction': round(peak_fraction, 3),
            'window_s': round(float(t[-1] - t[0]), 1),
            'samples': int(len(t))}


def find_library(explicit):
    if explicit:
        path = Path(explicit).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(path)
        return path
    raise FileNotFoundError('Explicit native bridge path required by KinectTrace')


def forehead_from_pose(keypoints, width=W, height=H):
    """Conservative forehead patch from COCO17 eyes/nose; returns None if uncertain.

    These landmarks do not represent an anatomical forehead segmentation.
    """
    kp = np.asarray(keypoints, dtype=float)
    if kp.shape != (17, 3):
        return None
    nose, left_eye, right_eye = kp[0], kp[1], kp[2]
    if not np.all(np.isfinite([nose, left_eye, right_eye])):
        return None
    if min(nose[2], left_eye[2], right_eye[2]) < 0.55:
        return None
    eye_distance = float(np.linalg.norm(left_eye[:2] - right_eye[:2]))
    if eye_distance < 12 or eye_distance > width * 0.32:
        return None
    eye_level = (left_eye[1] + right_eye[1]) / 2
    if abs(left_eye[1] - right_eye[1]) > eye_distance * 0.33:
        return None
    # Reject impossible pose geometry (nose must fall below eyes in image space).
    if nose[1] < eye_level or nose[1] - eye_level > 1.5 * eye_distance:
        return None
    mid_x = (left_eye[0] + right_eye[0]) / 2
    x0 = int(round(mid_x - 0.70 * eye_distance))
    x1 = int(round(mid_x + 0.70 * eye_distance))
    y0 = int(round(eye_level - 0.98 * eye_distance))
    y1 = int(round(eye_level - 0.34 * eye_distance))
    if x0 < 0 or y0 < 0 or x1 > width or y1 > height or x1-x0 < 12 or y1-y0 < 8:
        return None
    return (x0, y0, x1-x0, y1-y0)


def roi_is_stable(old, new):
    if old is None or new is None:
        return False
    old_c = np.array([old[0]+old[2]/2,old[1]+old[3]/2])
    new_c = np.array([new[0]+new[2]/2,new[1]+new[3]/2])
    return (np.linalg.norm(old_c-new_c) < max(7., old[2]*.40)
            and .65 < new[2]/old[2] < 1.5)




def facial_rois(kp, width=W, height=H):
    """Conservative COCO17 eye/nose anchored ROIs, not semantic skin segmentation."""
    forehead = forehead_from_pose(kp, width, height)
    if forehead is None:
        return None
    eye_l, eye_r, nose = kp[1], kp[2], kp[0]
    d = float(np.linalg.norm(eye_l[:2] - eye_r[:2]))
    cx = float((eye_l[0] + eye_r[0]) / 2)
    cy = float(nose[1])
    # Keep cheeks below the eyes, lateral to the nose, away from lips and eyes.
    specs = {'forehead': forehead}
    for name, sign in [('cheek_left', -1), ('cheek_right', 1)]:
        rw, rh = int(max(8, d*.33)), int(max(8, d*.30))
        x = int(round(cx + sign*d*.37-rw/2))
        y = int(round(cy + d*.08-rh/2))
        if x<0 or y<0 or x+rw>width or y+rh>height:
            return None
        specs[name] = (x,y,rw,rh)
    return specs


def smooth_rois(old, candidate, alpha=.20):
    if old is None:
        return dict(candidate)
    return {name:tuple(int(round((1-alpha)*a+alpha*b)) for a,b in zip(old[name],rect))
            for name, rect in candidate.items()}


def region_rgb(bgr, rect):
    x,y,w,h=rect
    patch=bgr[y:y+h,x:x+w]
    if patch.size==0:
        return None
    # Fixed channel-wise sensor validity mask. No skin classification or learned thresholds.
    valid=np.all((patch>15)&(patch<245),axis=2)
    if int(valid.sum()) < max(30, int(.40*w*h)):
        return None
    b,g,r=np.mean(patch[valid],axis=0)
    return np.array([r,g,b],dtype=float), int(valid.sum())


def chrom_signal(rgb, fs):
    """CHROM: de Haan & Jeanne, 2013; temporal normalisation per window."""
    m=np.mean(rgb,axis=0)
    if np.any(m<=0): return None
    x=rgb/m - 1.
    X=3*x[:,0]-2*x[:,1]
    Y=1.5*x[:,0]+x[:,1]-1.5*x[:,2]
    sd=np.std(Y)
    if sd < 1e-10: return None
    return X - (np.std(X)/sd)*Y


def pos_signal(rgb, fs):
    """POS projection on normalized RGB over the given analysis window."""
    m=np.mean(rgb,axis=0)
    if np.any(m<=0): return None
    x=rgb/m-1.
    s1=x[:,1]-x[:,2]
    s2=-2*x[:,0]+x[:,1]+x[:,2]
    sd=np.std(s2)
    if sd<1e-10: return None
    return s1+(np.std(s1)/sd)*s2


def analyze_rgb(times, rgb_values, method, min_window=15., lo=.7, hi=3.0):
    """Offline-equivalent candidate with an explicit spectral SNR diagnostic, not clinical confidence."""
    if len(times)<100 or times[-1]-times[0]<min_window:return None
    t=np.asarray(times,dtype=float)
    rgb=np.asarray(rgb_values,dtype=float)
    good=np.isfinite(t)&np.isfinite(rgb).all(axis=1)
    t,rgb=t[good],rgb[good]
    unique=np.r_[True,np.diff(t)>0]
    t,rgb=t[unique],rgb[unique]
    if len(t)<100 or t[-1]-t[0]<min_window:return None
    dt=np.diff(t)
    if len(dt)<99 or np.median(dt)<=0:return None
    fs=float(min(30.,1/np.median(dt)))
    if fs<=2.5*hi:return None
    grid=np.arange(t[0],t[-1],1/fs)
    if len(grid)<128:return None
    values=np.column_stack([np.interp(grid,t,rgb[:,i]) for i in range(3)])
    if method=='pos': s=pos_signal(values,fs)
    elif method=='chrom': s=chrom_signal(values,fs)
    else: raise ValueError(method)
    if s is None or np.std(s)<1e-9:return None
    s=detrend(s)
    sos=butter(3,(lo,hi),btype='bandpass',fs=fs,output='sos')
    filtered=sosfiltfilt(sos,s)
    freq,power=welch(filtered,fs=fs,nperseg=min(512,len(filtered)),nfft=4096)
    band=(freq>=lo)&(freq<=hi)
    if not band.any():return None
    idx=np.flatnonzero(band)[np.argmax(power[band])]
    f=float(freq[idx])
    # Explicit one-bin neighborhood for fundamental and harmonic; others count as noise.
    resolution=fs/min(512,len(filtered))
    mask=np.abs(freq-f)<=resolution
    if 2*f<=hi:mask|=np.abs(freq-2*f)<=resolution
    signal=float(np.sum(power[mask&band]))
    noise=float(np.sum(power[band&~mask]))
    snr_db=10*np.log10(signal/noise) if noise>0 and signal>0 else None
    return {'bpm_candidate':round(60*f,1),'snr_db':None if snr_db is None else round(float(snr_db),2),
            'samples':int(len(t)),'window_s':round(float(t[-1]-t[0]),2),
            'method':method,'snr_definition':'band power within one Welch resolution bin of peak and second harmonic / remaining 0.7-3.0Hz power'}



def depth_center_observation(depth, depth_min_mm=500.0, depth_max_mm=4500.0):
    """Observe center of native depth frame; does NOT register RGB ROI to depth.

    This is a center-field range observation, NOT a verified face/person depth.
    Limits are sensor acquisition gates configured by the examiner, not clinical thresholds.
    """
    if depth.ndim != 2 or depth.shape != (424, 512):
        raise ValueError('Expected Kinect v2 native 424x512 depth array')
    h, w = depth.shape
    # Central 20% of image. Report exact source pixels; never silently rescale RGB XY.
    x, y, rw, rh = int(w*0.4), int(h*0.4), int(w*0.2), int(h*0.2)
    patch = depth[y:y+rh, x:x+rw]
    valid = patch[np.isfinite(patch) & (patch >= depth_min_mm) & (patch <= depth_max_mm)]
    return {'event': 'depth_observation',
            'depth_frame_xywh': [x, y, rw, rh],
            'depth_frame_resolution': [w, h],
            'valid_depth_pixels': int(valid.size),
            'sampled_depth_pixels': int(patch.size),
            'center_depth_m': round(float(np.median(valid))/1000, 3) if valid.size else None,
            'association': 'CENTER_FIELD_ONLY_RGB_REGISTRATION_NOT_VERIFIED'}


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024*1024), b''):
            h.update(block)
    return h.hexdigest()


def make_research_report(path):
    """Report observed optical candidates and native-depth center field, never guess missing values."""
    from collections import defaultdict, Counter
    observations = defaultdict(list)
    positions = defaultdict(list)
    region_rgb = {}
    last_depth_roi = None
    last_frame = None
    depths = []
    counts = Counter()
    invalid = 0
    with Path(path).open('r', encoding='utf-8') as stream:
        for line in stream:
            try:
                e = json.loads(line)
                if not isinstance(e, dict):
                    invalid += 1
                    continue
            except json.JSONDecodeError:
                invalid += 1
                continue
            kind=e.get('event')
            counts[kind] += 1
            if kind=='baseline_candidate':
                r=e.get('result') or {}
                bpm=r.get('bpm')
                if isinstance(bpm,(int,float)) and math.isfinite(bpm) and bpm>0:
                    observations['forehead/green'].append(float(bpm))
            elif kind=='rgb_candidate':
                r=e.get('result') or {}
                bpm=r.get('bpm_candidate')
                if isinstance(bpm,(int,float)) and math.isfinite(bpm) and bpm>0:
                    observations[f"{e.get('region')}/{r.get('method')}"].append(float(bpm))
            elif kind=='roi_sample':
                last_frame = (e.get('color_seq'),e.get('depth_seq'),e.get('monotonic_s'))
                for region, data in (e.get('regions') or {}).items():
                    if isinstance(data.get('rgb_mean'),list):
                        region_rgb[region] = (data['rgb_mean'],data.get('valid_pixels'))
                    roi=data.get('roi_xywh')
                    if isinstance(roi,list) and len(roi)==4:
                        positions[region].append(tuple(roi))
            elif kind=='depth_observation':
                last_depth_roi = e.get('depth_frame_xywh')
                z=e.get('center_depth_m')
                if isinstance(z,(int,float)) and math.isfinite(z) and z>0:
                    depths.append(float(z))
    lines=['KINECT RGB + DEPTH | RESEARCH REPORT', '='*46, '',
           'PULSE ESTIMATES (BPM)', '  Region / method                Median   Windows']
    for key,values in sorted(observations.items(), key=lambda it:(it[0]!='forehead/green',it[0])):
        lines.append(f'  {key:<30s} {statistics.median(values):6.1f}   {len(values):7d}')
    if not observations: lines.append('  No pulse candidates recorded')
    lines += ['', 'IMAGE REGIONS | ORIGINAL RGB 1920 x 1080']
    for name, values in sorted(positions.items()):
        roi=values[-1]
        cx=roi[0]+roi[2]/2;cy=roi[1]+roi[3]/2
        lines.append(f'  {name:<14s} x={roi[0]:4d} y={roi[1]:4d} w={roi[2]:3d} h={roi[3]:3d} center=({cx:.1f},{cy:.1f}) px')
        if name in region_rgb:
            rgb,valid = region_rgb[name]
            lines.append(f'    RGB mean={tuple(round(float(v),2) for v in rgb)}; pixels={valid}')
    if not positions: lines.append('  No verified face ROI recorded')
    if last_frame is not None:
        lines.append(f'  Last optical frame: RGB sequence={last_frame[0]}, depth sequence={last_frame[1]}, clock={last_frame[2]}')
    lines += ['', 'NATIVE DEPTH | 512 x 424']
    if last_depth_roi is not None: lines.append(f'  Measured depth XYWH: {last_depth_roi}')
    if depths:
        lines.append(f'  Center-field median distance: {statistics.median(depths):.3f} m ({statistics.median(depths)*3.28084:.2f} ft)')
        lines.append(f'  Valid depth observations:     {len(depths)}')
    else:
        lines.append('  Center-field distance:       unavailable')
    lines += ['  Attribution: CENTER-FIELD ONLY; person distance not verified.',
              '  RGB X/Y and native depth X/Y are separate coordinate systems.',
              '', 'PROVENANCE',
              f"  RGB optical samples: {counts['roi_sample']}",
              f"  Depth observations:  {counts['depth_observation']}",
              f"  JSONL read errors:    {invalid}",
              f'  Raw data: {path}',
              f'  SHA-256: {sha256(path)}', '']
    return '\n'.join(lines)


def warmup_detection_path(model, device):
    """Warm the actual detection path twice, reusing prepared buffers and results."""
    from ultralytics.utils import ASSETS
    options = dict(device=device, verbose=False, max_det=2, conf=.25)

    def valid(pred):
        if len(pred.boxes) != 1 or pred.keypoints is None:
            return False
        kps = pred.keypoints.data.cpu().numpy()
        if kps.shape != (1, 17, 3):
            return False
        kp = kps[0].copy()
        kp[:, 0] *= W / 960
        kp[:, 1] *= H / 540
        return facial_rois(kp) is not None

    def finish(candidate, name, first_ms):
        print(f'DETECTION WARMUP PASS | {name} | iteration=1 | elapsed_ms={first_ms:.3f}', flush=True)
        t0 = time.monotonic_ns()
        if not valid(model.predict(source=candidate, **options)[0]):
            raise RuntimeError('DETECTION_WARMUP_REPEAT_FAILED')
        print(f'DETECTION WARMUP PASS | {name} | iteration=2 | elapsed_ms={(time.monotonic_ns()-t0)/1e6:.3f}', flush=True)

    for name in ('zidane.jpg', 'bus.jpg'):
        path = Path(ASSETS) / name
        if not path.is_file():
            continue
        original = cv2.imread(str(path))
        if original is None:
            continue
        image = cv2.resize(original, (960, 540), interpolation=cv2.INTER_AREA)
        t0 = time.monotonic_ns()
        pred = model.predict(source=image, **options)[0]
        if valid(pred):
            finish(image, name, (time.monotonic_ns()-t0)/1e6)
            return
        # Reuse the discovery prediction; prepare only the next needed crop.
        for x0, y0, x1, y1 in pred.boxes.xyxy.cpu().numpy():
            dx, dy = .08 * (x1-x0), .08 * (y1-y0)
            x0, y0 = max(0, int(x0-dx)), max(0, int(y0-dy))
            x1, y1 = min(960, int(np.ceil(x1+dx))), min(540, int(np.ceil(y1+dy)))
            if x1 <= x0 or y1 <= y0:
                continue
            candidate = cv2.resize(image[y0:y1, x0:x1], (960, 540), interpolation=cv2.INTER_AREA)
            t0 = time.monotonic_ns()
            if valid(model.predict(source=candidate, **options)[0]):
                finish(candidate, name, (time.monotonic_ns()-t0)/1e6)
                return
    raise RuntimeError('DETECTION_WARMUP_NO_VALID_PUBLIC_FIXTURE')


def main():
    ap=argparse.ArgumentParser(description='Kinect v2 multi-ROI RGB rPPG research; separate from working monitor')
    ap.add_argument('--library')
    ap.add_argument('--model',default='yolo11n-pose.pt')
    ap.add_argument('--device',default='0')
    ap.add_argument('--pose-every',type=int,default=6)
    ap.add_argument('--window',type=float,default=20.)
    ap.add_argument('--output',type=Path,default=Path.home()/'kinecttrace_recordings')
    ap.add_argument('--self-test',action='store_true')
    ap.add_argument('--duration',type=float,default=30.0,help='Live acquisition seconds; exits cleanly without external SIGTERM')
    ap.add_argument('--no-display',action='store_true',help='No OpenCV window (headless)')
    ap.add_argument('--capture-evidence', action='store_true', help='Archive full Kinect RGB, depth, IR and camera metadata; fail closed on missing native ABI')
    ap.add_argument('--depth-min-mm',type=float,default=500.0)
    ap.add_argument('--depth-max-mm',type=float,default=4500.0)
    args=ap.parse_args()
    if os.environ.get('KINECTTRACE_CAPTURE_EVIDENCE') == '1':
        args.capture_evidence = True
        if not os.environ.get('KINECTTRACE_EVIDENCE_BRIDGE'):
            ap.error('KINECTTRACE_EVIDENCE_BRIDGE is required for evidence capture; frozen V7 bridge cannot be silently replaced')
        args.library = os.environ['KINECTTRACE_EVIDENCE_BRIDGE']
    if args.self_test:
        kp=np.zeros((17,3));kp[0]=[960,400,.99];kp[1]=[916,370,.99];kp[2]=[1004,370,.99]
        assert facial_rois(kp)
        t=np.arange(0,20.,1/30)
        rgb=np.array([100.,110.,90.])+np.outer(np.sin(2*np.pi*1.2*t),[.5,1.,.3])
        assert analyze_rgb(t,rgb,'pos') is not None
        assert analyze_rgb(t,rgb,'chrom') is not None
        d=np.full((424,512),1200.,np.float32)
        assert depth_center_observation(d)['center_depth_m']==1.2
        d[:]=np.nan
        assert depth_center_observation(d)['center_depth_m'] is None
        print('OFFLINE_CODE_CHECK_PASS; not live hardware validation')
        return
    if args.pose_every<1 or args.window<15:ap.error('pose-every >=1 and window >=15 required')
    if args.duration < 20: ap.error('duration must be >=20 seconds for established rPPG estimation')
    if not 0 < args.depth_min_mm < args.depth_max_mm: ap.error('invalid depth validity gate')
    from ultralytics import YOLO
    pose_model=YOLO(args.model)
    # KINECTTRACE_POSE_WARMUP_BEFORE_CAMERA_V1
    # First inference can initialize the backend lazily. Do it BEFORE Kinect opens,
    # so the first live frame is not blocked by model/device initialization.
    warmup_start_ns = time.monotonic_ns()
    print('KINECTTRACE_POSE_WARMUP START', flush=True)
    try:
        pose_model.predict(source=np.zeros((540, 960, 3), dtype=np.uint8),
                           device=args.device, verbose=False, max_det=2, conf=.25)
        warmup_detection_path(pose_model, args.device)
    except Exception as exc:
        raise RuntimeError(f'POSE_WARMUP_FAILED: {type(exc).__name__}: {exc}') from exc
    print('KINECTTRACE_POSE_WARMUP COMPLETE '
          f'elapsed_ms={(time.monotonic_ns()-warmup_start_ns)/1e6:.3f}', flush=True)
    camera=None
    evidence_writer=None
    output_file=None
    time_buf=deque();rgb_buf={n:deque() for n in ('forehead','cheek_left','cheek_right')}
    smooth=None;last_pose=-float('inf');last_eval=-float('inf');last_diag=-float('inf');frame_num=0
    last_seq=None;segment=0;pending_jump=None;miss_count=0;bad_since=None
    start_clock=None;last_depth_clock=-float('inf')
    totals={'tracking_lost':0,'roi_jump':0,'pose_outlier':0,'bad_roi':0,'samples':0,'estimates':0}

    def reset(reason,now,out):
        nonlocal segment
        segment+=1
        time_buf.clear()
        for v in rgb_buf.values():v.clear()
        totals[reason]+=1
        out.write(json.dumps({'event':'segment_boundary','reason':reason,'segment':segment,'monotonic_s':now})+'\n')

    try:
        bridge=find_library(args.library)
        camera=KinectCamera(bridge, evidence=args.capture_evidence)
        if args.capture_evidence:
            # Native open must have saved both P0 and a valid readback before frames begin.
            p0_name = os.environ.get('KINECTTRACE_CALIBRATION_P0_BIN')
            rb_name = os.environ.get('KINECTTRACE_HARDWARE_READBACKS_JSONL')
            if not p0_name or not rb_name:
                raise RuntimeError('HARDWARE_EVIDENCE_MISSING_PATH: P0/readback destinations required')
            p0, rb = Path(p0_name), Path(rb_name)
            if not p0.is_file() or p0.stat().st_size < 1_000_000:
                raise RuntimeError('HARDWARE_EVIDENCE_P0_NOT_PRESERVED: ' + str(p0))
            if not rb.is_file():
                raise RuntimeError('HARDWARE_EVIDENCE_READBACKS_NOT_PRESERVED: ' + str(rb))
            try:
                with rb.open(encoding='utf-8') as fh:
                    events = [json.loads(line) for line in fh if line.strip()]
            except (OSError, ValueError) as exc:
                raise RuntimeError('HARDWARE_EVIDENCE_READBACKS_INVALID') from exc
            if not any(e.get('event') == 'camera_readback' and e.get('phase') == 'after_start' for e in events):
                raise RuntimeError('HARDWARE_EVIDENCE_NO_CAMERA_READBACK_EVENT')
            if not any(e.get('event') == 'runtime_stream_statistics' for e in events):
                raise RuntimeError('HARDWARE_EVIDENCE_NO_RUNTIME_STATISTICS')
            print('PASS: factory P0, native camera readbacks and runtime statistics preserved', flush=True)

        args.output.mkdir(parents=True,exist_ok=True)
        stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        output_file=args.output/f'heart_rgb_{stamp}.jsonl'
        if args.capture_evidence:
            evidence_writer=NativeHardwareEvidenceWriter(args.output/'rgb_evidence',camera.calibration,
                                                   hashlib.sha256(bridge.read_bytes()).hexdigest())
        window_title='Kinect RGB rPPG Research | Q quit'
        if not args.no_display: cv2.namedWindow(window_title,cv2.WINDOW_NORMAL)
        with output_file.open('x') as out:
            out.write(json.dumps({'event':'session_start','utc':stamp,'native_bridge':find_library(args.library).as_posix(),
                                  'resolution':[W,H],'regions':list(rgb_buf),
                                  'exposure_mode':'unchanged_auto_unverified',
                                  'methods':['original_green_periodogram','POS','CHROM'],
                                  'status':'unvalidated_rppg_research'})+'\n')
            # KINECTTRACE_COOPERATIVE_STOP_V2
            # SIGUSR1 is a cooperative stop request, not an exception.
            import signal as _kt_stop_signal
            _kt_stop_requested = False
            def _kt_request_stop(_signum, _frame):
                nonlocal _kt_stop_requested
                _kt_stop_requested = True
                print('KINECTTRACE_STOP_REQUEST_RECEIVED', flush=True)
            _kt_stop_signal.signal(_kt_stop_signal.SIGUSR1, _kt_request_stop)
            while True:
                if _kt_stop_requested:
                    print('KINECTTRACE_CAPTURE_STOP | COOPERATIVE_REQUEST', flush=True)
                    break
                if start_clock is not None and time.monotonic()-start_clock>=args.duration:
                    print('KINECTTRACE_CAPTURE_STOP | INTERNAL_DURATION', flush=True)
                    break
                try:
                    capture=camera.read()
                except RuntimeError as exc:
                    if not str(exc).startswith('FPS_WATCHDOG_STOP '):
                        raise
                    # Explicit abnormal termination in the forensic optical event log.
                    out.write(json.dumps({'event':'session_stop',
                        'reason':'FPS_WATCHDOG_STOP','native_report':str(exc),
                        'host_monotonic_ns':time.monotonic_ns()})+'\n')
                    out.flush()
                    print('KINECTTRACE STOP:', exc, flush=True)
                    raise  # Nonzero process exit; never classify as accepted recording.
                if capture is None:
                    if not args.no_display and cv2.waitKey(1)&255 in (ord('q'),27):break
                    continue
                if _kt_stop_requested:
                    print('KINECTTRACE_CAPTURE_STOP | COOPERATIVE_REQUEST', flush=True)
                    break
                bgr,depth_seq,color_seq=capture;now=time.monotonic()
                # KINECTTRACE_FIRST_FRAME_DEADLINE_V1
                # Start before writer submission: native backpressure can block.
                # Do not admit or archive a frame at or beyond the stop boundary.
                if start_clock is None: start_clock=now
                if now - start_clock >= args.duration:
                    print('KINECTTRACE_CAPTURE_STOP | DURATION_REACHED | '
                          f'elapsed_s={now-start_clock:.3f} | requested_s={args.duration:g}',
                          flush=True)
                    break
                if evidence_writer is not None:
                    evidence_writer.submit(camera, time.monotonic_ns())
                if now-last_depth_clock>=1.0:
                    last_depth_clock=now
                    depth_event=depth_center_observation(camera.depth,args.depth_min_mm,args.depth_max_mm)
                    depth_event.update({'monotonic_s':round(now,6), 'depth_seq':depth_seq, 'color_seq':color_seq})
                    out.write(json.dumps(depth_event)+'\n')
                if last_seq==color_seq:continue
                last_seq=color_seq;frame_num+=1
                pose_accepted=True
                if frame_num%args.pose_every==1:
                    inf=cv2.resize(bgr,(960,540),interpolation=cv2.INTER_AREA)
                    pred=pose_model.predict(source=inf,device=args.device,verbose=False,max_det=2,conf=.25)[0]
                    candidate=None
                    if len(pred.boxes)==1 and pred.keypoints is not None:
                        kps=pred.keypoints.data.cpu().numpy()
                        if kps.shape==(1,17,3):
                            kp=kps[0].copy();kp[:,0]*=W/960;kp[:,1]*=H/540
                            candidate=facial_rois(kp)
                    if candidate is None:
                        pose_accepted=False
                        miss_count+=1
                        # A brief missed pose check is not a confirmed motion boundary.
                        if smooth is not None and (now-last_pose)>.7:
                            if len(time_buf):reset('tracking_lost',round(now,6),out)
                            smooth=None
                    else:
                        miss_count=0
                        if smooth is not None and not roi_is_stable(smooth['forehead'],candidate['forehead']):
                            # Reject a one-off bad pose. Only two consecutive estimates
                            # agreeing on the *new* location establish a true ROI move.
                            pose_accepted=False
                            if pending_jump is not None and roi_is_stable(pending_jump['forehead'], candidate['forehead']):
                                reset('roi_jump',round(now,6),out)
                                smooth=candidate
                                pending_jump=None
                                pose_accepted=True
                                last_pose=now
                            else:
                                pending_jump=candidate
                                totals['pose_outlier']+=1
                        else:
                            smooth=smooth_rois(smooth,candidate)
                            pending_jump=None
                            last_pose=now
                    out.write(json.dumps({'event':'tracking','monotonic_s':round(now,6),'color_seq':color_seq,
                                          'forehead_xywh':None if smooth is None else smooth['forehead'],
                                          'segment':segment})+'\n')
                if smooth is not None and now-last_pose<.7 and pose_accepted:
                    values={n:region_rgb(bgr,rect) for n,rect in smooth.items()}
                    if all(v is not None for v in values.values()):
                        time_buf.append(now)
                        for n,(rgb,count) in values.items():rgb_buf[n].append(rgb)
                        totals['samples']+=1
                        out.write(json.dumps({'event':'roi_sample','monotonic_s':round(now,6),'color_seq':color_seq,
                                              'depth_seq':depth_seq,'segment':segment,
                                              'regions':{n:{'rgb_mean':[round(float(c),5) for c in rgb],
                                                             'valid_pixels':count,'roi_xywh':smooth[n]}
                                                         for n,(rgb,count) in values.items()}})+'\n')
                        for rect in smooth.values():
                            x,y,w,h=rect;cv2.rectangle(bgr,(x,y),(x+w,y+h),(0,255,0),2)
                    elif time_buf:
                        if bad_since is None:bad_since=now
                        if now-bad_since>.7:
                            reset('bad_roi',round(now,6),out);bad_since=None
                    if all(v is not None for v in values.values()):bad_since=None
                while time_buf and now-time_buf[0]>args.window:
                    time_buf.popleft()
                    for v in rgb_buf.values():v.popleft()
                if now-last_eval>=1.0 and len(time_buf)>100:
                    last_eval=now
                    times=list(time_buf)
                    if times[-1]-times[0]>=15:
                        # Baseline algorithm identical to original monitor.
                        baseline=estimate_bpm(times,[c[1] for c in rgb_buf['forehead']])
                        out.write(json.dumps({'event':'baseline_candidate','segment':segment,
                                              'monotonic_s':round(now,6),'result':baseline})+'\n')
                        for name,buf in rgb_buf.items():
                            for method in ('pos','chrom'):
                                estimate=analyze_rgb(times,list(buf),method)
                                out.write(json.dumps({'event':'rgb_candidate','segment':segment,
                                                      'region':name,'monotonic_s':round(now,6),'result':estimate})+'\n')
                        totals['estimates']+=1
                        out.flush()
                if now-last_diag>1:
                    last_diag=now
                    span=(time_buf[-1]-time_buf[0]) if len(time_buf)>1 else 0
                    print('RGB_ACQUISITION',json.dumps({'segment':segment,'samples':len(time_buf),
                        'span_s':round(span,2),'seconds_to_15':round(max(0,15-span),2),'counts':totals}),flush=True)
                    out.flush()
                if not args.no_display:
                    preview=cv2.resize(bgr,(960,540),interpolation=cv2.INTER_AREA)
                    cv2.putText(preview,'RGB rPPG | depth-center observation',(15,25),
                                cv2.FONT_HERSHEY_SIMPLEX,.65,(0,255,255),2)
                    cv2.imshow(window_title,preview)
                    if cv2.waitKey(1)&255 in (ord('q'),27):break
            out.write(json.dumps({'event':'session_end','totals':totals,'segment':segment,'reason':'requested_duration_or_user_exit'})+'\n')
    except RuntimeError as watchdog_exc:
        # KINECTTRACE_FPS_WATCHDOG_FINALIZE_V1
        if not str(watchdog_exc).startswith('FPS_WATCHDOG_STOP '):
            raise
        raw_report = str(watchdog_exc)[len('FPS_WATCHDOG_STOP '):]
        try:
            parsed_report = json.loads(raw_report)
        except (ValueError, TypeError):
            parsed_report = {'raw': raw_report}
        stop_event = {
            'event': 'session_end',
            'reason': 'FPS_WATCHDOG_STOP',
            'watchdog': parsed_report,
            'totals': locals().get('totals', {}),
            'segment': locals().get('segment'),
        }
        # At this point, nested `with` recording scopes have unwound/closed.
        if output_file is not None:
            with open(output_file, 'a', encoding='utf-8') as stop_out:
                stop_out.write(json.dumps(stop_event, default=str) + '\n')
                stop_out.flush()
                os.fsync(stop_out.fileno())
        print('KINECTTRACE_STOP', json.dumps(stop_event, default=str), flush=True)
        raise
    finally:
        # KINECTTRACE_WATCHDOG_CLEANUP_ERRORS_V1: preserve original capture fault.
        # In a finally block, sys.exc_info()[1] is the exception being unwound.
        import sys as _kt_sys
        _kt_primary_exc = _kt_sys.exc_info()[1]
        _kt_cleanup_errors = []
        # KINECTTRACE_CAMERA_CLOSE_BEFORE_ARCHIVE_FINALIZATION_V2
        # End hardware acquisition before sealing buffered immutable evidence.
        evidence_status = None
        try:
            if camera is not None:
                camera.close()
        except BaseException as _kt_err:
            _kt_cleanup_errors.append(('camera.close', _kt_err))
        try:
            if evidence_writer is not None:
                evidence_status = evidence_writer.finish()
        except BaseException as _kt_err:
            _kt_cleanup_errors.append(('evidence_writer.finish', _kt_err))
        if hasattr(cv2,'destroyAllWindows'):cv2.destroyAllWindows()
        if output_file is not None:
            print('EVIDENCE',output_file,flush=True)
            report=make_research_report(output_file)
            human_path=output_file.with_suffix('.human.txt')
            human_path.write_text(report,encoding='utf-8')
            print(report,flush=True)
            print('HUMAN_REPORT',human_path,flush=True)
        if evidence_status not in (None, 'COMPLETE'):
            _kt_cleanup_errors.append(('evidence_writer.status', RuntimeError(
                'KinectTrace hardware evidence INCOMPLETE; inspection required; not an accepted capture')))
        for _kt_stage, _kt_err in _kt_cleanup_errors:
            _kt_note = (f'KINECTTRACE_CLEANUP_ERROR stage={_kt_stage} '
                        f'type={type(_kt_err).__name__} details={_kt_err}')
            print(_kt_note, file=_kt_sys.stderr, flush=True)
            if _kt_primary_exc is not None and hasattr(_kt_primary_exc, 'add_note'):
                _kt_primary_exc.add_note(_kt_note)
        if _kt_primary_exc is None and _kt_cleanup_errors:
            # No capture error: preserve the first cleanup failure as the cause.
            _kt_first = _kt_cleanup_errors[0][1]
            for _kt_stage, _kt_err in _kt_cleanup_errors[1:]:
                if hasattr(_kt_first, 'add_note'):
                    _kt_first.add_note(f'Additional cleanup failure [{_kt_stage}]: {_kt_err}')
            raise _kt_first

if __name__=='__main__':main()
