"""Decoded Kinect v2 float32 depth samples and reversible source provenance.

Depth cache consists of native replay-produced, 512x424 little-endian f32 mm,
never a fabricated image or an interpretation of packed .depth recording bytes.
"""
from __future__ import annotations
import hashlib
import json
import math
import os
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path

WIDTH, HEIGHT = 512, 424
FRAME_BYTES = WIDTH * HEIGHT * 4


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def path_for(cache, pair):
    return Path(cache) / f'pair_{pair:06d}.f32'


def manifest_for(cache, pair):
    return Path(cache) / f'pair_{pair:06d}.json'


def get_cached(cache, pair, ticks, source_recording=None):
    path, meta = path_for(cache, pair), manifest_for(cache, pair)
    if not path.is_file() or not meta.is_file():
        return None
    d = json.loads(meta.read_text())
    if (d.get('pair_index') != pair or d.get('depth_timestamp_ticks') != int(ticks)
            or d.get('format') != 'kinect_v2_replay_float32_le_mm_512x424'):
        raise ValueError('Cached depth provenance mismatch')
    if source_recording is not None and d.get('source_recording') != str(source_recording):
        raise ValueError('Cached depth recording mismatch')
    if path.stat().st_size != FRAME_BYTES or sha(path) != d.get('depth_sha256'):
        raise ValueError('Cached depth file size/hash mismatch')
    return d


def _chunk(kind, payload):
    content = kind + payload
    return struct.pack('>I', len(payload)) + content + struct.pack('>I', zlib.crc32(content) & 0xffffffff)


def render_depth(path):
    """PNG quick-look generated from *actual* Float depth, preserving raw cache.

    PNG is dynamically linearly scaled in observed millimeters; not quantitative
    in itself. The exact values remain in the .f32 cache and sample API.
    """
    raw = Path(path).read_bytes()
    if len(raw) != FRAME_BYTES:
        raise ValueError('Invalid raw Kinect depth dimensions')
    values = [v[0] for v in struct.iter_unpack('<f', raw)]
    good = [v for v in values if math.isfinite(v) and v > 0]
    if not good:
        lo = hi = None
        pixels = bytes(WIDTH * HEIGHT)
    else:
        lo, hi = min(good), max(good)
        span = hi - lo
        pixels = bytes(0 if not math.isfinite(v) or v <= 0 else
                       (128 if span == 0 else 1 + round(254 * (v-lo)/span)) for v in values)
    scanlines = b''.join(b'\x00' + pixels[i*WIDTH:(i+1)*WIDTH] for i in range(HEIGHT))
    ihdr = struct.pack('>IIBBBBB', WIDTH, HEIGHT, 8, 0, 0, 0, 0)
    png = b'\x89PNG\r\n\x1a\n' + _chunk(b'IHDR', ihdr) + _chunk(b'IDAT', zlib.compress(scanlines, 5)) + _chunk(b'IEND', b'')
    return png, {'min_depth_mm': lo, 'max_depth_mm': hi,
                 'valid_depth_pixels': len(good), 'width': WIDTH, 'height': HEIGHT,
                 'representation': 'linear_minmax_preview; black=invalid; exact mm via sample API'}


def sample(path, x, y):
    if not 0 <= x < WIDTH or not 0 <= y < HEIGHT:
        raise IndexError('Depth pixel outside 512x424 frame')
    with Path(path).open('rb') as f:
        f.seek((y * WIDTH + x) * 4)
        raw = f.read(4)
    if len(raw) != 4:
        raise ValueError('Truncated depth source')
    v = struct.unpack('<f', raw)[0]
    return v if math.isfinite(v) and v > 0 else None


def export_depth(helper, recording, pair, ticks, cache, timeout=120):
    """Explicit examiner-triggered export of ONE replayed original depth frame.

    Native helper outputs a single 512x424 Float(mm) buffer. Never modifies
    recording; cache directory must be outside the recording tree.
    """
    helper = Path(helper).expanduser().resolve()
    recording = Path(recording).expanduser().resolve()
    cache = Path(cache).expanduser().resolve()
    if cache == recording or cache.is_relative_to(recording):
        raise ValueError('Depth cache must be outside immutable recording')
    existing = get_cached(cache, pair, ticks, recording)
    if existing:
        return existing
    if not helper.is_file() or not os.access(helper, os.X_OK):
        raise FileNotFoundError(f'Executable native replay helper missing: {helper}')
    cache.mkdir(parents=True, exist_ok=True)
    output, meta = path_for(cache, pair), manifest_for(cache, pair)
    if output.exists() or meta.exists():
        raise FileExistsError('Partial/preexisting depth cache entry; refusing overwrite')
    tmp = tempfile.NamedTemporaryFile(prefix='.kinecttrace_depth_', dir=cache, delete=False)
    tmp.close()
    temp_path = Path(tmp.name)
    try:
        p = subprocess.run([str(helper), str(recording), str(int(ticks)), str(temp_path), str(int(timeout))],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout+10)
        if p.returncode != 0:
            raise RuntimeError(f'Native depth replay failed: {p.stderr[-1200:]}')
        if temp_path.stat().st_size != FRAME_BYTES:
            raise ValueError('Native replay output invalid size')
        digest = sha(temp_path)
        metadata = {'pair_index': pair, 'depth_timestamp_ticks': int(ticks),
                    'source_recording': str(recording),
                    'format': 'kinect_v2_replay_float32_le_mm_512x424',
                    'depth_sha256': digest,
                    'native_helper_sha256': sha(helper),
                    'method': 'libfreenect2 Freenect2Replay CPU depth frame Float; no depth correction or interpolation'}
        # Exclusive files, immutable if already present; no silent replacement.
        os.link(temp_path, output)
        try:
            with meta.open('x') as f:
                json.dump(metadata, f, indent=2)
                f.write('\n')
        except BaseException:
            output.unlink()
            raise
        return metadata
    finally:
        temp_path.unlink(missing_ok=True)
