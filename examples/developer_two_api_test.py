#!/usr/bin/env python3
"""Independent developer-consumer test; uses only published Python APIs.

Examples:
  python developer_two_api_test.py --photo ~/Downloads/IMG_9083.jpg \
      --evidence ~/kinect_v2/results/biomechanics/knee_front_voice/3d --frame 258

No writes, no GPU, no camera, no server. Exit nonzero on failure.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda: f.read(1024*1024), b''):
            h.update(b)
    return h.hexdigest()


def check_report(report, roi, original_hash):
    assert report['source']['sha256'] == original_hash, 'Source hash mismatch'
    rgb = report['rgb']
    w, h = rgb['dimensions_wh']
    whole = rgb['whole_image']
    assert whole['pixels'] == w*h, 'Whole-image pixel count mismatch'
    assert sum(whole['luma_histogram_256']) == w*h, 'Histogram count mismatch'
    region = rgb['regions']['selected_area']
    assert region['xywh'] == list(roi), 'ROI coordinates mismatch'
    assert region['pixels'] == roi[2]*roi[3], 'ROI area mismatch'
    assert sum(region['luma_histogram_256']) == region['pixels'], 'ROI histogram mismatch'


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--photo', type=Path, required=True)
    p.add_argument('--evidence', type=Path, required=True,
                   help='Existing paired evidence directory (pairing_report.json etc.)')
    p.add_argument('--frame', type=int, default=0, help='Zero-based pair index')
    p.add_argument('--roi', default='10,20,30,40', help='x,y,w,h')
    a = p.parse_args()
    roi = tuple(int(v) for v in a.roi.split(','))
    if len(roi) != 4 or roi[2] <= 0 or roi[3] <= 0:
        p.error('ROI requires x,y,width,height with positive dimensions')
    from lightingtrace import examine_image
    from kinecttrace import examine_lighting
    from kinecttrace_examiner.evidence import Evidence

    photo_hash = digest(a.photo)
    report = examine_image(a.photo, regions={'selected_area': roi})
    check_report(report, roi, photo_hash)
    assert digest(a.photo) == photo_hash, 'Standalone source changed'
    print('STANDALONE_LIGHTINGTRACE_API=PASS', flush=True)
    print('PHOTO_MEAN_LUMA=', report['rgb']['whole_image']['luma_mean'], flush=True)

    # Read the exact pair only through the existing evidence reader.
    evidence = Evidence(a.evidence)
    if not 0 <= a.frame < len(evidence.pairs):
        p.error(f'Frame {a.frame} outside 0..{len(evidence.pairs)-1}')
    path = evidence.image_paths[a.frame]
    frame_hash = digest(path)
    # Use the same explicit ROI coordinates for both independent calls.
    result = examine_lighting(recording=a.evidence, frame=a.frame,
                              regions={'selected_area': roi})
    check_report(result, roi, frame_hash)
    assert Path(result['source']['path']).resolve() == path.resolve()
    assert result['kinecttrace']['pair_index'] == a.frame
    assert result['kinecttrace']['color_timestamp_ticks'] == evidence.pairs[a.frame]['color_timestamp']
    assert digest(path) == frame_hash, 'Kinect RGB source changed'
    print('INTEGRATED_KINECTTRACE_API=PASS', flush=True)
    print('KINECT_PAIR=', a.frame, 'KINECT_MEAN_LUMA=',
          result['rgb']['whole_image']['luma_mean'], flush=True)
    print('SOURCE_EVIDENCE_UNCHANGED=PASS', flush=True)
    print('TWO_API_DEVELOPER_GATE=PASS', flush=True)


if __name__ == '__main__':
    main()
