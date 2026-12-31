"""Optional offline libfreenect2 XYZ; original evidence remains read-only."""
from __future__ import annotations
import ctypes
import hashlib
import json
from pathlib import Path
import math
import numpy as np

IR_FIELDS = ('fx','fy','cx','cy','k1','k2','k3','p1','p2')
COLOR_FIELDS = ('fx','fy','cx','cy','shift_d','shift_m',
    'mx_x3y0','mx_x0y3','mx_x2y1','mx_x1y2','mx_x2y0','mx_x0y2',
    'mx_x1y1','mx_x1y0','mx_x0y1','mx_x0y0',
    'my_x3y0','my_x0y3','my_x2y1','my_x1y2','my_x2y0','my_x0y2',
    'my_x1y1','my_x1y0','my_x0y1','my_x0y0')


def _full_calibration(recording, calibration):
    # No hidden lookup and no substitution of calibration without provenance.
    if calibration is None:
        source = recording.calibration
        origin = 'recording manifest'
    elif isinstance(calibration, (str, Path)):
        path = Path(calibration).expanduser().resolve(strict=True)
        if not path.is_file():
            raise ValueError('Geometry calibration must be a JSON manifest')
        raw = path.read_bytes()
        source = json.loads(raw)
        origin = f'{path} (sha256:{hashlib.sha256(raw).hexdigest()})'
    elif isinstance(calibration, dict):
        source = calibration
        origin = 'caller-supplied calibration dictionary (unverified provenance)'
    else:
        raise TypeError('calibration must be manifest path, dictionary, or None')
    if not isinstance(source, dict):
        raise ValueError('Calibration is not an object')
    params = source.get('calibration', source)
    if not isinstance(params, dict):
        raise ValueError('Missing camera calibration object')
    # Older preserved manifests store camera identity outside calibration.
    # Accept only an unambiguous archived camera serial, never an inferred one.
    serials = []
    def collect_serials(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in ('serial', 'camera_serial') and isinstance(value, (str, int)):
                    serials.append(str(value))
                elif isinstance(value, (dict, list)):
                    collect_serials(value)
        elif isinstance(node, list):
            for value in node:
                collect_serials(value)
    collect_serials(source)
    serial = serials[0] if serials and len(set(serials)) == 1 else None
    current = recording.calibration
    expected = current.get('serial') if isinstance(current, dict) else None
    if not serial or not expected or str(serial) != str(expected):
        raise ValueError('Calibration camera serial missing or does not match recording')
    ir, color = params.get('ir'), params.get('color')
    if not isinstance(ir, dict) or not isinstance(color, dict):
        raise ValueError('Missing IR/color camera calibration')
    for group, fields, label in ((ir,IR_FIELDS,'IR'),(color,COLOR_FIELDS,'color')):
        for key in fields:
            value = group.get(key)
            if type(value) not in (float,int) or not math.isfinite(value):
                raise ValueError(f'Missing/invalid {label} calibration field: {key}')
            if key in ('fx','fy') and value <= 0:
                raise ValueError(f'Invalid {label} focal length: {key}')
    # The source matches camera serial, and the archived run's preserved intrinsics.
    for label, group in (('ir',ir),('color',color)):
        reference = current.get(label) or {}
        for key in ('fx','fy','cx','cy'):
            if key not in reference or not math.isclose(float(group[key]), float(reference[key]),
                rel_tol=1e-6, abs_tol=1e-4):
                raise ValueError(f'Calibration does not match recording: {label}.{key}')
    return (np.array([ir[k] for k in IR_FIELDS], dtype=np.float32),
            np.array([color[k] for k in COLOR_FIELDS], dtype=np.float32), origin)


def _native_library_candidates():
    """Discover optional libfreenect2; no workstation-specific SDK paths."""
    import ctypes.util
    import os
    import shutil
    import subprocess

    # The separately installed native runtime is relative to the environment.
    import sys
    yield Path(sys.prefix) / "native" / "libfreenect2.so.0.4.0"

    # Deployment may place libfreenect2 beside the geometry bridge.
    pkg = Path(__file__).resolve().parent
    for folder in (pkg, pkg / '_native_libs'):
        for name in ('libfreenect2.so.0.4', 'libfreenect2.so',
                     'libfreenect2.so.0.4.0'):
            yield folder / name

    # Supported optional environment overrides, for non-system installs.
    explicit = os.environ.get('KINECTTRACE_FREENECT2_LIBRARY')
    if explicit:
        yield Path(explicit).expanduser()
    prefix = os.environ.get('KINECTTRACE_FREENECT2_PREFIX')
    if prefix:
        base = Path(prefix).expanduser()
        for libdir in ('lib', 'lib64'):
            for name in ('libfreenect2.so.0.4', 'libfreenect2.so',
                         'libfreenect2.so.0.4.0'):
                yield base / libdir / name

    # pkg-config is the normal source for system and custom Linux installations.
    if shutil.which('pkg-config'):
        proc = subprocess.run(['pkg-config', '--variable=libdir', 'libfreenect2'],
                              capture_output=True, text=True, check=False)
        if proc.returncode == 0 and proc.stdout.strip():
            folder = Path(proc.stdout.strip())
            for name in ('libfreenect2.so.0.4', 'libfreenect2.so',
                         'libfreenect2.so.0.4.0'):
                yield folder / name

    # Dynamic loader's configured standard libraries.
    found = ctypes.util.find_library('freenect2')
    if found:
        yield found
    for folder in (Path('/usr/local/lib'), Path('/usr/lib'),
                   Path('/usr/local/lib64'), Path('/usr/lib64')):
        for name in ('libfreenect2.so.0.4', 'libfreenect2.so'):
            yield folder / name


def _open_geometry_bridge(library):
    """Load optional bridge without requiring LD_LIBRARY_PATH exports."""
    try:
        return ctypes.CDLL(str(library))
    except OSError as first_error:
        # An installed bridge may link against an out-of-path libfreenect2.
        # Preloading that exact library by absolute path satisfies ELF DT_NEEDED.
        candidates = set()
        failures = []
        for candidate in _native_library_candidates():
            key = str(candidate)
            if key in candidates:
                continue
            candidates.add(key)
            if isinstance(candidate, Path) and not candidate.is_file():
                continue
            try:
                ctypes.CDLL(key, mode=getattr(ctypes, 'RTLD_GLOBAL', 0))
                return ctypes.CDLL(str(library))
            except OSError as exc:
                failures.append(f'{key}: {exc}')
        raise RuntimeError(
            'Cannot load KinectTrace native geometry or its libfreenect2 dependency. '
            'Install libfreenect2 with your system loader/pkg-config, or set '
            'KINECTTRACE_FREENECT2_PREFIX to the installed library prefix. '
            f'Original loader error: {first_error}'
        ) from first_error


def depth_to_xyz(recording, index, *, calibration=None):
    """Verified depth frame -> (424,512,3) XYZ float32 meters; invalid is NaN.

    Calibration must contain complete libfreenect2 factory coefficients from
    the same camera and matching the recording's archived intrinsics.
    The optional path can be an earlier original evidence manifest.
    """
    recording._validate(index)
    ir, color, _origin = _full_calibration(recording, calibration)
    import sys

    candidates = (
        Path(sys.prefix) / 'native' / '_kinecttrace_geometry.so',
        Path(__file__).with_name('_kinecttrace_geometry.so'),
    )
    library = next((p for p in candidates if p.is_file()), None)
    if library is None:
        raise RuntimeError(
            'Native geometry extension unavailable. Install the KinectTrace '
            'native runtime and geometry dependencies; see the hardware guide.'
        )
    lib = _open_geometry_bridge(library)
    fn = lib.kinecttrace_depth_xyz
    ptr = ctypes.POINTER(ctypes.c_float)
    fn.argtypes = (ptr, ptr, ptr, ptr)
    fn.restype = ctypes.c_int
    depth = np.ascontiguousarray(recording.depth(index), dtype=np.float32)
    if depth.shape != (424, 512):
        raise ValueError('Unexpected depth shape')
    output = np.empty((424, 512, 3), dtype=np.float32)
    if fn(depth.ctypes.data_as(ptr), ir.ctypes.data_as(ptr),
          color.ctypes.data_as(ptr), output.ctypes.data_as(ptr)) != 0:
        raise RuntimeError('libfreenect2 Registration failed')
    output.flags.writeable = False
    return output
