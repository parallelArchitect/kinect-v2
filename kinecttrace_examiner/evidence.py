from __future__ import annotations
import csv
import hashlib
import json
import math
from pathlib import Path
PARTS = ('hip', 'knee', 'ankle')
KEYPOINTS = {'left': [11, 13, 15], 'right': [12, 14, 16]}
XYZ = ('x_depth_m', 'y_depth_m', 'z_depth_m')


def sha256(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def number(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def verified_path(root, rel):
    p = Path(rel)
    if p.is_absolute() or not p.parts or '..' in p.parts:
        raise ValueError('Invalid evidence relative path')
    candidate = (root / p).resolve()
    if not candidate.is_relative_to(root) or not candidate.is_file():
        raise ValueError(f'Evidence file missing or outside recording: {rel}')
    return candidate


class Evidence:
    def __init__(self, data_dir, v2_dir=None):
        data_dir = Path(data_dir).expanduser().resolve()
        files = {n: data_dir / n for n in ('pairing_report.json', 'pose_report.json', 'native_xyz.csv')}
        for n, p in files.items():
            if not p.is_file():
                raise FileNotFoundError(f'Missing preserved {n}: {p}')
        self.input_sha256 = {n: sha256(p) for n, p in files.items()}
        pair_report = json.loads(files['pairing_report.json'].read_text())
        poses = json.loads(files['pose_report.json'].read_text())
        if pair_report.get('pose_report_sha256') and pair_report['pose_report_sha256'] != self.input_sha256['pose_report.json']:
            raise ValueError('Pose/pair report SHA-256 mismatch')
        self.pairs = pair_report['pairs']
        if not self.pairs:
            raise ValueError('No paired frames')
        self.recording = Path(pair_report['source_recording']).expanduser().resolve()
        if not self.recording.is_dir():
            raise FileNotFoundError(f'Recording directory missing: {self.recording}')
        self.image_paths = []
        for pair in self.pairs:
            self.image_paths.append(verified_path(self.recording, pair['color_path']))
        self.poses = {}
        for item in poses['detections']:
            k = int(item['index'])
            if k in self.poses:
                raise ValueError(f'Duplicate pose index {k}')
            self.poses[k] = item
        for i, pair in enumerate(self.pairs):
            pose = self.poses.get(int(pair['color_index']))
            if pose is None or int(pose['device_timestamp']) != int(pair['color_timestamp']):
                raise ValueError(f'Pose timestamp mismatch for pair {i}')
        self.joints = {}
        with files['native_xyz.csv'].open(newline='') as f:
            reader = csv.DictReader(f)
            if not {'pair_index', 'joint', 'valid', 'match_distance_px', *XYZ}.issubset(reader.fieldnames or []):
                raise ValueError('Unexpected native XYZ schema')
            for row in reader:
                i = int(row['pair_index'])
                if not (0 <= i < len(self.pairs)):
                    raise ValueError('Out-of-range XYZ pair')
                key = (i, row['joint'])
                if key in self.joints:
                    raise ValueError('Duplicate XYZ joint')
                self.joints[key] = row
        self.v2 = {}
        self.v2_hashes = {}
        if v2_dir:
            folder = Path(v2_dir).expanduser().resolve()
            report_path, csv_path = folder / 'report.json', folder / 'measurements.csv'
            if not report_path.is_file() or not csv_path.is_file():
                raise FileNotFoundError(f'V2 report/measurements missing in {folder}')
            report = json.loads(report_path.read_text())
            for name, value in report.get('input_sha256', {}).items():
                if name in self.input_sha256 and value != self.input_sha256[name]:
                    raise ValueError(f'V2 input provenance mismatch: {name}')
            if report.get('measurements_csv_sha256') and sha256(csv_path) != report['measurements_csv_sha256']:
                raise ValueError('V2 measurements hash mismatch')
            self.v2_hashes = {'report.json': sha256(report_path), 'measurements.csv': sha256(csv_path)}
            with csv_path.open(newline='') as f:
                for row in csv.DictReader(f):
                    i = int(row['pair_index'])
                    if i in self.v2 or not 0 <= i < len(self.pairs):
                        raise ValueError('Duplicate or out of range V2 pair')
                    if int(row['color_index']) != int(self.pairs[i]['color_index']):
                        raise ValueError(f'V2 frame mismatch at pair {i}')
                    self.v2[i] = row
        self.title = str(self.recording)
        # Exact pair-indexed preserved PLY only. Never associate a nearby cloud
        # with another frame. Optional independent cloud is visibly marked.
        self.data_dir = data_dir
        self.cloud_paths = {}
        for i in range(len(self.pairs)):
            cloud = data_dir / f'native_xyz.csv_pair_{i:04d}.ply'
            if cloud.is_file() and not cloud.is_symlink():
                self.cloud_paths[i] = cloud.resolve()


    def frame(self, i):
        if not 0 <= i < len(self.pairs):
            raise IndexError('Frame outside recording')
        pair = self.pairs[i]
        pose = self.poses[int(pair['color_index'])]
        keypoints = pose.get('keypoints') or []
        pts = keypoints[0] if pose.get('people') == 1 and len(keypoints) == 1 and len(keypoints[0]) == 17 else None
        markers = {}
        joints = {}
        for side in ('left', 'right'):
            markers[side] = {}
            joints[side] = {}
            for part, idx in zip(PARTS, KEYPOINTS[side]):
                point = pts[idx] if pts is not None else None
                markers[side][part] = [number(v) for v in point[:3]] if point is not None else None
                row = self.joints.get((i, f'{side}_{part}'))
                joints[side][part] = ({'valid': row['valid'] == '1',
                    'xyz_depth_m': [number(row[k]) for k in XYZ],
                    'rgb_depth_match_distance_px': number(row['match_distance_px'])} if row else None)
        record = self.v2.get(i)
        fields = ('transition_status', 'sequence_increment', 'device_dt_s',
                  'thigh_length_m', 'shank_length_m', 'surface_knee_flexion_deg',
                  'delta_knee_position_m', 'knee_displacement_speed_m_s',
                  'max_rgb_depth_match_px', 'pair_delta_ms')
        v2 = {k: (record[k] if k == 'transition_status' else number(record.get(k))) for k in fields} if record else None
        return {'pair_index': i, 'total_pairs': len(self.pairs),
                'source_image_relative': pair['color_path'],
                'color_index': pair['color_index'], 'depth_index': pair.get('depth_index'),
                'color_sequence': pose['sequence'], 'color_timestamp_ticks': pair['color_timestamp'],
                'depth_timestamp_ticks': pair.get('depth_timestamp'),
                'pairing_delta_ms': number(pair.get('signed_clock_difference_ms')),
                'pose_people': pose.get('people'), 'markers_rgb_px': markers,
                'sampled_xyz': joints, 'v2': v2,
                'point_cloud_available': i in self.cloud_paths,
                'point_cloud_source': str(self.cloud_paths[i]) if i in self.cloud_paths else None,
                'provenance': {'source_image': str(self.image_paths[i]),
                               'input_sha256': self.input_sha256,
                               'v2_sha256': self.v2_hashes},
                'cautions': ['RGB keypoints are estimates', 'XYZ are samples of visible depth surfaces',
                             'A numeric 3D value does not establish anatomical joint-center visibility']}


    def cloud(self, i, max_preview=18000):
        """Return actual saved cloud only when the exact pair PLY exists."""
        if not 0 <= i < len(self.pairs):
            raise IndexError('Frame outside recording')
        path = self.cloud_paths.get(i)
        if path is None:
            return None
        from .geometry import read_ply
        result = read_ply(path, max_preview)
        result.update(source_file=str(path), sha256=sha256(path),
                      pair_index=i, source_type='preserved_pair_matched_ply')
        return result
