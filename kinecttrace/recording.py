"""Read-only recording-level access to preserved Kinect v2 native evidence.

No acquisition; ZSTD decoded and SHA-256 verified only on frame requests.
All timing values and calibration are preserved source metadata, not inferred.
"""
from __future__ import annotations
import copy
import json
from pathlib import Path
from ._native_recording_adapter import NativeBGRA, NativeFloat32, is_native


class NativeRecording:
    """Developer-facing access to a native zstd-frame-v1 RGB/depth/IR recording.

    Pass either the recording directory or its kinect/rgb_evidence directory.
    Use a context manager for deterministic cleanup; only requested frames decode.
    """
    def __init__(self, recording):
        path = Path(recording).expanduser().resolve(strict=True)
        rgb = path if is_native(path) else path / 'kinect' / 'rgb_evidence'
        if not rgb.is_dir() or not is_native(rgb):
            raise ValueError('Not a native zstd-frame-v1 RGB evidence directory')
        self.source = rgb
        self._rgb = NativeBGRA(rgb)
        self._depth = None
        self._ir = None
        self._rgb_stream = None
        self._depth_stream = None
        self._ir_stream = None
        self._manifest = json.loads((rgb / 'manifest.json').read_text(encoding='utf-8'))
        self.frame_count = len(self._rgb.rows)
        self._color_frame_bytes = self._rgb.stat().st_size // self.frame_count
        self.streams = tuple(s for s in ('color_bgra', 'depth_native', 'ir_native')
                             if (rgb / (s + '.frames.zst')).is_file())

    @classmethod
    def open(cls, recording):
        return cls(recording)

    @property
    def calibration(self):
        return copy.deepcopy(self._manifest.get('calibration'))

    def calibration_report(self):
        """Human-readable camera calibration; raw calibration remains structured.

        Missing calibration fields are identified, never inferred.
        """
        data = self.calibration
        if not isinstance(data, dict):
            return 'KINECTTRACE — CAMERA CALIBRATION\nSTATUS: CALIBRATION NOT RECORDED'

        def camera(label, key):
            intrinsics = data.get(key)
            lines = ['', label]
            if not isinstance(intrinsics, dict):
                return lines + ['  Intrinsics       : NOT RECORDED']
            for field, name in (('fx', 'Focal Length X'),
                                ('fy', 'Focal Length Y'),
                                ('cx', 'Principal X'),
                                ('cy', 'Principal Y')):
                value = intrinsics.get(field)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    from math import isfinite
                    formatted = f'{value:.6f} px' if isfinite(value) else 'INVALID'
                else:
                    formatted = 'NOT RECORDED'
                lines.append(f'  {name:<16}: {formatted}')
            return lines

        lines = ['KINECTTRACE — CAMERA CALIBRATION',
                 '─────────────────────────────────────',
                 f"Camera Serial: {data.get('serial') or 'NOT RECORDED'}"]
        lines.extend(camera('DEPTH / INFRARED CAMERA', 'ir'))
        lines.extend(camera('RGB CAMERA', 'color'))
        lines.extend(['',
                      'Depth-to-RGB Extrinsics : '
                      + ('RECORDED' if data.get('extrinsics') is not None
                         else 'NOT RECORDED'),
                      'White Balance Readback : '
                      + str(data.get('white_balance_readback', 'NOT RECORDED')),
                      '',
                      'STATUS: ' + ('INTRINSICS RECORDED' if
                                   isinstance(data.get('ir'), dict) and
                                   isinstance(data.get('color'), dict)
                                   else 'INCOMPLETE CALIBRATION')])
        return '\n'.join(lines)

    def frame_metadata(self, index, *, format=None):
        """Return source metadata, or human-readable text with format='pretty'."""
        if type(index) is not int or not 0 <= index < self.frame_count:
            raise IndexError('Frame index out of range')
        data = copy.deepcopy(self._rgb.rows[index])
        if format is None:
            return data
        if format == 'pretty':
            from pprint import pformat
            return pformat(data, sort_dicts=False)
        raise ValueError("format must be None or 'pretty'")

    def color(self, index):
        """Verified original 1080x1920x4 read-only uint8 BGRA/BGRX view."""
        import numpy as np
        self._validate(index)
        if self._rgb_stream is None:
            self._rgb_stream = self._rgb.open('rb')
        self._rgb_stream.seek(index * self._color_frame_bytes)
        return np.frombuffer(self._rgb_stream.read(self._color_frame_bytes),
                             dtype=np.uint8).reshape(1080, 1920, 4)

    def depth(self, index):
        """Verified native 424x512 read-only float32 depth, millimeters."""
        self._validate(index)
        if self._depth is None:
            self._depth = NativeFloat32(self.source, 'depth_native')
            self._depth_stream = self._depth.open()
        return self._depth_stream.array(index)

    def infrared(self, index):
        """Verified native 424x512 read-only float32 infrared samples."""
        self._validate(index)
        if self._ir is None:
            self._ir = NativeFloat32(self.source, 'ir_native')
            self._ir_stream = self._ir.open()
        return self._ir_stream.array(index)

    def synchronized_frame(self, index):
        """Return verified streams associated by their recorded archive index.

        Association does not establish simultaneous sensor exposure.
        """
        self._validate(index)
        metadata = self.frame_metadata(index)

        return {
            'index': index,
            'color': self.color(index),
            'depth': self.depth(index),
            'infrared': self.infrared(index),
            'metadata': metadata,
            'calibration': self.calibration,
            'association': 'recorded_archive_index',
        }

    def depth_to_xyz(self, index, *, calibration=None):
        """Offline calibrated depth XYZ, float32 meters; invalid pixels are NaN."""
        from ._native_geometry import depth_to_xyz
        return depth_to_xyz(self, index, calibration=calibration)

    def verify(self, indices=None):
        """Verify selected frames and return an evidence-backed acceptance summary.

        This is sampled verification, not certification of the full recording.
        All three streams are SHA-256 checked by the existing readers.
        """
        from math import isfinite
        if indices is None:
            n = self.frame_count
            indices = tuple(dict.fromkeys((0, min(100, n-1), (n-1)//2, n-1)))
        else:
            indices = tuple(indices)
        if not indices or any(type(i) is not int for i in indices) or len(indices) != len(set(indices)):
            raise ValueError('Invalid or duplicate requested frame indices')
        c = self.calibration
        if not isinstance(c, dict):
            raise ValueError('Missing calibration')
        for camera in ('color', 'ir'):
            intrinsics = c.get(camera)
            if not isinstance(intrinsics, dict) or not all(
                isinstance(intrinsics.get(k), (int, float))
                and isfinite(intrinsics[k])
                and (intrinsics[k] > 0 if k in ('fx', 'fy') else True)
                for k in ('fx', 'fy', 'cx', 'cy')
            ):
                raise ValueError(f'Invalid {camera} calibration')
        lines = []
        for i in indices:
            m = self.frame_metadata(i)
            if not all(type(m.get(k)) is int and m[k] > 0 for k in
                       ('color_timestamp', 'depth_timestamp', 'ir_timestamp')):
                raise ValueError(f'Invalid frame timestamps: {i}')
            color, depth, infrared = self.color(i), self.depth(i), self.infrared(i)
            if (color.shape != (1080, 1920, 4)
                    or depth.shape != (424, 512) or infrared.shape != (424, 512)
                    or depth.dtype.name != 'float32' or infrared.dtype.name != 'float32'
                    or any(x.flags.writeable for x in (color, depth, infrared))):
                raise ValueError(f'Invalid sensor format: {i}')
            lines.append(f'FRAME_{i}=PASS RGB/DEPTH/IR/TIMESTAMPS')
        return '\n'.join((*lines, 'CALIBRATION=PASS', 'PUBLIC_SDK_ACCEPTANCE=PASS',
                          f'FRAMES_TESTED={len(indices)}', 'ORIGINAL_EVIDENCE=READ_ONLY'))

    def _validate(self, index):
        if type(index) is not int or not 0 <= index < self.frame_count:
            raise IndexError('Frame index out of range')
        if self._manifest.get('status') != 'COMPLETE':
            raise ValueError('Incomplete recording evidence')

    def close(self):
        for name in ('_rgb_stream', '_depth_stream', '_ir_stream'):
            stream = getattr(self, name)
            if stream is not None:
                stream.close()
                setattr(self, name, None)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
