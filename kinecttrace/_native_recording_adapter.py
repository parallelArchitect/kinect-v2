"""Read-only compatibility for KinectTrace zstd-frame-v1 RGB evidence.

Provides a seekable *logical* BGRA frame stream without extracting originals.
Every selected frame is verified against preserved uncompressed SHA-256.
No acquisition, changes to BPM, or writes to evidence.
"""
from __future__ import annotations
import ctypes as ct
import ctypes.util
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

FRAME_BYTES = 1920 * 1080 * 4


def _check(ok, message):
    if not ok:
        raise ValueError('NATIVE_RGB_EVIDENCE: ' + message)


def is_native(rgb):
    return (Path(rgb) / 'manifest.json').is_file() and json.loads(
        (Path(rgb) / 'manifest.json').read_text()).get('storage_codec') == 'zstd-frame-v1'


def _native_index(rgb):
    rgb = Path(rgb)
    manifest = json.loads((rgb / 'manifest.json').read_text())
    summary = json.loads((rgb / 'native_writer_summary.json').read_text())
    _check(manifest.get('storage_codec') == summary.get('storage_codec') == 'zstd-frame-v1', 'unsupported codec')
    for src in (manifest, summary):
        _check(src.get('status') == 'COMPLETE' and src.get('failed_writes') == 0
               and src.get('queue_overflow_frames', 0) == 0, 'incomplete acquisition')
    index_bytes = (rgb / 'frames.ndjson').read_bytes()
    idx_hash = hashlib.sha256(index_bytes).hexdigest()
    _check(idx_hash == manifest.get('index_sha256') == summary.get('index_sha256'), 'frame index SHA256 mismatch')
    rows = [json.loads(line) for line in index_bytes.splitlines() if line.strip()]
    _check(bool(rows) and len(rows) == manifest.get('frames') == summary.get('frames'), 'frame count mismatch')
    # Native writer aliases BGRX/BGRA with device-color on supported paths.
    # If the hashes differ, never silently substitute device color for BGRA.
    candidates = ('color_bgra', 'color_device')
    stream = next((name for name in candidates if (rgb / (name + '.frames.zst')).is_file()), None)
    _check(stream is not None, 'no compressed BGRA/device color stream')
    path = rgb / (stream + '.frames.zst')
    cursor = 0
    normalized = []
    for i, row in enumerate(rows):
        _check(row.get('index') == i, f'frame index discontinuity {i}')
        hashes = row.get('stream_sha256') or {}
        _check(isinstance(hashes.get('color_bgra'), str), f'missing BGRA SHA256 at {i}')
        _check(hashes.get(stream) == hashes['color_bgra'], f'BGRA/device color mismatch at {i}')
        rec = (row.get('zstd_record') or {}).get(stream)
        _check(isinstance(rec, list) and len(rec) == 2 and all(type(x) is int for x in rec)
               and rec[0] == cursor and rec[1] >= 9, f'invalid zstd record {i}')
        cursor += rec[1]
        e = dict(row)
        e.update(bytes=FRAME_BYTES, byte_offset=i * FRAME_BYTES,
                 sha256_bgra=hashes['color_bgra'])
        normalized.append(e)
    _check(cursor == path.stat().st_size, 'compressed RGB trailing/truncated bytes')
    full = (summary.get('stream_sha256') or {}).get('color_bgra')
    _check(isinstance(full, str) and len(full) == 64, 'missing aggregate BGRA hash')
    _check((manifest.get('stream_sha256') or {}).get('color_bgra') == full,
           'manifest/summary RGB SHA256 mismatch')
    # physical archive must represent same bytes as declared BGRA stream
    _check((summary.get('stream_sha256') or {}).get(stream) == full,
           'physical stream SHA256 differs from BGRA')
    times = [int(e['capture_return_monotonic_ns']) for e in normalized]
    _check(all(y > x for x, y in zip(times, times[1:])), 'host timestamps out of order')
    return path, normalized, times, full, stream


def frame_index(run):
    rgb = Path(run) / 'kinect' / 'rgb_evidence'
    _p, entries, times, _hash, _name = _native_index(rgb)
    return rgb, entries, times


def manifest(rgb):
    meta = json.loads((Path(rgb) / 'manifest.json').read_text())
    if is_native(rgb):
        _path, _rows, _times, checksum, _stream = _native_index(rgb)
        meta['frames_sha256'] = checksum  # API's historical logical BGRA aggregate
    return meta


class _Decompressor:
    def __init__(self):
        self.lib = ct.CDLL(ct.util.find_library('zstd') or 'libzstd.so.1')
        self.lib.ZSTD_decompress.argtypes = [ct.c_void_p, ct.c_size_t, ct.c_void_p, ct.c_size_t]
        self.lib.ZSTD_decompress.restype = ct.c_size_t
        self.lib.ZSTD_isError.argtypes = [ct.c_size_t]
        self.lib.ZSTD_isError.restype = ct.c_uint

    def read(self, data, frame_bytes=FRAME_BYTES):
        output = ct.create_string_buffer(frame_bytes)
        got = self.lib.ZSTD_decompress(output, frame_bytes, ct.c_char_p(data), len(data))
        _check(not self.lib.ZSTD_isError(got) and got == frame_bytes, 'Zstd decode failed')
        return output.raw


class _FrameStream:
    def __init__(self, source):
        self.owner = source
        self.fd = source.physical.open('rb')
        self.zstd = _Decompressor()
        self.offset = 0

    def seek(self, offset, whence=0):
        _check(whence == 0 and type(offset) is int and offset >= 0
               and offset % FRAME_BYTES == 0, 'seek must address a frame boundary')
        self.offset = offset
        return offset

    def read(self, n=-1):
        _check(n == FRAME_BYTES, 'reader must request exactly one BGRA frame')
        i = self.offset // FRAME_BYTES
        _check(i < len(self.owner.rows), f'RGB frame index out of range {i}')
        row = self.owner.rows[i]
        start, length = row['zstd_record'][self.owner.stream]
        self.fd.seek(start)
        rec = self.fd.read(length)
        _check(len(rec) == length and int.from_bytes(rec[:8], 'little') == length - 8,
               f'compressed record truncated at frame {i}')
        decoded = self.zstd.read(rec[8:])
        _check(hashlib.sha256(decoded).hexdigest() == row['sha256_bgra'],
               f'RGB frame SHA256 mismatch {i}')
        self.offset += FRAME_BYTES
        return decoded

    def close(self):
        self.fd.close()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


class NativeBGRA:
    def __init__(self, rgb):
        self.physical, self.rows, self.times, self.full_sha256, self.stream = _native_index(rgb)

    def open(self, mode='rb'):
        _check(mode == 'rb', 'read-only access required')
        return _FrameStream(self)

    def stat(self):
        return SimpleNamespace(st_size=len(self.rows) * FRAME_BYTES)


def raw_path(rgb):
    rgb = Path(rgb)
    if is_native(rgb):
        return NativeBGRA(rgb)
    return rgb / 'color_bgra.frames'


# BEGIN KINECTTRACE NATIVE FLOAT32 SDK ACCESS V1
# On-demand, read-only native Kinect v2 depth/IR frames; uses the existing ZSTD decoder.
_FLOAT32_STREAMS = frozenset(('depth_native', 'ir_native'))
_FLOAT32_BYTES = 512 * 424 * 4


class NativeFloat32:
    """Verified random-access native 512x424 Float32 depth(mm) or IR evidence.

    Construct once per recording/stream and use open() to read multiple frames
    without repeated index parsing. `frame(i)` returns immutable frame bytes;
    `array(i)` offers a zero-copy, read-only NumPy view over those bytes.
    """
    def __init__(self, rgb, stream):
        import json as _json
        from pathlib import Path as _Path
        _check(stream in _FLOAT32_STREAMS, 'unsupported native Float32 stream')
        self.rgb = _Path(rgb)
        _, self.rows, self.times, _, _ = _native_index(self.rgb)
        self.stream = stream
        self.physical = self.rgb / (stream + '.frames.zst')
        _check(self.physical.is_file(), f'missing {stream} evidence')
        manifest = _json.loads((self.rgb / 'manifest.json').read_text())
        summary = _json.loads((self.rgb / 'native_writer_summary.json').read_text())
        _check((manifest.get('stream_files') or {}).get(stream) == self.physical.name,
               f'{stream} file identity mismatch')
        declared = (summary.get('stream_sha256') or {}).get(stream)
        _check(isinstance(declared, str) and len(declared) == 64 and
               (manifest.get('stream_sha256') or {}).get(stream) == declared,
               f'{stream} aggregate provenance mismatch')
        self.full_sha256 = declared
        cursor = 0
        for i, row in enumerate(self.rows):
            rec = (row.get('zstd_record') or {}).get(stream)
            hashes = row.get('stream_sha256') or {}
            _check(isinstance(hashes.get(stream), str) and len(hashes[stream]) == 64,
                   f'{stream} missing frame SHA256 {i}')
            _check(isinstance(rec, list) and len(rec) == 2 and
                   all(type(v) is int for v in rec) and
                   rec[0] == cursor and rec[1] >= 9,
                   f'{stream} invalid compressed record {i}')
            cursor += rec[1]
        _check(cursor == self.physical.stat().st_size,
               f'{stream} compressed evidence size mismatch')

    def open(self):
        return _NativeFloatStream(self)

    def frame(self, index):
        with self.open() as source:
            return source.frame(index)

    def array(self, index):
        import numpy as _np
        return _np.frombuffer(self.frame(index), dtype='<f4').reshape(424, 512)


class _NativeFloatStream:
    def __init__(self, source):
        self.owner = source
        self.fd = source.physical.open('rb')
        self.zstd = _Decompressor()

    def frame(self, index):
        import hashlib as _hashlib
        _check(type(index) is int and 0 <= index < len(self.owner.rows),
               'native frame index out of range')
        row = self.owner.rows[index]
        start, length = row['zstd_record'][self.owner.stream]
        self.fd.seek(start)
        record = self.fd.read(length)
        _check(len(record) == length and
               int.from_bytes(record[:8], 'little') == length - 8,
               f'{self.owner.stream} truncated record at frame {index}')
        data = self.zstd.read(record[8:], _FLOAT32_BYTES)
        expected = row['stream_sha256'][self.owner.stream]
        _check(_hashlib.sha256(data).hexdigest() == expected,
               f'{self.owner.stream} frame SHA256 mismatch {index}')
        return data

    def array(self, index):
        import numpy as _np
        return _np.frombuffer(self.frame(index), dtype='<f4').reshape(424, 512)

    def close(self):
        self.fd.close()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()
# END KINECTTRACE NATIVE FLOAT32 SDK ACCESS V1
