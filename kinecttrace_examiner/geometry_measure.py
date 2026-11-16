"""Read-only measurements of original PLY vertex records; never measure browser preview.

Instruments: point separation, total-least-squares local plane, local sampling geometry.
No claim of intrinsic calibration, floor alignment, anatomical landmarks, area or volume.
"""
from __future__ import annotations
import hashlib
import math
import struct
from pathlib import Path

from .geometry import _TYPES, MAX_HEADER, MAX_VERTICES


def _hash(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def read_original_xyz(path, *, expected_sha256=None):
    """Return (Nx3 float64 XYZ, original vertex indices, hash); valid finite Z>0 only.

    Bounded to MAX_VERTICES. No rounding, decimation, registration, or repair.
    """
    import numpy as np
    path = Path(path).resolve(strict=True)
    before = _hash(path)
    if expected_sha256 is not None and before != expected_sha256:
        raise ValueError('PLY evidence SHA-256 no longer matches displayed source')
    with path.open('rb') as f:
        if f.readline() != b'ply\n':
            raise ValueError('Not a PLY file')
        size = 4; fmt = None; element = None; count = None; props = []
        for _ in range(1024):
            line = f.readline(); size += len(line)
            if not line or size > MAX_HEADER:
                raise ValueError('PLY header incomplete/oversized')
            terms = line.decode('ascii').strip().split()
            if not terms:
                continue
            if terms[0] == 'end_header':
                break
            if terms[0] == 'format':
                if len(terms) != 3 or fmt is not None:
                    raise ValueError('Invalid format declaration')
                fmt = terms[1]
            elif terms[0] == 'element':
                if len(terms) != 3:
                    raise ValueError('Invalid element declaration')
                element = terms[1]
                if element == 'vertex':
                    count = int(terms[2])
            elif terms[0] == 'property' and element == 'vertex':
                if len(terms) != 3 or terms[1] not in _TYPES:
                    raise ValueError('Unsupported scalar vertex property')
                props.append((terms[2], terms[1]))
        else:
            raise ValueError('Missing PLY end_header')
        if fmt not in ('ascii', 'binary_little_endian') or count is None or not 0 <= count <= MAX_VERTICES:
            raise ValueError('Unsupported format or vertex count')
        names = [n for n, _ in props]
        if len(set(names)) != len(names) or not {'x', 'y', 'z'} <= set(names):
            raise ValueError('PLY requires unique XYZ vertex fields')
        positions = [names.index(k) for k in ('x','y','z')]
        if fmt == 'binary_little_endian':
            types = {'b':'i1','B':'u1','h':'<i2','H':'<u2','i':'<i4','I':'<u4','f':'<f4','d':'<f8'}
            dtype = np.dtype([(f'field_{i}', types[_TYPES[t]]) for i, (_,t) in enumerate(props)])
            raw = f.read(count * dtype.itemsize)
            if len(raw) != count * dtype.itemsize:
                raise ValueError('Truncated binary PLY vertices')
            array = np.frombuffer(raw, dtype=dtype, count=count)
            xyz = np.column_stack([array[f'field_{i}'].astype(np.float64) for i in positions])
        else:
            xyz = np.empty((count,3), dtype=np.float64)
            for i in range(count):
                row = f.readline()
                if not row:
                    raise ValueError('Truncated ASCII PLY vertices')
                parts = row.split()
                if len(parts) != len(props):
                    raise ValueError('Malformed ASCII PLY vertex')
                xyz[i] = [float(parts[k]) for k in positions]
    after = _hash(path)
    if before != after:
        raise ValueError('PLY source changed during analysis')
    good = np.isfinite(xyz).all(axis=1) & (xyz[:,2] > 0)
    return xyz[good], np.flatnonzero(good), before


def _records(path, indices, expected_sha256):
    import numpy as np
    xyz, original_indices, source_hash = read_original_xyz(path, expected_sha256=expected_sha256)
    ids = np.asarray(indices, dtype=np.int64)
    if ids.size < 1 or ids.size > 2 or any(not isinstance(k, int) or isinstance(k,bool) for k in indices):
        raise ValueError('Expected one or two original integer vertex indices')
    # Searchsorted requires strictly increasing original indices, guaranteed by file order.
    pos = np.searchsorted(original_indices, ids)
    if (pos >= len(original_indices)).any() or not np.array_equal(original_indices[pos], ids):
        raise ValueError('Selected original vertex is not a valid finite positive-Z sample')
    return xyz, original_indices, xyz[pos], source_hash


def measure(path, *, method, indices, expected_sha256, radius_m=None):
    """Report meters from original XYZ, sample-only quantities, provenance and constraints.

    'distance': two original indices. 'plane'/'surface': one anchor index and
    examiner-chosen radius in meters; all original valid vertices are candidates.
    """
    import numpy as np
    if method not in ('distance', 'plane', 'surface'):
        raise ValueError('Unsupported geometry instrument')
    if not isinstance(indices, list) or len(indices) != (2 if method == 'distance' else 1):
        raise ValueError('Incorrect number of selected original indices')
    if not isinstance(expected_sha256, str) or len(expected_sha256) != 64:
        raise ValueError('Displayed PLY SHA-256 is required')
    xyz, original_indices, anchors, source_hash = _records(path, indices, expected_sha256)
    base = {'schema':'kinecttrace.geometry_measure.v1', 'instrument':method,
            'source_file':str(Path(path).resolve()), 'source_sha256':source_hash,
            'coordinate_frame':'Preserved PLY native XYZ; no floor alignment or camera registration',
            'units':'m', 'original_vertex_indices':indices,
            'selected_xyz_m':anchors.tolist(), 'valid_original_vertices':len(original_indices),
            'sampling':'All finite, positive-Z original PLY vertices; no browser preview used'}
    if method == 'distance':
        dist = math.dist(anchors[0],anchors[1])
        return {**base, 'distance_m':dist, 'distance_mm':dist*1000,
                'delta_xyz_m':(anchors[1]-anchors[0]).tolist(),
                'limitation':'Straight-line distance between two observed surface vertices, not anatomical landmarks'}
    if not isinstance(radius_m,(float,int)) or isinstance(radius_m,bool) or not math.isfinite(radius_m) or radius_m <= 0:
        raise ValueError('Examiner must provide a positive finite neighborhood radius in meters')
    center = anchors[0]
    distances2 = np.sum((xyz-center)**2, axis=1)
    inside = distances2 <= float(radius_m)**2
    selection = xyz[inside]
    selection_ids = original_indices[inside]
    if len(selection) < 3:
        raise ValueError('Neighborhood contains fewer than 3 observed vertices')
    base.update(radius_m=float(radius_m), neighborhood_center_xyz_m=center.tolist(),
                neighborhood_vertices=int(len(selection)), neighborhood_first_original_index=int(selection_ids[0]),
                neighborhood_last_original_index=int(selection_ids[-1]))
    mins = selection.min(axis=0); maxs = selection.max(axis=0)
    base.update(bounds_xyz_m=np.column_stack((mins,maxs)).tolist(),
                extent_xyz_m=(maxs-mins).tolist())
    if method == 'plane':
        mean = selection.mean(axis=0)
        centered = selection-mean
        # Orthogonal least-squares, no robust outlier rejection or floor assumption.
        covariance = centered.T @ centered / len(selection)
        eigenvalues, eigenvectors = np.linalg.eigh(covariance)
        if eigenvalues[1] <= 1e-16:
            raise ValueError('Selected vertices do not span a well-defined plane')
        normal = eigenvectors[:,0]
        # Fix sign deterministically; plane orientation remains intrinsically unsigned.
        axis = int(np.argmax(abs(normal)))
        if normal[axis] < 0: normal = -normal
        residual = centered @ normal
        return {**base, 'fit':'Orthogonal total least squares (PCA), no RANSAC',
                'normal_xyz':normal.tolist(), 'plane_offset_m':float(-normal @ mean),
                'centroid_xyz_m':mean.tolist(), 'rms_orthogonal_residual_m':float(np.sqrt(np.mean(residual**2))),
                'max_abs_residual_m':float(np.max(abs(residual))),
                'eigenvalues_m2':eigenvalues.tolist(),
                'limitation':'Local least-squares fit to visible surfaces; neither floor alignment nor a hardware accuracy estimate'}
    # Surface means sampling/shape descriptors, NOT area/closed-surface reconstruction.
    # scipy is needed only for nearest-neighbor surface mode, not distance/plane.
    from scipy.spatial import cKDTree
    nearest = cKDTree(selection).query(selection, k=2)[0][:,1]
    return {**base, 'sampling_analysis':'Euclidean nearest-neighbor spacing within the selected original-vertex neighborhood',
            'nearest_neighbor_m':{'min':float(nearest.min()), 'median':float(np.median(nearest)),
                                  'mean':float(nearest.mean()), 'p95':float(np.percentile(nearest,95)),
                                  'max':float(nearest.max())},
            'limitation':'Sample spacing and XYZ bounds are not surface area, mesh quality, or sensor uncertainty'}
