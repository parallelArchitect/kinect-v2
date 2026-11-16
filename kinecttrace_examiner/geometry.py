"""Strict, bounded PLY geometry reader and deterministic browser preview.

No mesh reconstruction, interpolation, remapping or claims about floor alignment.
Full original PLY stays on disk; only a deterministic stride is served to the UI.
"""
from __future__ import annotations
import math
import struct
from pathlib import Path

_TYPES = {'char': 'b', 'uchar': 'B', 'short': 'h', 'ushort': 'H',
          'int': 'i', 'uint': 'I', 'float': 'f', 'double': 'd',
          'int8': 'b', 'uint8': 'B', 'int16': 'h', 'uint16': 'H',
          'int32': 'i', 'uint32': 'I', 'float32': 'f', 'float64': 'd'}
MAX_VERTICES = 1_000_000
MAX_HEADER = 65536


def read_ply(path: Path, max_preview: int = 18000) -> dict:
    """Read original PLY's vertex records, expose measured XYZ in meters.

    Supports ASCII and binary little-endian vertex properties (scalar only).
    Deliberately rejects ambiguous, truncated, and unsupported layouts.
    """
    path = Path(path)
    if not 1 <= max_preview <= 50_000:
        raise ValueError('Invalid preview limit')
    with path.open('rb') as f:
        if f.readline() != b'ply\n':
            raise ValueError('Not a PLY file')
        fmt = None
        properties = []
        vertex_count = None
        element = None
        header_size = 4
        for _ in range(1024):
            line = f.readline()
            header_size += len(line)
            if not line or header_size > MAX_HEADER:
                raise ValueError('PLY header incomplete or oversized')
            text = line.decode('ascii').strip()
            fields = text.split()
            if not fields:
                continue
            if fields[0] == 'end_header':
                break
            if fields[0] == 'format':
                if len(fields) != 3 or fmt is not None:
                    raise ValueError('Invalid PLY format declaration')
                fmt = fields[1]
            elif fields[0] == 'element':
                if len(fields) != 3:
                    raise ValueError('Invalid PLY element declaration')
                element = fields[1]
                if element == 'vertex':
                    vertex_count = int(fields[2])
            elif fields[0] == 'property' and element == 'vertex':
                if len(fields) != 3 or fields[1] not in _TYPES:
                    raise ValueError('Unsupported PLY vertex property')
                properties.append((fields[2], fields[1]))
        else:
            raise ValueError('Missing PLY end_header')
        if fmt not in ('ascii', 'binary_little_endian'):
            raise ValueError(f'Unsupported PLY encoding: {fmt}')
        if vertex_count is None or not 0 <= vertex_count <= MAX_VERTICES:
            raise ValueError('Unreasonable PLY vertex count')
        names = [p[0] for p in properties]
        if len(names) != len(set(names)) or not {'x','y','z'}.issubset(names):
            raise ValueError('PLY must have unique x/y/z vertex properties')
        xyz_index = [names.index(n) for n in ('x','y','z')]
        has_rgb = all(n in names for n in ('red','green','blue'))
        rgb_index = [names.index(n) for n in ('red','green','blue')] if has_rgb else None
        stride = max(1, math.ceil(vertex_count / max_preview))
        coords, colors = [], []
        accepted = 0
        bounds = [[math.inf, -math.inf] for _ in range(3)]
        if fmt == 'binary_little_endian':
            record = struct.Struct('<' + ''.join(_TYPES[t] for _, t in properties))
            if not record.size:
                raise ValueError('PLY vertex struct empty')
            for i in range(vertex_count):
                data = f.read(record.size)
                if len(data) != record.size:
                    raise ValueError('Truncated PLY vertices')
                values = record.unpack(data)
                xyz = [float(values[j]) for j in xyz_index]
                if not all(math.isfinite(v) for v in xyz) or xyz[2] <= 0:
                    continue
                accepted += 1
                for k, v in enumerate(xyz):
                    bounds[k][0] = min(bounds[k][0], v)
                    bounds[k][1] = max(bounds[k][1], v)
                if i % stride == 0:
                    coords.append([round(v, 6) for v in xyz])
                    if has_rgb:
                        colors.append([max(0, min(255, int(values[j]))) for j in rgb_index])
        else:
            for i in range(vertex_count):
                line = f.readline()
                if not line:
                    raise ValueError('Truncated ASCII PLY vertices')
                fields = line.split()
                if len(fields) != len(properties):
                    raise ValueError('Invalid ASCII PLY vertex row')
                xyz = [float(fields[j]) for j in xyz_index]
                if not all(math.isfinite(v) for v in xyz) or xyz[2] <= 0:
                    continue
                accepted += 1
                for k, v in enumerate(xyz):
                    bounds[k][0] = min(bounds[k][0], v)
                    bounds[k][1] = max(bounds[k][1], v)
                if i % stride == 0:
                    coords.append([round(v, 6) for v in xyz])
                    if has_rgb:
                        colors.append([max(0, min(255, int(fields[j]))) for j in rgb_index])
        return {'format': fmt, 'total_vertices': vertex_count,
                'valid_positive_z_vertices': accepted, 'preview_vertices': len(coords),
                'preview_stride': stride, 'xyz_m': coords,
                'rgb': colors if has_rgb else None,
                'bounds_xyz_m': bounds if accepted else None,
                'coordinate_frame': 'PLY native coordinates; no rotation, floor fitting or registration performed'}
