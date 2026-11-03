#!/usr/bin/env python3
"""Evidence-first analysis of preserved Kinect YOLO 2D joint-angle trajectories.

No frame interpolation, no inferred squat count, no anatomical accuracy claims.
"""
import argparse
import csv
import json
import math
from pathlib import Path

import numpy as np
from scipy.signal import find_peaks, peak_prominences

ANGLE_NAMES = ('left_knee', 'right_knee', 'left_hip', 'right_hip',
               'left_elbow', 'right_elbow', 'left_shoulder', 'right_shoulder')


def load_angles(path):
    with path.open(newline='') as f:
        records = list(csv.DictReader(f))
    if not records:
        raise ValueError('CSV contains no records')
    needed = {'frame', 'arrival_s', 'sequence'} | {x + '_deg' for x in ANGLE_NAMES}
    if not needed.issubset(records[0]):
        raise ValueError('Missing CSV columns: ' + ', '.join(sorted(needed - records[0].keys())))
    t = np.array([float(r['arrival_s']) for r in records], dtype=float)
    seq = np.array([int(r['sequence']) for r in records], dtype=np.int64)
    frame = np.array([int(r['frame']) for r in records], dtype=np.int64)
    values = {name: np.array([float(r[name+'_deg']) if r[name+'_deg'].strip() else np.nan
                             for r in records]) for name in ANGLE_NAMES}
    if not np.all(np.isfinite(t)) or np.any(np.diff(t) <= 0):
        raise ValueError('Arrival timestamps must be finite and strictly increasing')
    if np.any(np.diff(seq) <= 0) or np.any(np.diff(frame) <= 0):
        raise ValueError('Sequences and frame indices must be strictly increasing')
    for name, y in values.items():
        if np.any(np.isinf(y)) or np.any((y[np.isfinite(y)] < 0) | (y[np.isfinite(y)] > 180)):
            raise ValueError('Invalid angle values in ' + name)
    return t, seq, frame, values


def runs(valid):
    indices = np.flatnonzero(valid)
    if not len(indices):
        return []
    breaks = np.flatnonzero(np.diff(indices) != 1) + 1
    return [block for block in np.split(indices, breaks) if len(block)]


def analyze(t, seq, frame, angles, output, limit):
    output.mkdir(parents=True, exist_ok=True)
    contiguous = np.ones(len(t), dtype=bool)
    contiguous[1:] = np.diff(seq) == 1
    gap_indices = np.flatnonzero(~contiguous)
    gaps = [{'before_frame': int(frame[i-1]), 'after_frame': int(frame[i]),
             'before_time_s': float(t[i-1]), 'after_time_s': float(t[i]),
             'missing_sequence_positions': int(seq[i]-seq[i-1]-1),
             'arrival_gap_s': float(t[i]-t[i-1])}
            for i in gap_indices]
    # A time interval crossing a sequence gap is explicitly excluded from all derivatives.
    summary = {'source': 'preserved joint_angles_2d.csv', 'frames': len(t),
               'span_s': float(t[-1]-t[0]), 'missing_sequence_positions':
               int(sum(g['missing_sequence_positions'] for g in gaps)),
               'sequence_discontinuities': len(gaps),
               'method': 'raw 2D projected angles; no smoothing, interpolation, or inferred repetitions',
               'candidate_policy': 'all strict local minima within contiguous runs ranked by prominence; displayed top N per joint',
               'joints': {}, 'warnings': []}
    candidates = []
    abrupt = []
    plotdata = {}
    for name, y in angles.items():
        good = np.isfinite(y)
        # Separate every discontinuity: never draw a continuous line or find a peak across missing frames.
        valid_for_run = good.copy()
        # Runs must be split at boundaries even if both adjacent points are valid.
        sections = []
        for block in runs(good):
            boundaries = np.flatnonzero(np.diff(seq[block]) != 1) + 1
            sections.extend(np.split(block, boundaries))
        plot_y = y.copy()
        for idx in gap_indices:
            if idx < len(plot_y):
                plot_y[idx] = np.nan
        plotdata[name] = plot_y
        finite = y[good]
        derivatives = []
        for block in sections:
            if len(block) >= 2:
                dt = np.diff(t[block])
                diff = np.diff(y[block])
                rates = np.abs(diff/dt)
                for j, rate in enumerate(rates):
                    if np.isfinite(rate):
                        derivatives.append(float(rate))
                        abrupt.append({'joint': name, 'before_frame': int(frame[block[j]]),
                                       'after_frame': int(frame[block[j+1]]),
                                       'at_s': float(t[block[j+1]]),
                                       'angle_change_deg': float(diff[j]),
                                       'rate_deg_per_s': float(rate)})
            if len(block) < 3:
                continue
            local_min, _ = find_peaks(-y[block])
            if len(local_min) == 0:
                continue
            prominences = peak_prominences(-y[block], local_min)[0]
            for pos, prom in zip(local_min, prominences):
                i = int(block[pos])
                candidates.append({'joint': name, 'frame': int(frame[i]),
                                   'sequence': int(seq[i]), 'time_s': float(t[i]),
                                   'angle_deg': float(y[i]), 'prominence_deg': float(prom),
                                   'run_start_s': float(t[block[0]]),
                                   'run_end_s': float(t[block[-1]])})
        summary['joints'][name] = {
            'valid_frames': int(good.sum()),
            'range_deg': [float(np.min(finite)), float(np.max(finite))] if len(finite) else None,
            'median_deg': float(np.median(finite)) if len(finite) else None,
            'continuous_runs': len(sections),
            'maximum_observed_abs_rate_deg_per_s': max(derivatives, default=None),
        }
    candidates.sort(key=lambda d: (-d['prominence_deg'], d['time_s'], d['joint']))
    abrupt.sort(key=lambda d: (-d['rate_deg_per_s'], d['at_s']))
    with (output/'turning_points.csv').open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(candidates[0]) if candidates else
                                ['joint','frame','sequence','time_s','angle_deg','prominence_deg','run_start_s','run_end_s'])
        writer.writeheader(); writer.writerows(candidates)
    with (output/'fastest_angle_changes.csv').open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(abrupt[0]) if abrupt else
                                ['joint','before_frame','after_frame','at_s','angle_change_deg','rate_deg_per_s'])
        writer.writeheader(); writer.writerows(abrupt)
    (output/'sequence_gaps.json').write_text(json.dumps(gaps, indent=2)+'\n')
    bilateral = []
    for left, right in (('left_knee','right_knee'), ('left_hip','right_hip'),
                        ('left_elbow','right_elbow'), ('left_shoulder','right_shoulder')):
        mask = np.isfinite(angles[left]) & np.isfinite(angles[right])
        delta = angles[left][mask] - angles[right][mask]
        bilateral.append({'pair': left.replace('left_',''), 'paired_frames': int(mask.sum()),
                          'median_abs_difference_deg': float(np.median(np.abs(delta))) if len(delta) else None,
                          'p95_abs_difference_deg': float(np.percentile(np.abs(delta),95)) if len(delta) else None,
                          'pearson_r': float(np.corrcoef(angles[left][mask], angles[right][mask])[0,1])
                          if len(delta)>2 and np.std(angles[left][mask])>0 and np.std(angles[right][mask])>0 else None})
    summary['bilateral_descriptive'] = bilateral
    summary['turning_points_total'] = len(candidates)
    summary['fastest_changes_displayed'] = abrupt[:limit]
    summary['top_knee_minima_by_prominence'] = [c for c in candidates if c['joint'].endswith('knee')][:limit]
    summary['warnings'].extend(['Extrema are exploratory; no validated squat count or form judgment.',
                                'Large angular rates may represent image projection, occlusion, or estimator errors.',
                                'No segment crosses a missing sequence position.'])
    (output/'trajectory_report.json').write_text(json.dumps(summary,indent=2)+'\n')
    # Plot optional but required for visual inspection; saved rather than interactive.
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    for family in ('knee','hip','elbow','shoulder'):
        fig, ax = plt.subplots(figsize=(13,4.4))
        for side in ('left','right'):
            key=f'{side}_{family}'
            # Per-run plotting so no line bridges missing observations.
            for block in runs(np.isfinite(angles[key])):
                for section in np.split(block, np.flatnonzero(np.diff(seq[block]) != 1)+1):
                    ax.plot(t[section], angles[key][section], linewidth=1.1,
                            label=side if not any(line.get_label()==side for line in ax.lines) else '_nolegend_')
        for idx in gap_indices:
            ax.axvspan(t[idx-1],t[idx],alpha=.04)
        ax.set(title=f'Kinect V1 {family} angle — 2D projection (sequence gaps shaded)',
               xlabel='Host arrival offset (s)', ylabel='Projected angle (degrees)',ylim=(0,180))
        ax.legend(); ax.grid(alpha=.2)
        fig.tight_layout(); fig.savefig(output/f'{family}_trajectory.png',dpi=140)
        plt.close(fig)
    print('=== KINECT V1 TRAJECTORY EXAMINATION ===')
    print('Frames:',len(t),'Sequence gaps:',len(gaps),'Missing positions:',summary['missing_sequence_positions'])
    print('Top exploratory knee minima (not counted repetitions):')
    for c in summary['top_knee_minima_by_prominence'][:8]:
        print(f"  {c['joint']:<11} t={c['time_s']:6.2f}s angle={c['angle_deg']:6.1f}deg prominence={c['prominence_deg']:6.1f}deg")
    print('Bilateral comparisons:')
    for x in bilateral:
        print(f"  {x['pair']:<10} paired={x['paired_frames']} median_abs_delta={x['median_abs_difference_deg']:.1f}deg")
    print('Report:', output/'trajectory_report.json')
    print('Plots:', output/'{knee,hip,elbow,shoulder}_trajectory.png')
    print('=== COMPLETE ===')


def self_test():
    t = np.arange(7,dtype=float)
    seq = np.array([1,2,3,5,6,7,8])
    y = np.array([170,100,170,170,90,170,170], dtype=float)
    assert sum(max(0,int(d)-1) for d in np.diff(seq)) == 1
    assert len(np.flatnonzero(np.diff(seq)!=1)) == 1
    # First 3-frame segment has one minimum; gap must not allow cross-gap extrema.
    runs_ = [np.array([0,1,2]), np.array([3,4,5,6])]
    assert sum(len(find_peaks(-y[r])[0]) for r in runs_) == 2
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)/'test.csv'
        with path.open('w',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=['frame','arrival_s','sequence']+[x+'_deg' for x in ANGLE_NAMES]);writer.writeheader()
            for i in range(len(t)):
                row={'frame':i,'arrival_s':t[i],'sequence':seq[i]}
                row.update({x+'_deg':y[i] for x in ANGLE_NAMES});writer.writerow(row)
        loaded=load_angles(path)
        assert len(loaded[0])==7
        analyze(*loaded,Path(tmp)/'out',5)
        result=json.loads((Path(tmp)/'out'/'trajectory_report.json').read_text())
        assert result['missing_sequence_positions']==1
        assert result['sequence_discontinuities']==1
    print('SELF-TEST: PASS')


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--input',type=Path,default=Path.home()/'kinect_v2/results/biomechanics/v1_human_motion/joint_angles_2d.csv')
    ap.add_argument('--output',type=Path,default=Path.home()/'kinect_v2/results/biomechanics/v1_human_motion/trajectory')
    ap.add_argument('--show-top',type=int,default=12)
    ap.add_argument('--self-test',action='store_true')
    args=ap.parse_args()
    if args.self_test:
        self_test()
    else:
        if args.show_top<=0: ap.error('--show-top must be positive')
        analyze(*load_angles(args.input),args.output,args.show_top)
