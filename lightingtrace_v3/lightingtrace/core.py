"""Dataset-neutral, read-only measurements and explicitly attributed diagnostics.

This module does not control the Kinect or infer physical illuminance (lux).
RGB sample cadence is not assumed to be a native camera frame rate.
"""
from __future__ import annotations
from collections import defaultdict
from pathlib import Path
import hashlib
import json
import math
import statistics
from typing import Any

LUMA = (0.299, 0.587, 0.114)   # RGB channel order
ALIASES = {'left_cheek': 'cheek_left', 'right_cheek': 'cheek_right'}
SEVERITY = {'INFO': 0, 'OK': 0, 'WARN': 1, 'BAD': 2}


def _number(x):
    return isinstance(x, (float, int)) and not isinstance(x, bool) and math.isfinite(x)


def _rgb(x):
    return (isinstance(x, (tuple, list)) and len(x) == 3 and all(_number(v) for v in x))


def _luma(rgb):
    return float(sum(float(a)*b for a, b in zip(rgb, LUMA)))


def _median(xs):
    return float(statistics.median(xs)) if xs else None


def _digest(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for part in iter(lambda: f.read(1024*1024), b''):
            h.update(part)
    return h.hexdigest()


def _normalized_region(name):
    return ALIASES.get(name, name)


def _record_from_rgb(rgb):
    return {'rgb_mean': [float(v) for v in rgb], 'luma': _luma(rgb)}


def analyze_log(path: str | Path) -> dict[str, Any]:
    """Measure actual V7 nested ROI logs and older flat RGB monitor logs.

    Strictly observation-only. Missing fields stay missing; no synthetic data.
    """
    path = Path(path)
    series = defaultdict(list)
    rgb_series = defaultdict(list)
    times = []
    sequences = []
    metadata = defaultdict(list)
    skipped = 0
    roi_events = 0
    with path.open(encoding='utf-8') as f:
        for line in f:
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except (ValueError, TypeError):
                skipped += 1
                continue
            if not isinstance(event, dict) or event.get('event') != 'roi_sample':
                continue
            roi_events += 1
            t = event.get('monotonic_s')
            if _number(t):
                times.append(float(t))
            seq = event.get('color_seq')
            if isinstance(seq, int) and not isinstance(seq, bool):
                sequences.append(seq)
            for key in ('exposure', 'gain', 'gamma'):
                value = event.get(key)
                if _number(value):
                    metadata[key].append(float(value))
            # V7: roi_sample.regions.forehead.rgb_mean => RGB, and cheek_left/right.
            regs = event.get('regions')
            if isinstance(regs, dict):
                for name, rec in regs.items():
                    if not isinstance(rec, dict):
                        continue
                    name = _normalized_region(name)
                    rgb = rec.get('rgb_mean')
                    if _rgb(rgb):
                        series[name].append(_luma(rgb))
                        rgb_series[name].append([float(v) for v in rgb])
            # Legacy flat monitor fields, only if nested record did not provide that region.
            for key, rgb in event.items():
                if key.endswith('_rgb') and _rgb(rgb):
                    name = _normalized_region(key[:-4])
                    if not isinstance(regs, dict) or name not in {_normalized_region(k) for k in regs}:
                        series[name].append(_luma(rgb))
                        rgb_series[name].append([float(v) for v in rgb])
    # Only adjacent consecutive, increasing timestamps contribute to sampling cadence.
    intervals = [b-a for a,b in zip(times,times[1:]) if b > a]
    cadence = 1 / statistics.median(intervals) if intervals else None
    gap_count = sum(b > a+1 for a,b in zip(sequences,sequences[1:])) if len(sequences) > 1 else None
    summarized = {}
    for name, values in sorted(series.items()):
        rgbs = rgb_series[name]
        summarized[name] = {
            'samples': len(values),
            'luma_median': _median(values),
            'luma_min': min(values), 'luma_max': max(values),
            'luma_std_raw': statistics.pstdev(values) if len(values)>1 else 0.0,
            'rgb_median': [_median([rgb[i] for rgb in rgbs]) for i in range(3)],
            'luma_series': values,
        }
    balance = None
    l = summarized.get('cheek_left')
    r = summarized.get('cheek_right')
    if l and r and r['luma_median'] > 0:
        balance = l['luma_median'] / r['luma_median']
    return {
        'source': {'path': str(path), 'sha256': _digest(path), 'type': 'rgb_roi_jsonl'},
        'roi_events': roi_events, 'invalid_json_lines': skipped,
        'roi_sample_rate_hz': cadence,
        'sample_rate_basis': 'median positive consecutive roi_sample monotonic_s intervals; NOT independent native frame rate',
        'color_sequence_gaps_observed': gap_count,
        'regions': summarized, 'cheek_balance': balance,
        'camera_frame_metadata': {k: {'samples': len(v), 'median': _median(v)} for k,v in metadata.items()},
        'limitations': [
            'ROI means cannot reveal spatial histograms, clipped pixel counts or whole-room illumination.',
            'Camera exposure/gain/gamma missing unless supplied by acquisition; no assumptions about auto mode.',
            'Mean pixel values are not calibrated illuminance in lux.',
        ],
    }


def analyze_frame(path: str | Path, rois: dict[str, tuple[int,int,int,int]] | None = None) -> dict[str, Any]:
    """Read an image, measure full-image histogram and optional examiner ROIs.

    Pixel histograms use the 8-bit JPEG/PNG representation, not raw camera irradiance.
    """
    import cv2
    import numpy as np
    path = Path(path)
    img = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f'Image not readable: {path}')
    h,w = img.shape[:2]
    def measure(patch):
        rgb = patch[:,:,::-1].astype(np.float64)
        y = np.rint(rgb[:,:,0]*LUMA[0] + rgb[:,:,1]*LUMA[1] + rgb[:,:,2]*LUMA[2]).clip(0,255).astype(np.uint8)
        hist = np.bincount(y.ravel(), minlength=256).tolist()
        return {
            'pixels': int(y.size),
            'rgb_mean': [float(v) for v in rgb.mean(axis=(0,1))],
            'luma_mean': float(y.mean()),
            'luma_median': float(np.median(y)),
            'luma_histogram_256': hist,
            'luma_zero_count': int(hist[0]),
            'luma_255_count': int(hist[255]),
            'any_channel_zero_pixels': int(np.any(patch==0,axis=2).sum()),
            'any_channel_255_pixels': int(np.any(patch==255,axis=2).sum()),
        }
    whole = measure(img)
    regions = {}
    for name, xywh in (rois or {}).items():
        if len(xywh)!=4 or any(not isinstance(v,int) for v in xywh):
            raise ValueError('ROI must be x,y,w,h integer tuple')
        x,y,rw,rh = xywh
        if rw <= 0 or rh <= 0:
            raise ValueError(f'ROI width and height must be positive: {name}')
        x0,y0,x1,y1 = max(0,x),max(0,y),min(w,x+rw),min(h,y+rh)
        if x1<=x0 or y1<=y0:
            raise ValueError(f'ROI outside image: {name}')
        regions[_normalized_region(name)] = {'xywh': [x0,y0,x1-x0,y1-y0], **measure(img[y0:y1,x0:x1])}
    return {
        'source': {'path': str(path), 'sha256': _digest(path), 'type': 'rgb_image'},
        'dimensions_wh': [w,h], 'whole_image': whole, 'regions': regions,
        'limitations': ['Pixel distributions are post-camera-processing image intensities, not lux.',
                        'Full-image histogram includes background; interpret using the original image and selected regions.'],
    }


def compare_to_baseline(measurements: dict[str, Any], baseline: dict[str, Any] | None = None) -> dict[str,Any]:
    """Apply the other prototype's baseline rules with evidence-aware attribution.

    22.5 is a documented 15/30 mode midpoint heuristic, not an ambient-light threshold.
    Existing baseline luma ranges are used as supplied, never recalibrated or modified.
    """
    baseline = baseline or {}
    rules = []
    def add(rule, level, message, observed=None, reference=None):
        rules.append({'rule': rule, 'level': level, 'message': message, 'observed': observed, 'reference': reference})
    if measurements.get('source', {}).get('type') == 'rgb_roi_jsonl':
        if measurements['roi_events'] == 0:
            add('R0 no_data', 'BAD', 'No roi_sample events; brightness cannot be assessed.')
        hz = measurements.get('roi_sample_rate_hz')
        if hz is not None:
            add('R1 low_rgb_sample_rate', 'WARN' if hz < 22.5 else 'OK',
                f'Observed ROI sample rate {hz:.2f} Hz; low-rate signature ' + ('detected' if hz<22.5 else 'not detected'), hz, 22.5)
        regs = measurements.get('regions', {})
        luma_key = 'luma_median'
    else:
        regs = measurements.get('regions', {})
        luma_key = 'luma_mean'
        for name, r in {'whole_image': measurements['whole_image'], **regs}.items():
            for code,field,explanation in [('R2 highlight_clipping', 'any_channel_255_pixels', 'channel-255 pixels'),
                                          ('R3 shadow_clipping', 'any_channel_zero_pixels', 'channel-0 pixels')]:
                count = r[field]
                add(code, 'WARN' if count else 'OK', f'{name}: {count} {explanation}', count, 0)
    if measurements.get('source', {}).get('type') == 'rgb_image':
        whole = measurements['whole_image']
        add('R5 whole_frame_luma', 'INFO', f'Whole RGB image mean luma {whole["luma_mean"]:.2f}; no scene-independent expected brightness',whole['luma_mean'])
    for name, reg in regs.items():
        ref = baseline.get('luma', {}).get(name)
        value = reg[luma_key]
        if isinstance(ref,list) and len(ref)==2 and all(_number(v) for v in ref):
            lo,hi = ref
            add('R5 brightness', 'OK' if lo<=value<=hi else 'WARN',
                f'{name}: luma {value:.2f}, baseline {lo:.2f}–{hi:.2f}', value, ref)
        else:
            add('R5 brightness', 'INFO', f'{name}: luma {value:.2f}; no matching baseline',value)
    bal = measurements.get('cheek_balance')
    if bal is None and 'cheek_left' in regs and 'cheek_right' in regs:
        rv = regs['cheek_right'][luma_key]
        if rv > 0:
            bal = regs['cheek_left'][luma_key] / rv
    if bal is not None:
        ref = baseline.get('cheek_balance')
        if isinstance(ref,list) and len(ref)==2 and all(_number(v) for v in ref):
            add('R4 cheek_balance', 'OK' if ref[0]<=bal<=ref[1] else 'WARN',
                f'left/right {bal:.3f}, baseline {ref[0]:.3f}–{ref[1]:.3f}', bal, ref)
        else:
            add('R4 cheek_balance', 'INFO', f'left/right {bal:.3f}; no baseline', bal)
    if measurements.get('source', {}).get('type') == 'rgb_roi_jsonl':
        for name, reg in regs.items():
            add('R6 temporal_variability', 'INFO',
                f'{name}: raw luma standard deviation {reg["luma_std_raw"]:.3f}; ' +
                'legacy baseline smoothing/definition not verified for like-for-like comparison',
                reg['luma_std_raw'])
    outcome = max((r['level'] for r in rules), key=lambda s: SEVERITY[s], default='INFO')
    if not any(r['level'] in ('OK', 'WARN','BAD') for r in rules):
        outcome = 'INFO'
    return {'verdict': outcome, 'rules': rules,
            'meaning': 'Assessment of available evidence and selected baseline rules, not measured room lux.',
            'baseline_used': bool(baseline)}


def render_report(measurements: dict[str,Any], evaluation: dict[str,Any]) -> str:
    lines = ['KINECTTRACE / LIGHTINGTRACE — READ-ONLY EVIDENCE',
             f'Source: {measurements["source"]["path"]}',
             f'SHA-256: {measurements["source"]["sha256"]}',
             f'ASSESSMENT: {evaluation["verdict"]}', '']
    if measurements['source']['type'] == 'rgb_roi_jsonl':
        lines.append(f'ROI events: {measurements["roi_events"]}')
        rate = measurements.get('roi_sample_rate_hz')
        lines.append('ROI sample cadence: ' + (f'{rate:.2f} Hz' if rate is not None else 'unavailable'))
        lines.append('Caution: ROI sample cadence is not independently verified native RGB FPS.')
        for name,r in measurements['regions'].items():
            lines.append(f'  {name}: luma={r["luma_median"]:.2f} RGB={r["rgb_median"]} samples={r["samples"]}')
    else:
        lines.append(f'Image dimensions: {measurements["dimensions_wh"]}')
        whole = measurements['whole_image']
        lines.append('Whole-image luma mean: %.2f' % whole['luma_mean'])
        lines.append('Whole-image luma median: %.2f' % whole['luma_median'])
        lines.append(f'Whole-image channel clipping: zero={whole["any_channel_zero_pixels"]} max255={whole["any_channel_255_pixels"]} pixels')
        for name, reg in measurements['regions'].items():
            lines.append(f'  ROI {name} xywh={reg["xywh"]} pixels={reg["pixels"]} mean_luma={reg["luma_mean"]:.2f}')
    lines.append('\nRULE FINDINGS')
    for rule in evaluation['rules']:
        lines.append(f'  [{rule["level"]:4}] {rule["rule"]}: {rule["message"]}')
    lines.append('\nLIMITATIONS')
    for note in measurements['limitations']:
        lines.append('  - '+note)
    return '\n'.join(lines)+'\n'
