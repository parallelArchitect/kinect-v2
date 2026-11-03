#!/usr/bin/env python3
"""Evidence-only Kinect V1 pose/depth pairing and provenance examiner.

Stage 1 is intentionally NOT a raw-depth decoder or a 3-D reconstruction.
It produces deterministic frame pairs for native libfreenect2 replay/registration.
"""
import argparse
import hashlib
import json
from bisect import bisect_left
from collections import Counter
from pathlib import Path

TICK_MODULUS = 1 << 32
TICK_SECONDS = 0.000125  # libfreenect2 documented Kinect v2 clock


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def load_jsonl(path):
    with open(path, encoding='utf-8') as f:
        for line_no, line in enumerate(f, 1):
            if line.strip():
                try:
                    yield json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(f'{path}:{line_no}: {exc}') from exc


def delta_ticks(a, b):
    """Signed shortest difference of two uint32 clock readings (valid < half-wrap)."""
    return ((int(a) - int(b) + (1 << 31)) % TICK_MODULUS) - (1 << 31)


def match_by_device_clock(color, depth, max_delta_ticks):
    """Globally sorted nearest-neighbor candidates; one-to-one greedy time pairing.

    No interpolation, and no reuse of depth packets. Exact matching cannot
    be established without synchronized exposure or additional provenance.
    """
    proposed = []
    for ci, c in enumerate(color):
        for di, d in enumerate(depth):
            dt = delta_ticks(c['device_timestamp'], d['device_timestamp'])
            if abs(dt) <= max_delta_ticks:
                proposed.append((abs(dt), ci, di, dt))
    proposed.sort(key=lambda v: (v[0], color[v[1]]['index'], depth[v[2]]['index']))
    used_color, used_depth, pairs = set(), set(), []
    for _, ci, di, dt in proposed:
        if ci not in used_color and di not in used_depth:
            used_color.add(ci)
            used_depth.add(di)
            pairs.append((ci, di, dt))
    pairs.sort(key=lambda v: color[v[0]]['index'])
    return pairs


def safe_rel(root, value):
    p = Path(value)
    if not p.parts or p.is_absolute() or any(x in ('..', '.') for x in p.parts):
        raise ValueError(f'Unsafe or empty relative path: {value!r}')
    full = root / p
    if not full.is_file() or full.is_symlink():
        raise ValueError(f'Payload missing or symlink: {value}')
    if not full.resolve().is_relative_to(root.resolve()):
        raise ValueError(f'Payload escapes recording: {value}')
    return full


def inspect(root, pose_path, output, max_delta_ms, validate_sizes):
    if not (root / 'recording.complete').is_file():
        raise ValueError('Recording not complete: refuse salvage in this tool')
    manifest_path = root / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    if manifest.get('clocks', {}).get('device') != 'kinect-v2-0.125ms-wrap32':
        raise ValueError('Unexpected Kinect device clock semantics')
    entries = list(load_jsonl(root / 'frames.ndjson'))
    if not entries:
        raise ValueError('Empty journal')
    for i, e in enumerate(entries):
        if e['index'] != i:
            raise ValueError(f'Noncontiguous journal global index at entry {i}')
        p = safe_rel(root, e['path'])
        if validate_sizes and p.stat().st_size != int(e['byte_count']):
            raise ValueError(f'Payload size mismatch: {e["path"]}')
    color = [x for x in entries if x['stream'] == 'color']
    depth = [x for x in entries if x['stream'] == 'depth']
    pose = json.loads(pose_path.read_text())
    predictions = pose.get('detections')
    if not isinstance(predictions, list) or len(predictions) != len(color):
        raise ValueError('Pose detections count does not match RGB frame count')
    indexed_pose = {int(p['index']): p for p in predictions}
    if len(indexed_pose) != len(color):
        raise ValueError('Repeated index in pose predictions')
    for c in color:
        pred = indexed_pose.get(c['index'])
        if pred is None or pred.get('device_timestamp') != c['device_timestamp']:
            raise ValueError(f'Pose provenance mismatch at RGB index {c["index"]}')
    ticks = int(max_delta_ms / (TICK_SECONDS * 1000))
    if ticks < 0:
        raise ValueError('Pairing tolerance must be non-negative')
    pairs = match_by_device_clock(color, depth, ticks)
    paired_color = {ci for ci, _, _ in pairs}
    pairing = []
    for ci, di, dt in pairs:
        c, d = color[ci], depth[di]
        pairing.append({
            'color_index': c['index'], 'color_path': c['path'],
            'color_timestamp': c['device_timestamp'],
            'depth_index': d['index'], 'depth_path': d['path'],
            'depth_timestamp': d['device_timestamp'],
            'signed_clock_difference_ticks': dt,
            'signed_clock_difference_ms': round(dt * TICK_SECONDS * 1000, 6),
            'color_arrival_offset_us': c['arrival_offset_us'],
            'depth_arrival_offset_us': d['arrival_offset_us'],
            'pose_person_count': indexed_pose[c['index']]['people'],
        })
    report = {
        'stage': 'CLOCK_PAIRING_ONLY_NO_3D',
        'source_recording': str(root), 'source_pose_report': str(pose_path),
        'journal_sha256': sha256(root / 'frames.ndjson'),
        'manifest_sha256': sha256(manifest_path),
        'pose_report_sha256': sha256(pose_path),
        'clock': manifest['clocks']['device'],
        'pairing_method': 'one-to-one greedily minimum absolute wrapped device clock delta',
        'max_delta_ms_configured': max_delta_ms,
        'color_frame_count': len(color), 'depth_frame_count': len(depth),
        'paired_frames': len(pairs),
        'unpaired_color_frames': len(color) - len(pairs),
        'unpaired_depth_frames': len(depth) - len(pairs),
        'quality_limitations': [
            'Frame pairs are software candidates, not hardware-synchronized exposures.',
            'Native raw depth packets have NOT been decoded.',
            'No registered depth, metric XYZ joints or 3D joint angles have been produced.',
            'Recording gaps must not be filled by interpolated observations.',
        ],
        'pairs': pairing,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + '\n')
    print('=== KINECT V1 OFFLINE 3D PIPELINE — STAGE 1 ===')
    print('RGB:', len(color), 'DEPTH:', len(depth))
    print('PAIRED:', len(pairs), 'RGB UNPAIRED:', len(color)-len(pairs), 'DEPTH UNPAIRED:', len(depth)-len(pairs))
    print('REPORT:', output)
    print('3D RECONSTRUCTION: NOT EXECUTED (requires native replay + registration)')


def self_test():
    assert delta_ticks(0, (1 << 32)-1) == 1
    assert delta_ticks((1 << 32)-1, 0) == -1
    c = [{'index': 0, 'device_timestamp': 0}, {'index': 2, 'device_timestamp': 100}]
    d = [{'index': 1, 'device_timestamp': (1 << 32)-1}, {'index': 3, 'device_timestamp': 101}]
    assert match_by_device_clock(c, d, 1) == [(0, 0, 1), (1, 1, -1)]
    assert match_by_device_clock(c, d, 0) == []
    print('SELF-TEST PASS: clock wrap, one-to-one matching, tolerance')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--self-test', action='store_true')
    ap.add_argument('--recording', type=Path, default=Path.home()/'kinect_v2/evidence/human_motion_20261102T020553Z')
    ap.add_argument('--pose', type=Path, default=Path.home()/'kinect_v2/results/pose/v1_human_motion/pose_report.json')
    ap.add_argument('--output', type=Path, default=Path.home()/'kinect_v2/results/biomechanics/v1_human_motion/3d/pairing_report.json')
    ap.add_argument('--max-delta-ms', type=float, required=False, help='Explicit software pairing tolerance in milliseconds; mandatory in actual runs')
    ap.add_argument('--skip-payload-sizes', action='store_true', help='Skip byte-count checks to reduce metadata I/O')
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return
    if args.max_delta_ms is None or not (0 <= args.max_delta_ms < 1000):
        ap.error('--max-delta-ms must be explicitly set from 0 to <1000 ms')
    inspect(args.recording, args.pose, args.output, args.max_delta_ms, not args.skip_payload_sizes)


if __name__ == '__main__':
    main()
