# KINECTTRACE_LIFECYCLE_SAFE_SUPERVISOR_V3
#!/usr/bin/env python3
"""Kinect v2 + Vibeat S5W simultaneous research evidence recorder.

Uses the preserved frozen Kinect RGB bridge with an isolated depth-aware research monitor, and reads ESP32
S5W serial GATT output. Both observations get host CLOCK_MONOTONIC timestamps.
No flashing, camera edits, thresholds fitted to a reference, or medical claims.
"""
import argparse
from collections import Counter, defaultdict
import statistics
import math
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import subprocess
import sys
import termios
import threading
import time

NAME = 'kinect_vibeat_depth_sync_research_v1'
DEPTH_MONITOR = Path(__file__).with_name('monitor.py')
DATA = re.compile(rb'^DATA\s+ms=(\d+)\s+uuid=([^ ]+)\s+kind=([^ ]+)\s+raw=([0-9a-fA-F]+)\s*$')
UUID = b'6e400003-b5a3-f393-e0a9-e50e24dcca9e'
DEFAULT_BASELINE = None
DEFAULT_DIR = Path.home() / 'kinecttrace_recordings'
S5W_ADDRESS = 'c0:00:00:00:01:57'


def crc8_maxim(buf):
    crc = 0
    for b in buf:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ (0x8c if crc & 1 else 0)
    return crc


def decode_line(raw):
    match = DATA.fullmatch(raw.strip())
    if not match:
        return None
    ms, uuid, kind, hexdata = match.groups()
    item = {'esp32_ms': int(ms), 'characteristic_uuid': uuid.decode('ascii'),
            'kind': kind.decode('ascii'), 'raw_hex': hexdata.decode('ascii').lower(),
            'decoded': []}
    if uuid.lower() != UUID:
        item['parse_status'] = 'other_characteristic'
        return item
    try:
        blob = bytes.fromhex(hexdata.decode('ascii'))
    except ValueError:
        item['parse_status'] = 'malformed_hex'
        return item
    i = 0
    while i < len(blob):
        if i + 4 > len(blob) or blob[i:i+2] != b'\xaa\x55':
            item['parse_status'] = 'incomplete_or_unframed'
            return item
        end = i + 4 + blob[i + 3]
        if end > len(blob):
            item['parse_status'] = 'truncated'
            return item
        frame = blob[i:end]
        valid = (crc8_maxim(frame) == 0)
        record = {'type': frame[2:5].hex(), 'crc_valid': valid,
                  'frame_hex': frame.hex()}
        if valid and frame[2:5] == b'\x0f\x08\x01' and len(frame) == 12:
            spo2, bpm, pi = frame[5], frame[6], frame[8] / 10.0
            record.update({'spo2_pct_candidate': spo2, 'bpm_candidate': bpm,
                           'pi_pct_candidate': pi,
                           'nonzero': bool(1 <= spo2 <= 100 and 1 <= bpm <= 255)})
        item['decoded'].append(record)
        i = end
    item['parse_status'] = 'complete'
    return item


def open_serial(device):
    fd = os.open(device, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        attr = termios.tcgetattr(fd)
        attr[0] = 0
        attr[1] = 0
        attr[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        attr[3] = 0
        attr[4] = termios.B115200
        attr[5] = termios.B115200
        attr[6][termios.VMIN] = 0
        attr[6][termios.VTIME] = 0
        termios.tcsetattr(fd, termios.TCSANOW, attr)
        return fd
    except Exception:
        os.close(fd)
        raise


def serial_worker(fd, stop, raw_path, events_path, errors, pulse_ready, pulse_counts):
    pending = bytearray()
    try:
        with raw_path.open('wb', buffering=0) as raw_out, events_path.open('w', buffering=1) as ev_out:
            while not stop.is_set():
                ready, _, _ = select.select([fd], [], [], .15)
                if not ready:
                    continue
                try:
                    data = os.read(fd, 16384)
                except BlockingIOError:
                    continue
                if not data:
                    errors.append('USB serial EOF / disconnected')
                    return
                # Preserve received bytes, including incomplete lines and boot messages.
                raw_out.write(data)
                receive_ns = time.monotonic_ns()
                pending.extend(data)
                while b'\n' in pending:
                    line, _, remaining = pending.partition(b'\n')
                    pending = bytearray(remaining)
                    event = {'event': 'serial_line', 'host_monotonic_ns': receive_ns,
                             'line_hex': line.hex(), 'line_text': line.decode('utf-8', 'replace').strip()}
                    parsed = decode_line(line)
                    if parsed is not None:
                        event.update({'event': 's5w_indication', **parsed})
                        for pkt in parsed.get('decoded', []):
                            if pkt.get('crc_valid') and pkt.get('nonzero') and 'bpm_candidate' in pkt:
                                pulse_counts['crc_valid_nonzero'] += 1
                                pulse_ready.set()
                    ev_out.write(json.dumps(event, separators=(',', ':')) + '\n')
                if len(pending) > 65536:
                    errors.append('Oversized non-newline serial input')
                    ev_out.write(json.dumps({'event': 'serial_unframed_overflow',
                                             'host_monotonic_ns': receive_ns, 'bytes': len(pending)})+'\n')
                    pending.clear()
            if pending:
                ev_out.write(json.dumps({'event': 'serial_unterminated_line',
                                         'host_monotonic_ns': time.monotonic_ns(),
                                         'line_hex': pending.hex()})+'\n')
    except Exception as exc:
        errors.append(repr(exc))


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def read_jsonl(path):
    with path.open() as f:
        for line in f:
            if line.strip():
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    yield {'event': 'invalid_jsonl'}


def make_pairs(kinect_log, ble_log, destination):
    """Pair each Kinect candidate with closest S5W host reception; annotate timing, never imply latency removed."""
    candidates = []
    times = []
    for event in read_jsonl(ble_log):
        if event.get('event') != 's5w_indication':
            continue
        for packet in event.get('decoded', []):
            if packet.get('crc_valid') and packet.get('nonzero') and 'bpm_candidate' in packet:
                times.append((int(event['host_monotonic_ns']), packet, event['esp32_ms']))
    times.sort(key=lambda x: x[0])
    count = Counter()
    import bisect
    tick = [x[0] for x in times]
    with destination.open('w') as out:
        for row in read_jsonl(kinect_log):
            count[row.get('event', 'missing')] += 1
            if row.get('event') not in ('baseline_candidate', 'rgb_candidate'):
                continue
            result = row.get('result') or {}
            bpm = result.get('bpm_candidate', result.get('bpm'))
            if bpm is None:
                continue
            # The optical estimator uses a trailing rolling window; center is a proxy,
            # not an empirically measured phase delay.
            window = float(result.get('window_s', 0.0))
            estimate_end_ns = int(round(float(row['monotonic_s']) * 1e9))
            center_ns = estimate_end_ns - int(window * .5 * 1e9)
            obj = {'event': 'comparison_candidate', 'kinect_event': row['event'],
                   'kinect_region': row.get('region', 'forehead'),
                   'method': result.get('method', 'baseline_green'),
                   'kinect_bpm_candidate': bpm,
                   'kinect_window_end_monotonic_ns': estimate_end_ns,
                   'kinect_window_center_proxy_ns': center_ns,
                   'kinect_window_s': window,
                   'kinect_snr_db': result.get('snr_db'),
                   'kinect_peak_fraction': result.get('peak_fraction'),
                   'paired': False}
            # Window-averaged Vibeat reference is computed only from samples
            # RECEIVED within the Kinect trailing window. No interpolation or
            # assertion of corrected physiological sensor latency.
            start_ns=estimate_end_ns-int(window*1e9)
            lo_idx=bisect.bisect_left(tick,start_ns)
            hi_idx=bisect.bisect_right(tick,estimate_end_ns)
            window_values=[times[k][1]['bpm_candidate'] for k in range(lo_idx,hi_idx)]
            obj.update({'vibeat_window_samples':len(window_values),
                        'vibeat_window_mean_bpm':(round(sum(window_values)/len(window_values),3)
                          if window_values else None),
                        'window_reference_status':('HOST_RECEPTION_WINDOW_NOT_LATENCY_CORRECTED'
                          if window_values else 'NO_REFERENCE_IN_WINDOW')})
            if window_values:
                obj['bpm_difference_vs_window_mean']=round(bpm-obj['vibeat_window_mean_bpm'],3)
            if tick:
                j = bisect.bisect_left(tick, center_ns)
                near = min((k for k in (j-1,j) if 0 <= k < len(tick)),
                           key=lambda k: abs(tick[k]-center_ns))
                point, packet, device_ms = times[near]
                obj.update({'paired': True, 'vibeat_bpm_candidate': packet['bpm_candidate'],
                            'vibeat_spo2_candidate': packet['spo2_pct_candidate'],
                            'vibeat_esp32_ms': device_ms,
                            'vibeat_host_receive_monotonic_ns': point,
                            'host_time_offset_from_window_center_s': round((point-center_ns)/1e9, 4),
                            'bpm_difference_kinect_minus_vibeat': round(bpm-packet['bpm_candidate'], 2),
                            'timing_status': 'NEAREST_RECEPTION_NOT_LATENCY_CORRECTED'})
            out.write(json.dumps(obj, separators=(',', ':'))+'\n')
            candidates.append(obj)
    return {'kinect_event_counts': dict(count),
            'vibeat_numeric_crc_valid_nonzero': len(times),
            'kinect_candidates': len(candidates),
            'paired_nearest': sum(c['paired'] for c in candidates),
            'unpaired': sum(not c['paired'] for c in candidates),
            'warning': 'Reference comparisons use uncorrected host-reception times; neither nearest sample nor window average establishes true physiological synchronization.'}


def _finite_positive(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0


def position_pulse_analysis(kinect_log, paired_log):
    """Read-only association by host monotonic time; never spatially register RGB to depth."""
    from bisect import bisect_right
    locations = []
    depths = []
    for row in read_jsonl(kinect_log):
        kind = row.get('event')
        t = row.get('monotonic_s')
        if not isinstance(t, (int, float)) or not math.isfinite(t):
            continue
        if kind == 'roi_sample':
            roi = (row.get('regions') or {}).get('forehead') or {}
            box = roi.get('roi_xywh')
            if isinstance(box, (list, tuple)) and len(box) == 4 and all(isinstance(v, (int, float)) and math.isfinite(v) for v in box):
                x, y, w, h = box
                if w > 0 and h > 0:
                    locations.append((float(t), float(x+w/2), float(y+h/2), float(w), float(h)))
        elif kind == 'depth_observation' and _finite_positive(row.get('center_depth_m')):
            depths.append((float(t), float(row['center_depth_m'])))
    locations.sort()
    depths.sort()
    loc_times = [x[0] for x in locations]
    depth_times = [x[0] for x in depths]

    lines = ['POSITION / PULSE DIFFERENCE  |  FOREHEAD GREEN', '─'*68]
    if locations:
        first, last = locations[0], locations[-1]
        dx, dy = last[1]-first[1], last[2]-first[2]
        lines += [f'  Face center (first → last)  ({first[1]:.1f}, {first[2]:.1f}) → ({last[1]:.1f}, {last[2]:.1f}) px',
                  f'  Face displacement          ΔX={dx:+.1f} px  ΔY={dy:+.1f} px',
                  f'  Tracked position range     X={min(x[1] for x in locations):.1f}–{max(x[1] for x in locations):.1f}  Y={min(x[2] for x in locations):.1f}–{max(x[2] for x in locations):.1f} px']
    else:
        lines += ['  Face coordinates          No valid forehead ROI samples']
    if depths:
        lines += [f'  Center-field depth range   {min(z for _, z in depths):.3f}–{max(z for _, z in depths):.3f} m (not face-registered)']
    lines += ['', '  Window    Kinect   Vibeat    ΔBPM    Face X    Face Y  Depth m',
                 '  ───────────────────────────────────────────────────────────']
    errors = []
    n = 0
    for row in read_jsonl(paired_log):
        if row.get('event') != 'comparison_candidate' or row.get('kinect_region') != 'forehead' or row.get('method') != 'baseline_green':
            continue
        n += 1
        t_ns = row.get('kinect_window_end_monotonic_ns')
        kt = row.get('kinect_bpm_candidate')
        vt = row.get('vibeat_window_mean_bpm')
        if not isinstance(t_ns, (int, float)) or not math.isfinite(t_ns):
            continue
        t = float(t_ns) / 1e9
        li = bisect_right(loc_times, t)-1
        di = bisect_right(depth_times, t)-1
        loc = locations[li] if li >= 0 else None
        depth = depths[di][1] if di >= 0 else None
        def bpm_fmt(v):
            return f'{v:>7.1f}' if _finite_positive(v) else '      —'
        diff = float(kt)-float(vt) if _finite_positive(kt) and _finite_positive(vt) else None
        if diff is not None:
            errors.append(diff)
        lines.append(f'  {n:>6}  {bpm_fmt(kt)}  {bpm_fmt(vt)}  {diff:>+6.1f}  {loc[1]:>8.1f}  {loc[2]:>8.1f}  {depth:>7.3f}'
                     if diff is not None and loc is not None and depth is not None else
                     f'  {n:>6}  {bpm_fmt(kt)}  {bpm_fmt(vt)}  {f"{diff:+.1f}" if diff is not None else "—":>6}  {f"{loc[1]:.1f}" if loc else "—":>8}  {f"{loc[2]:.1f}" if loc else "—":>8}  {f"{depth:.3f}" if depth is not None else "—":>7}')
    if errors:
        lines += ['',f'  Paired-window MAE          {statistics.mean(abs(v) for v in errors):.2f} BPM ({len(errors)} windows)',
                  f'  Maximum absolute error     {max(abs(v) for v in errors):.2f} BPM',
                  f'  Signed error range         {min(errors):+.2f} to {max(errors):+.2f} BPM',
                  f'  Signed mean error          {statistics.mean(errors):+.2f} BPM']
    else:
        lines += ['  No forehead green paired-window reference available.']
    lines += ['', '  X/Y = last observed RGB forehead center at/before each window end.',
                 '  Depth = last observed center-field depth; not face distance.',
                 '  ΔBPM = Kinect minus Vibeat window mean; timing is uncorrected.',
                 '  Temporal co-occurrence does not establish causation.', '']
    return '\n'.join(lines)+'\n'


def compare_run_positions(current, earlier):
    """Report only directly measured session-to-session position and depth changes."""
    def read_metrics(folder):
        logs = sorted((folder/'kinect').glob('heart_rgb_*.jsonl'))
        if len(logs) != 1:
            raise ValueError(f'Expected exactly one optical log in {folder}')
        face = None
        depth = []
        for event in read_jsonl(logs[0]):
            if event.get('event') == 'roi_sample':
                roi = (event.get('regions') or {}).get('forehead') or {}
                box = roi.get('roi_xywh')
                if isinstance(box,(list,tuple)) and len(box)==4:
                    x,y,w,h = box
                    if all(isinstance(v,(int,float)) and math.isfinite(v) for v in box) and w>0 and h>0:
                        face=(float(x+w/2),float(y+h/2),float(w),float(h))
            elif event.get('event')=='depth_observation' and _finite_positive(event.get('center_depth_m')):
                depth.append(float(event['center_depth_m']))
        return face, statistics.median(depth) if depth else None
    previous_face, previous_depth = read_metrics(earlier)
    current_face, current_depth = read_metrics(current)
    lines = ['BETWEEN-RECORDING POSITION DIFFERENCE','─'*68,
             f'  Earlier   {earlier.name}',f'  Current   {current.name}']
    if previous_face and current_face:
        lines += [f'  RGB forehead center       ({previous_face[0]:.1f}, {previous_face[1]:.1f}) → ({current_face[0]:.1f}, {current_face[1]:.1f}) px',
                  f'  Change in X / Y          {current_face[0]-previous_face[0]:+.1f} / {current_face[1]-previous_face[1]:+.1f} px',
                  f'  ROI width / height        {previous_face[2]:g}×{previous_face[3]:g} → {current_face[2]:g}×{current_face[3]:g} px']
    else:
        lines += ['  RGB position comparison unavailable']
    if previous_depth is not None and current_depth is not None:
        lines += [f'  Center-field depth        {previous_depth:.3f} → {current_depth:.3f} m',
                  f'  Depth change             {(current_depth-previous_depth)*100:+.1f} cm']
    else:
        lines += ['  Depth comparison unavailable']
    lines += ['  These are image and center-field observations, NOT calibrated face 3D motion.', '']
    return '\n'.join(lines)+'\n'


def synchronized_human_report(kinect_log, ble_log, paired_log, run, duration_s=None):
    """Read-only presentation of preserved Kinect, BLE and comparison evidence."""
    bpm = defaultdict(list)
    rois = {}
    sequences = None
    depth_values = []
    depth_roi = None
    depth_coverage = None
    counts = Counter()
    for event in read_jsonl(kinect_log):
        kind = event.get('event')
        counts[kind] += 1
        if kind == 'roi_sample':
            sequences = (event.get('color_seq'), event.get('depth_seq'))
            for name, entry in (event.get('regions') or {}).items():
                if isinstance(entry, dict) and isinstance(entry.get('roi_xywh'), list) and len(entry['roi_xywh']) == 4:
                    rois[name] = entry
        elif kind == 'depth_observation':
            depth_roi = event.get('depth_frame_xywh')
            depth_coverage = (event.get('valid_depth_pixels'), event.get('sampled_depth_pixels'))
            z = event.get('center_depth_m')
            if isinstance(z, (int, float)) and math.isfinite(z) and z > 0:
                depth_values.append(float(z))
        elif kind in ('baseline_candidate', 'rgb_candidate'):
            result = event.get('result') or {}
            candidate = result.get('bpm') if kind == 'baseline_candidate' else result.get('bpm_candidate')
            if isinstance(candidate, (int, float)) and math.isfinite(candidate) and candidate > 0:
                region = 'forehead' if kind == 'baseline_candidate' else event.get('region', 'unknown')
                method = 'baseline_green' if kind == 'baseline_candidate' else result.get('method', 'unknown')
                bpm[(region, method)].append(float(candidate))

    references = []
    for event in read_jsonl(ble_log):
        if event.get('event') != 's5w_indication':
            continue
        for packet in event.get('decoded', []):
            value = packet.get('bpm_candidate')
            if packet.get('crc_valid') and packet.get('nonzero') and isinstance(value, (int, float)) and math.isfinite(value):
                references.append(float(value))

    paired_values = defaultdict(list)
    paired_errors = defaultdict(list)
    for event in read_jsonl(paired_log):
        if event.get('event') != 'comparison_candidate':
            continue
        key = (event.get('kinect_region'), event.get('method'))
        ref = event.get('vibeat_window_mean_bpm')
        err = event.get('bpm_difference_vs_window_mean')
        if isinstance(ref, (int, float)) and isinstance(err, (int, float)) and math.isfinite(ref) and math.isfinite(err):
            paired_values[key].append(float(ref))
            paired_errors[key].append(abs(float(err)))

    width = 68
    rule = '─' * width
    title = 'KINECT + VIBEAT RESEARCH MONITOR'
    subtitle = 'SYNCHRONIZED MEASUREMENT'
    lines = ['╔'+'═'*width+'╗',
             '║'+title.center(width)+'║',
             '║'+subtitle.center(width)+'║',
             '╚'+'═'*width+'╝', '']
    def section(title):
        lines.extend([title, rule])
    def field(label, value):
        lines.append(f'  {label:<29} {value}')
    def median(values):
        return statistics.median(values) if values else None

    section('SESSION')
    field('Requested duration', f'{duration_s:g} seconds' if duration_s is not None else 'Not recorded')
    field('Kinect RGB', '1920 × 1080 pixels')
    field('Kinect depth', '512 × 424 pixels')
    field('Kinect pulse', 'MEASURED' if bpm else 'NO BPM ESTIMATES')
    field('Vibeat reference', f'VALID DATA — {len(references)} packet'+('' if len(references)==1 else 's') if references else 'NO VALID BPM DATA')
    lines.append('')

    section('HEART RATE  |  BPM')
    lines.append(f"  {'Region / method':<26} {'Kinect':>8} {'Vibeat*':>9} {'MAE*':>8} {'Windows':>8}")
    method_order = [('forehead','baseline_green'), ('forehead','chrom'), ('forehead','pos'),
                    ('cheek_left','chrom'), ('cheek_left','pos'),
                    ('cheek_right','chrom'), ('cheek_right','pos')]
    keys = method_order + sorted(k for k in bpm if k not in method_order)
    for key in keys:
        values = bpm.get(key, [])
        if not values:
            continue
        r = median(paired_values.get(key, []))
        e = statistics.mean(paired_errors[key]) if paired_errors.get(key) else None
        r_text = f'{r:.1f}' if r is not None else '—'
        e_text = f'{e:.2f}' if e is not None else '—'
        lines.append(f"  {key[0]+'/'+key[1]:<26} {median(values):>8.1f} {r_text:>9} {e_text:>8} {len(values):>8}")
    if not bpm:
        field('Measurements', 'No BPM candidates recorded')
    lines.append('  * Vibeat: paired-window median; MAE: paired-window mean absolute error.')
    if references:
        field('Vibeat overall median', f'{median(references):.1f} BPM')
    lines.append('')

    section('SUBJECT POSITION & CAMERA DISTANCE')
    field('Person-to-camera distance', 'NOT VERIFIED (face registration unavailable)')
    if depth_values:
        distance = median(depth_values)
        field('Center-field depth', f'{distance:.3f} m / {distance*3.280839895:.2f} ft')
    else:
        field('Center-field depth', 'No valid depth samples')
    if isinstance(depth_roi, (list, tuple)) and len(depth_roi)==4:
        field('Depth ROI (X, Y, W, H)', ', '.join(str(n) for n in depth_roi))
    if depth_coverage and all(isinstance(n, int) for n in depth_coverage):
        field('Depth valid pixels (latest)', f'{depth_coverage[0]} / {depth_coverage[1]}')
    field('Depth observations', str(counts['depth_observation']))
    field('Depth attribution', 'Center field; NOT registered to facial RGB ROI')
    if 'forehead' in rois:
        x, y, w, h = rois['forehead']['roi_xywh']
        field('RGB face center (X, Y)', f'({x+w/2:g}, {y+h/2:g}) px')
    lines.append('')
    lines.append(f"  {'RGB region':<18} {'X':>6} {'Y':>6} {'W':>6} {'H':>6} {'Pixels':>8}")
    for region in ('forehead','cheek_left','cheek_right'):
        rec = rois.get(region)
        if rec:
            x,y,w,h = rec['roi_xywh']
            valid = rec.get('valid_pixels')
            lines.append(f'  {region:<18} {x:>6} {y:>6} {w:>6} {h:>6} {str(valid) if valid is not None else "—":>8}')
    if not rois:
        field('RGB regions', 'No tracked regions')
    lines.append('')

    section('OPTICAL MEASUREMENTS  |  MEAN RGB')
    lines.append(f"  {'Region':<18} {'Red':>12} {'Green':>12} {'Blue':>12}")
    for region in ('forehead','cheek_left','cheek_right'):
        rec = rois.get(region)
        rgb = rec.get('rgb_mean') if rec else None
        if isinstance(rgb, (list, tuple)) and len(rgb)==3 and all(isinstance(v,(int,float)) and math.isfinite(v) for v in rgb):
            lines.append(f'  {region:<18} {rgb[0]:>12.2f} {rgb[1]:>12.2f} {rgb[2]:>12.2f}')
    if not rois:
        field('Optical data', 'Unavailable')
    lines.append('')

    section('RESEARCH OBSERVATIONS')
    field('RGB optical samples', str(counts['roi_sample']))
    field('Pulse method/window records', str(sum(len(v) for v in bpm.values())))
    field('Depth observations', str(counts['depth_observation']))
    fg = bpm.get(('forehead','baseline_green'), [])
    fc = bpm.get(('forehead','chrom'), [])
    fp = bpm.get(('forehead','pos'), [])
    if fg and fc and fp:
        field('Forehead method medians', f'GREEN {median(fg):.1f} / CHROM {median(fc):.1f} / POS {median(fp):.1f} BPM')
    field('Reference comparison', f'{sum(len(v) for v in paired_errors.values())} paired windows' if any(paired_errors.values()) else 'No paired reference windows')
    lines.append('')

    lines.extend(position_pulse_analysis(kinect_log, paired_log).rstrip('\n').split('\n'))
    lines.append('')

    section('EVIDENCE  |  READ-ONLY SOURCE FILES')
    field('Kinect optical + depth', kinect_log.name)
    field('Original Vibeat serial', 'esp32_serial.raw')
    field('Decoded BLE events', ble_log.name)
    field('Window comparisons', paired_log.name)
    field('Kinect SHA-256', sha256(kinect_log))
    field('Vibeat SHA-256', sha256(ble_log))
    field('Comparison SHA-256', sha256(paired_log))
    field('Recording directory', str(run))
    return '\n'.join(lines)+'\n'

def compose_examination(report, kinect_log, paired_log, *, comparison=None):
    """One final examiner report, one footer. Never adjusts raw pulse estimates.

    The frequency reviewer examines the preserved source records independently.
    Diagnostic power bins are computed only where sufficient optical samples exist.
    """
    if __package__:
        from .kinecttrace_pulsetrace_v2 import detect_frequency_switches
    else:
        from kinecttrace_pulsetrace_v2 import detect_frequency_switches
    review = detect_frequency_switches(kinect_log, paired_log)
    rule = '─' * 68
    # Keep the examiner findings together with analysis, BEFORE evidence/provenance.
    marker = 'EVIDENCE  |  READ-ONLY SOURCE FILES'
    if report.count(marker) != 1:
        raise ValueError('Unexpected report layout: evidence section not unique')
    analysis, evidence = report.split(marker, 1)
    lines = [analysis.rstrip(), '', 'PULSETRACE | EXAMINER FINDINGS', rule]
    findings = review['findings']
    grouped = Counter((f['region'], f['method']) for f in findings)
    lines.append(f"  Abrupt transitions (all methods)   {len(findings)}")
    if not findings:
        lines.append('  No transitions met the explicitly configured review criteria.')
    else:
        primary = [f for f in findings if (f['region'],f['method'])==('forehead','baseline_green')]
        if primary:
            lines.append(f'  Forehead GREEN transitions        {len(primary)}')
            for f in primary[:2]:
                before, after = f['before'], f['after']
                lines.append(f"  BPM transition                   {before['kinect_bpm']:.1f} → {after['kinect_bpm']:.1f}  (Δ{f['delta_bpm']:+.1f})")
                r0, r1 = before['reference_bpm'], after['reference_bpm']
                if r0 is not None and r1 is not None:
                    lines.append(f'  Vibeat window mean               {r0:.1f} → {r1:.1f} BPM')
                lines.append(f"  Face movement (X, Y)             {f['rgb_xy_delta_px']} px")
                dz=f['center_field_depth_delta_m']
                lines.append(f'  Center-depth change              {dz:+.3f} m' if dz is not None else '  Center-depth change              Not observed')
                lines.append(f'  Frequency ratio                  {f["frequency_ratio"]:.3f}:1')
                for label, descriptor in (('spectrum_before','Before'),('spectrum_after','After')):
                    sp = f.get(label)
                    if not sp: continue
                    if sp['status']=='CALCULATED':
                        base=sp.get('fundamental_reference_bin') or {}
                        twice=sp.get('double_reference_bin') or {}
                        lines.append(f"  {descriptor:<6} optical spectrum         peak={sp.get('observed_peak_bpm')} BPM; 1× power={base.get('power',0):.3g}; 2× power={twice.get('power',0):.3g}")
                    else:
                        lines.append(f'  {descriptor:<6} optical spectrum         {sp["status"]}')
                lines.append('  Finding                          ' + f['interpretation'].replace('_',' '))
                lines.append(f"  Evidence lines                   comparison {before['source_line']}, {after['source_line']}")
            if len(primary)>2: lines.append(f'  Other GREEN transitions          {len(primary)-2}')
        lines.append('  Other methods flagged            '+(', '.join(f'{r}/{m}: {n}' for (r,m),n in sorted(grouped.items()) if (r,m)!=('forehead','baseline_green')) or 'None'))
        lines.append('  Interpretation                   Review required; no automatic BPM correction')
    lines.append('  Source assessment                Read-only; cause not yet established')
    if comparison:
        lines.extend(['', comparison.rstrip()])
    lines.extend(['', marker + evidence.rstrip(), '', rule,
                  '  EXPERIMENTAL OPTICAL PULSE MEASUREMENTS | EVIDENCE PRESERVED',
                  '═'*68])
    return '\n'.join(lines)+'\n'


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--bridge', type=Path, help='Explicit verified KinectTrace capture bridge')
    ap.add_argument('--depth-monitor',type=Path,default=DEPTH_MONITOR,
                    help='Research-only RGB+depth monitor; never edits frozen baseline')
    ap.add_argument('--serial', default='/dev/ttyUSB0')
    ap.add_argument('--s5w-address', default=S5W_ADDRESS)
    ap.add_argument('--duration', type=float, default=30.0, help='Stop after seconds; no keyboard movement needed')
    ap.add_argument('--model', default=None, help='Existing YOLO pose weights; default model identifier yolo11n-pose.pt')
    ap.add_argument('--output-root', type=Path, default=DEFAULT_DIR)
    ap.add_argument('--compare-run', type=Path, metavar='EARLIER_RUN', help='Optional read-only earlier session for XY/depth differences')
    ap.add_argument('--report-only', type=Path, metavar='RUN_DIRECTORY',
                    help='Read preserved synchronized evidence and print the clean report without starting hardware')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    if args.self_test:
        assert crc8_maxim(b'') == 0
        assert decode_line(b'hello') is None
        assert decode_line(b'DATA ms=10415 uuid=6e400003-b5a3-f393-e0a9-e50e24dcca9e kind=indication raw=aa550f08016249006d00005e')['decoded'][0]['bpm_candidate'] == 73
        print('CODE_CHECK_PASS (offline only; no hardware run)')
        return
    if args.report_only:
        run = args.report_only.expanduser().resolve(strict=True)
        logs = sorted((run/'kinect').glob('heart_rgb_*.jsonl'))
        ble = run/'esp32_events.jsonl'
        paired = run/'comparison_candidates.jsonl'
        if len(logs) != 1 or not ble.is_file() or not paired.is_file():
            ap.error('Preserved run needs one Kinect JSONL, ESP32 events, and comparison JSONL')
        stored = run/'manifest.json'
        recorded_duration = None
        if stored.is_file():
            try:
                recorded_duration = json.loads(stored.read_text()).get('requested_duration_seconds')
            except (ValueError, OSError):
                pass
        report = synchronized_human_report(logs[0], ble, paired, run, duration_s=recorded_duration)
        comparison = compare_run_positions(run, args.compare_run.expanduser().resolve(strict=True)) if args.compare_run else None
        report = compose_examination(report, logs[0], paired, comparison=comparison)
        output = run/'human_sync_report_examiner_v7.txt'
        if output.exists():
            ap.error(f'Clean report already exists, refusing overwrite: {output}')
        output.write_text(report, encoding='utf-8')
        print(report, end='', flush=True)
        print('CLEAN_REPORT', output, flush=True)
        reader=Path(__file__).with_name('kinecttrace_pulsetrace_v2.py')
        if reader.is_file() and not (run/'kinecttrace_pulsetrace_v2/pulse_trace_report.txt').exists():
            result=subprocess.run([sys.executable,str(reader),str(run)],capture_output=True,text=True)
            if result.returncode: print('PULSETRACE_REVIEW_GENERATION_FAILED',result.stderr.strip()[-300:],flush=True)
            else: print('PULSETRACE_REPORT',run/'kinecttrace_pulsetrace_v2/pulse_trace_report.txt',flush=True)
        return
    if not re.fullmatch(r'(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}', args.s5w_address):
        ap.error('invalid S5W Bluetooth address')
    if args.duration < 20:
        ap.error('duration must be >=20 seconds for 15-second rPPG window')
    depth_monitor=args.depth_monitor.expanduser().resolve(strict=True)
    if not depth_monitor.is_file():
        ap.error('RGB+depth monitor missing')
    library = args.bridge.expanduser().resolve(strict=True)
    python = Path(sys.executable)
    if not library.is_file() or not python.is_file():
        ap.error('Bridge or installed SDK Python missing')
    # Open serial before Kinect for concurrent raw BLE evidence; no pulse packet gate.
    fd = open_serial(args.serial)
    output_root = args.output_root.expanduser().resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    folder = output_root / f'joint_{stamp}'
    folder.mkdir(exist_ok=False)
    raw_path = folder / 'esp32_serial.raw'
    ble_path = folder / 'esp32_events.jsonl'
    camera_output = folder / 'kinect'
    camera_output.mkdir()
    errors = []
    stop = threading.Event()
    pulse_ready = threading.Event()
    pulse_counts = Counter()
    worker = threading.Thread(target=serial_worker,
                              args=(fd, stop, raw_path, ble_path, errors, pulse_ready, pulse_counts),
                              daemon=True)
    worker.start()
    # The standalone s5w_gatt/capture.py sends CONNECT after opening serial.
    # The former joint recorder opened O_RDONLY and never initiated BLE at all.
    # Allow the ESP32 boot/reset banner time to start after tty open, then command.
    time.sleep(3.0)
    connect_cmd = f'CONNECT {args.s5w_address}\n'.encode('ascii')
    os.write(fd, connect_cmd)
    print('S5W_CONNECT_SENT', args.s5w_address, flush=True)
    # Fail closed before opening Kinect when no usable Vibeat reference is arriving.
    # The existing serial_worker sets pulse_ready only for CRC-valid nonzero BPM packets.
    if not pulse_ready.wait(timeout=10.0):
        os.write(fd, connect_cmd)  # One bounded reconnect attempt; do not restart ESP32.
        print('VIBEAT_CONNECT_RETRY | Awaiting valid S5W reference', flush=True)
        if not pulse_ready.wait(timeout=10.0):
            stop.set()
            worker.join(timeout=3.0)
            os.close(fd)
            print('KINECTTRACE | PREFLIGHT FAIL: NO_VALID_VIBEAT_REFERENCE', flush=True)
            print('Camera not opened; raw ESP32 evidence:', raw_path, flush=True)
            print('ESP32 event evidence:', ble_path, flush=True)
            if errors:
                print('Serial errors:', '; '.join(errors), flush=True)
            sys.exit(2)
    print('VIBEAT_PREFLIGHT PASS | CRC-valid BPM received before camera start', flush=True)
    print('SYNC_ACQUISITION_START | Kinect pulse + depth; BLE collected concurrently', flush=True)
    selected_monitor=depth_monitor
    research_source_sha256=sha256(depth_monitor)
    command = [str(python), str(selected_monitor), '--library', str(library),
               '--output', str(camera_output)]
    command += ['--duration',str(args.duration),'--no-display']
    if args.model:
        command += ['--model', args.model]
    # Optional model is explicit; monitor retains its validated model default.
    start_ns = time.monotonic_ns()
    p = None
    code = None
    forced_stop = None
    # Total elapsed wall-clock budget: 120 seconds startup + requested capture
    # + 90 seconds evidence finalization. Monitor controls actual capture length.
    supervisor_deadline = time.monotonic() + 120.0 + args.duration + 90.0
    try:
        with (folder/'kinect_stdout.txt').open('wb') as stdout, (folder/'kinect_stderr.txt').open('wb') as stderr:
            p = subprocess.Popen(command, stdout=stdout, stderr=stderr,
                                 cwd=str(folder), start_new_session=True)
            print('JOINT_CAPTURE', folder, flush=True)
            print('VIBEAT_SERIAL', args.serial, 'KINECT_PID', p.pid, flush=True)
            print('DURATION_SECONDS', args.duration, 'monitor owns acquisition timer', flush=True)
            while p.poll() is None and time.monotonic() < supervisor_deadline:
                time.sleep(.2)
            if p.poll() is None:
                forced_stop = 'SUPERVISOR_HARD_DEADLINE_EXCEEDED'
                os.killpg(p.pid, signal.SIGINT)
                try:
                    p.wait(timeout=90)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGTERM)
                    try:
                        p.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        os.killpg(p.pid, signal.SIGKILL)
                        p.wait(timeout=10)
            code = p.returncode
    except KeyboardInterrupt:
        forced_stop = 'OPERATOR_INTERRUPTED'
        if p is not None and p.poll() is None:
            os.killpg(p.pid, signal.SIGINT)
            try:
                p.wait(timeout=90)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGTERM)
                try:
                    p.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait(timeout=10)
        code = p.returncode if p is not None else None
    finally:
        stop.set()
        worker.join(timeout=3)
        os.close(fd)
    if forced_stop is not None:
        print('KINECTTRACE_SUPERVISOR_FORCED_STOP', forced_stop, flush=True)
        # Never report a forced shutdown as a successful child monitor run.
        code = 124 if forced_stop == 'SUPERVISOR_HARD_DEADLINE_EXCEEDED' else 130
    logs = sorted(camera_output.glob('heart_rgb_*.jsonl'))
    comparisons = None
    summary = {'schema': NAME, 'start_host_monotonic_ns': start_ns,
               'start_utc': stamp, 'capture_bridge': str(library),
               'capture_bridge_sha256': sha256(library),
               'research_monitor_path':str(depth_monitor),
               'research_monitor_sha256_before_run':research_source_sha256,
               'research_monitor_sha256_after_run':sha256(depth_monitor),
               'research_monitor_unchanged_during_run':sha256(depth_monitor)==research_source_sha256,
               'kinect_exit_code': code,
               'serial_errors': errors,
               's5w_preflight_required': False,
               's5w_connect_command': connect_cmd.decode('ascii').strip(),
               's5w_valid_packets_observed': pulse_counts['crc_valid_nonzero'],
               'serial_raw_sha256': sha256(raw_path) if raw_path.exists() else None,
               'serial_raw_bytes': raw_path.stat().st_size if raw_path.exists() else 0,
               'kinect_logs': [str(x) for x in logs],
               'timebase': 'Both sources host CLOCK_MONOTONIC; ESP32 device millis preserved separately.',
               'limitations': ['Serial receive timestamp occurs after BLE transit and UART buffering.',
                               'Kinect timestamp is assigned when decoded frame returns to Python.',
                               'Kinect BPM candidates use trailing windows; window center is proxy.',
                               'Vibeat window mean uses host-reception samples without interpolation or latency correction.',
                               'Vibeat numeric mapping is provisional until independently verified.',
                               'No clinical or physiological accuracy claimed.']}
    if len(logs)==1:
        summary['kinect_log_sha256'] = sha256(logs[0])
        summary['comparisons'] = make_pairs(logs[0],ble_path,folder/'comparison_candidates.jsonl')
    else:
        summary['status'] = 'NO_UNIQUE_KINECT_RECORDING'
    (folder/'manifest.json').write_text(json.dumps(summary,indent=2)+'\n')
    if len(logs)==1:
        human = synchronized_human_report(logs[0], ble_path, folder/'comparison_candidates.jsonl', folder, duration_s=args.duration)
        human = compose_examination(human, logs[0], folder/'comparison_candidates.jsonl')
        human_path = folder/'human_sync_report.txt'
        human_path.write_text(human,encoding='utf-8')
        print('\n'+human,flush=True)
        print('HUMAN_REPORT',human_path,flush=True)
    if len(logs)==1:
        reader = Path(__file__).with_name('kinecttrace_pulsetrace_v2.py')
        if reader.is_file():
            result = subprocess.run([str(python), str(reader), str(folder)], capture_output=True, text=True)
            if result.returncode==0:
                print('PULSETRACE_REPORT',folder/'kinecttrace_pulsetrace_v2/pulse_trace_report.txt',flush=True)
            else:
                print('PULSETRACE_READER_STATUS',result.returncode, 'See preserved source files',flush=True)
                (folder/'pulsetrace_reader_stderr.log').write_text(result.stderr+result.stdout)
    print('EVIDENCE', folder, flush=True)
    if errors: print('SERIAL_ERRORS', errors,flush=True)
    if code != 0 or errors or len(logs) != 1:
        print('KINECTTRACE_MONITOR_FAILURE', 'exit='+str(code), 'serial_errors='+str(len(errors)), 'kinect_logs='+str(len(logs)), flush=True)
        sys.exit(2)
    if not summary.get('comparisons',{}).get('vibeat_numeric_crc_valid_nonzero'):
        print('VIBEAT_REFERENCE_UNAVAILABLE | Kinect pulse and depth evidence preserved; no paired accuracy claim', flush=True)


if __name__ == '__main__':
    main()
