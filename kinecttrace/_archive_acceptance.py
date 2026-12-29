"""Bounded subprocess lifecycle and read-only native Zstd evidence examination.

No camera acquisition, no modification of preserved evidence, no frozen V7 edits.
"""
from __future__ import annotations
import ctypes
import ctypes.util
import hashlib
import json
import os
from pathlib import Path
import signal
import struct
import subprocess
import time

STREAM_BYTES = {'color_bgra': 1920*1080*4, 'color_device': 1920*1080*4,
                'depth_native': 512*424*4, 'ir_native': 512*424*4}




def _kinecttrace_calibration_status(calibration):
    """Classify actual preserved calibration; a polynomial is not rigid extrinsics."""
    import math
    if not isinstance(calibration, dict):
        return 'MISSING'
    ir = calibration.get('ir')
    color = calibration.get('color')
    required_intrinsics = ('fx', 'fy', 'cx', 'cy')
    def finite(obj, key):
        return (isinstance(obj, dict) and type(obj.get(key)) in (int, float)
                and math.isfinite(obj[key]))
    if not (all(finite(ir, k) for k in required_intrinsics)
            and all(finite(color, k) for k in required_intrinsics)
            and all(ir[k] > 0 and color[k] > 0 for k in ('fx', 'fy'))):
        return 'MISSING_OR_INVALID_INTRINSICS'
    monomials = tuple(
        f'm{axis}_x{x}y{y}' for axis in 'xy'
        for x, y in ((3, 0), (0, 3), (2, 1), (1, 2), (2, 0),
                     (0, 2), (1, 1), (1, 0), (0, 1), (0, 0))
    )
    keys = monomials + ('shift_d', 'shift_m')
    count = sum(finite(color, k) for k in keys)
    if count == len(keys) and calibration.get('registration_model') == 'libfreenect2_depth_to_color_polynomial':
        return 'PASS_POLYNOMIAL_REGISTRATION_22_OF_22_RIGID_EXTRINSICS_UNVERIFIED'
    if count:
        return f'INCOMPLETE_POLYNOMIAL_REGISTRATION_{count}_OF_22'
    return 'PASS_INTRINSICS_ONLY'

def _zstd():
    name = ctypes.util.find_library('zstd')
    if not name:
        raise RuntimeError('libzstd unavailable; cannot verify compressed source evidence')
    z = ctypes.CDLL(name)
    z.ZSTD_decompress.argtypes = (ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t)
    z.ZSTD_decompress.restype = ctypes.c_size_t
    z.ZSTD_isError.argtypes = (ctypes.c_size_t,)
    z.ZSTD_isError.restype = ctypes.c_uint
    return z


def verify_archive(root: Path, *, progress=None):
    """Recompute uncompressed digests, never trust self-reported writer hashes alone."""
    root = Path(root)
    p = root/'manifest.json'
    checks = {}
    if not p.is_file():
        return {'frame_manifest': 'MISSING'}, False
    try:
        m = json.loads(p.read_text())
        count = m['frames']
        if not isinstance(count, int) or isinstance(count, bool) or count <= 0:
            raise ValueError('invalid frame count')
        checks['frame_manifest'] = 'PASS' if m.get('status') == 'COMPLETE' and not any(m.get(k) for k in ('queue_overflow_frames','failed_writes','submit_failures','metadata_rejections')) else 'FAIL_INCOMPLETE'
        idx = root/'frames.ndjson'
        rows = 0
        h = hashlib.sha256()
        keys = ('color_timestamp', 'depth_timestamp','ir_timestamp',
                'color_arrival_us','depth_arrival_us','ir_arrival_us',
                'color_exposure','color_gain','color_gamma')
        has_fields = True
        with idx.open('rb') as f:
            for line in f:
                h.update(line)
                record = json.loads(line)
                rows += 1
                has_fields &= isinstance(record,dict) and all(k in record and record[k] is not None for k in keys)
        checks['frame_index'] = 'PASS' if rows == count and h.hexdigest() == m.get('index_sha256') else f'FAIL_COUNT_OR_SHA256 ({rows}/{count})'
        checks['frame_metadata'] = 'PASS_RECORDED_FRAME_FIELDS' if rows == count and has_fields else 'FAIL_MISSING_FIELDS'
        cal = m.get('calibration',{})
        # KINECTTRACE_COMPLETE_POLYNOMIAL_CALIBRATION_V1
        checks['calibration'] = _kinecttrace_calibration_status(cal)
        codec = m.get('storage_codec')
        if codec not in ('zstd-frame-v1', 'raw-frame-v1', None):
            raise ValueError(f'unsupported storage_codec {codec!r}')
        z = _zstd() if codec == 'zstd-frame-v1' else None
        files = m.get('stream_files', {})
        for stream, frame_size in STREAM_BYTES.items():
            if progress is not None:
                progress(stream, list(STREAM_BYTES).index(stream), len(STREAM_BYTES))
            name = files.get(stream, f'{stream}.frames.zst' if z else f'{stream}.frames')
            if not isinstance(name, str) or Path(name).name != name:
                checks[stream] = 'FAIL_INVALID_STREAM_PATH'; continue
            fp = root/name
            if not fp.is_file():
                checks[stream] = 'FAIL_MISSING_STREAM'; continue
            digest = hashlib.sha256()
            actual = 0
            try:
                if z:
                    dest = ctypes.create_string_buffer(frame_size)
                    with fp.open('rb') as src:
                        for _ in range(count):
                            header = src.read(8)
                            if len(header) != 8: raise ValueError('truncated length header')
                            n = struct.unpack('<Q',header)[0]
                            if not 0 < n <= 2*frame_size + 1024:
                                raise ValueError(f'invalid compressed record length: {n}')
                            compressed = src.read(n)
                            if len(compressed) != n: raise ValueError('truncated zstd record')
                            result = z.ZSTD_decompress(dest, frame_size, compressed, n)
                            if z.ZSTD_isError(result) or result != frame_size:
                                raise ValueError(f'zstd decompression/size failure at frame {actual}')
                            digest.update(dest.raw)
                            actual += 1
                        if src.read(1): raise ValueError('trailing bytes after frame records')
                else:
                    with fp.open('rb') as src:
                        for _ in range(count):
                            b = src.read(frame_size)
                            if len(b) != frame_size: raise ValueError('truncated raw frame')
                            digest.update(b); actual += 1
                        if src.read(1): raise ValueError('trailing bytes after frame records')
                expected = m.get('stream_sha256',{}).get(stream)
                checks[stream] = f'PASS ({actual} decompressed frames, SHA256 verified)' if actual == count and expected == digest.hexdigest() else 'FAIL_STREAM_SHA256'
            except (OSError,ValueError) as e:
                checks[stream] = f'FAIL_ARCHIVE ({e})'
    except (OSError,ValueError,KeyError,TypeError, json.JSONDecodeError) as e:
        checks['frame_manifest'] = f'FAIL_ARCHIVE ({e})'
    if progress is not None and all(s in checks for s in STREAM_BYTES):
        progress('archive checks complete', len(STREAM_BYTES), len(STREAM_BYTES))
    must = ('frame_manifest','frame_index','frame_metadata','calibration',*STREAM_BYTES)
    return checks, all(checks.get(k,'').startswith('PASS') for k in must)


