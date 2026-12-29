#!/usr/bin/env python3
"""Read-only KinectTrace PulseTrace research extension for preserved Kinect/Vibeat sessions.

Normalized observations are written to a new output folder under the session.
The original Kinect, BLE, comparison, and manifest files are never modified.
"""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path
import statistics
from bisect import bisect_right

SWITCH_SCHEMA = "kinecttrace.pulsetrace.frequency_review.v2"

SCHEMA='kinecttrace.pulsetrace.observation.v1'

def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):
            h.update(chunk)
    return h.hexdigest()

def records(path):
    with path.open(encoding='utf-8') as f:
        for n,line in enumerate(f,1):
            if not line.strip(): continue
            try:
                v=json.loads(line)
            except (ValueError,TypeError) as e:
                raise ValueError(f'{path.name}:{n}: malformed JSONL') from e
            if not isinstance(v,dict): raise ValueError(f'{path.name}:{n}: expected JSON object')
            yield n,v

def valid(x):
    return isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x)

def _last_at(series, times, t):
    i = bisect_right(times, t) - 1
    return series[i] if i >= 0 else None


def _diagnostic_spectrum(samples, end_s, window_s, reference_bpm):
    """Independent reanalysis using established green-band periodogram; never alters estimator."""
    if not (valid(end_s) and valid(window_s) and window_s > 0 and valid(reference_bpm) and reference_bpm > 0):
        return {'status': 'INSUFFICIENT_WINDOW_METADATA'}
    selected = [(t, g) for t, g in samples if end_s - window_s - 0.05 <= t <= end_s + 0.05]
    if len(selected) < 100:
        return {'status': 'INSUFFICIENT_GREEN_SAMPLES', 'samples': len(selected)}
    try:
        import numpy as np
        from scipy.signal import detrend, butter, sosfiltfilt, periodogram
        arr = np.asarray(selected, dtype=float)
        t, x = arr[:, 0], arr[:, 1]
        good = np.isfinite(t) & np.isfinite(x)
        t, x = t[good], x[good]
        increasing = np.r_[True, np.diff(t) > 0]
        t, x = t[increasing], x[increasing]
        if len(t) < 100 or t[-1] - t[0] < 10:
            return {'status': 'INSUFFICIENT_GREEN_SPAN', 'samples': len(t)}
        dt = np.diff(t)
        fs = min(30.0, 1.0 / float(np.median(dt)))
        if fs <= 7.5:
            return {'status': 'INSUFFICIENT_SAMPLE_RATE', 'fs': fs}
        tt = np.arange(t[0], t[-1], 1.0/fs)
        y = np.interp(tt, t, x)
        if len(y) < 128 or float(np.std(y)) < 1e-5:
            return {'status': 'INSUFFICIENT_SIGNAL_VARIATION'}
        y = sosfiltfilt(butter(3, (0.7,3.0), btype='bandpass', fs=fs, output='sos'), detrend(y))
        freq, power = periodogram(y, fs=fs, window='hann', nfft=max(4096, len(y)))
        band = (freq >= 0.7) & (freq <= 3.0)
        selected_peak = int(np.argmax(np.where(band, power, -np.inf)))
        fundamental_hz = reference_bpm / 60.0
        harmonic_hz = 2 * fundamental_hz
        def spectral_bin(hz):
            if not (0.7 <= hz <= 3.0): return None
            idx = int(np.argmin(np.abs(freq - hz)))
            return {'frequency_bpm': round(float(freq[idx]*60), 3), 'power': float(power[idx])}
        base, twice = spectral_bin(fundamental_hz), spectral_bin(harmonic_hz)
        return {'status':'CALCULATED', 'sample_count':int(len(t)),
                'sample_span_s':round(float(t[-1]-t[0]),3),
                'observed_peak_bpm':round(float(freq[selected_peak]*60),2),
                'fundamental_reference_bin':base,'double_reference_bin':twice,
                'double_over_fundamental_power':(round(twice['power']/base['power'],4)
                    if twice and base and base['power'] > 0 else None),
                'method':'independent detrend + Butterworth 0.7-3Hz + Hann periodogram; reference frequencies are diagnostics, not estimator tuning'}
    except (ImportError, ValueError, FloatingPointError, ZeroDivisionError) as exc:
        return {'status':'SPECTRUM_UNAVAILABLE','reason':type(exc).__name__}


def detect_frequency_switches(kinect_log, pairs, *, min_jump_bpm=20.0,
                              harmonic_ratio_tolerance=0.12, max_reference_change_bpm=5.0):
    """Flag abrupt neighboring-window changes; ratios are hypotheses, not diagnoses.

    Thresholds are explicit examiner configuration, never inferred from test labels.
    """
    config={'min_jump_bpm':min_jump_bpm,'harmonic_ratio_tolerance':harmonic_ratio_tolerance,
            'max_reference_change_bpm':max_reference_change_bpm}
    if not (min_jump_bpm > 0 and 0 < harmonic_ratio_tolerance < 1 and max_reference_change_bpm >= 0):
        raise ValueError('Invalid reviewer configuration')
    roi_samples=[]; roi_by_segment=defaultdict(list); positions=[]; depth=[]
    for n, row in records(kinect_log):
        t=row.get('monotonic_s')
        if not valid(t): continue
        t=float(t)
        if row.get('event')=='roi_sample':
            face=(row.get('regions') or {}).get('forehead') or {}
            box=face.get('roi_xywh')
            rgb=face.get('rgb_mean')
            if isinstance(box,(list,tuple)) and len(box)==4 and all(valid(v) for v in box) and box[2]>0 and box[3]>0:
                positions.append((t, float(box[0]+box[2]/2), float(box[1]+box[3]/2), n))
            if isinstance(rgb,(list,tuple)) and len(rgb)==3 and valid(rgb[1]):
                roi_by_segment[str(row.get('segment'))].append((t,float(rgb[1])))
        elif row.get('event')=='depth_observation':
            z=row.get('center_depth_m')
            if valid(z) and z>0: depth.append((t,float(z),n))
    positions.sort();depth.sort()
    pt=[v[0] for v in positions];zt=[v[0] for v in depth]
    for values in roi_by_segment.values(): values.sort()
    grouped=defaultdict(list)
    for n,row in records(pairs):
        if row.get('event') != 'comparison_candidate': continue
        k=row.get('kinect_bpm_candidate'); t_ns=row.get('kinect_window_end_monotonic_ns')
        if not (valid(k) and k>0 and valid(t_ns)): continue
        key=(str(row.get('kinect_region')), str(row.get('method')))
        time_s=t_ns/1e9
        v=row.get('vibeat_window_mean_bpm')
        position=_last_at(positions,pt,time_s)
        z=_last_at(depth,zt,time_s)
        grouped[key].append({'source_line':n,'time_s':time_s,'kinect_bpm':float(k),
           'reference_bpm':float(v) if valid(v) and v>0 else None,
           'window_s':row.get('kinect_window_s'),
           'rgb_xy': [position[1],position[2]] if position else None,
           'center_depth_m':z[1] if z else None,
           'segment': None})
    # Find original segment for each event from timestamped candidate, without crossing reset boundaries.
    cands=defaultdict(list)
    for n,row in records(kinect_log):
        if row.get('event') not in ('baseline_candidate','rgb_candidate') or not valid(row.get('monotonic_s')): continue
        result=row.get('result') or {}
        key=('forehead','baseline_green') if row['event']=='baseline_candidate' else (str(row.get('region')),str(result.get('method')))
        cands[key].append((float(row['monotonic_s']),str(row.get('segment'))))
    for key,rows in grouped.items():
        candidates=cands.get(key,[])
        for i,row in enumerate(rows):
            if i < len(candidates) and abs(row['time_s']-candidates[i][0]) < .05:
                row['segment']=candidates[i][1]
        rows.sort(key=lambda r:r['time_s'])
    findings=[]
    for key,rows in sorted(grouped.items()):
        for before,after in zip(rows, rows[1:]):
            if before['segment'] is None or after['segment'] is None or before['segment']!=after['segment']: continue
            old,new=before['kinect_bpm'], after['kinect_bpm']
            jump=new-old
            if abs(jump)<min_jump_bpm:continue
            ratio=max(old,new)/min(old,new)
            is_near_double=abs(ratio-2.0) <= harmonic_ratio_tolerance*2.0
            r0,r1=before['reference_bpm'],after['reference_bpm']
            reference_stable=(r0 is not None and r1 is not None and abs(r1-r0)<=max_reference_change_bpm)
            xy_delta=([round(after['rgb_xy'][i]-before['rgb_xy'][i],3) for i in (0,1)]
                     if before['rgb_xy'] and after['rgb_xy'] else None)
            depth_delta=(round(after['center_depth_m']-before['center_depth_m'],5)
                         if before['center_depth_m'] is not None and after['center_depth_m'] is not None else None)
            ref=(r1 if r1 is not None else r0)
            spectrum_before=(_diagnostic_spectrum(roi_by_segment.get(before['segment'],[]),before['time_s'],before['window_s'],ref)
                             if key==('forehead','baseline_green') and ref else None)
            spectrum_after=(_diagnostic_spectrum(roi_by_segment.get(after['segment'],[]),after['time_s'],after['window_s'],ref)
                             if key==('forehead','baseline_green') and ref else None)
            findings.append({'kind':'PULSE_FREQUENCY_TRANSITION','region':key[0],'method':key[1],
              'before':before,'after':after, 'delta_bpm':round(jump,3),'frequency_ratio':round(ratio,4),
              'candidate_second_harmonic':bool(is_near_double),
              'reference_stable_across_transition':reference_stable if r0 is not None and r1 is not None else None,
              'rgb_xy_delta_px':xy_delta,'center_field_depth_delta_m':depth_delta,
              'spectrum_before':spectrum_before,'spectrum_after':spectrum_after,
              'interpretation':'POSSIBLE_HARMONIC_SELECTION_CHANGE; NOT ROOT-CAUSE ESTABLISHED'
                if is_near_double else 'ABRUPT_FREQUENCY_CHANGE; CAUSE NOT ESTABLISHED',
              'evidence':'comparison_candidate source line numbers refer to preserved comparison_candidates.jsonl'})
    return {'schema':SWITCH_SCHEMA,'configuration':config,'source_kinect_sha256':digest(kinect_log),
            'source_comparison_sha256':digest(pairs),'analyzed_method_counts':{f'{k[0]}/{k[1]}':len(v) for k,v in grouped.items()},
            'transition_count':len(findings),'findings':findings}


def frequency_findings_text(result):
    lines=['','FREQUENCY TRANSITIONS | INDEPENDENT REVIEW','-'*54]
    lines.append(f"  Flagged adjacent-window transitions: {result['transition_count']}")
    if not result['findings']:
        lines.append('  No transitions met the configured review criteria. Not proof of stable pulse.')
    for f in result['findings']:
        a,b=f['before'],f['after']
        lines += [f"  {f['region']}/{f['method']}: {a['kinect_bpm']:.1f} -> {b['kinect_bpm']:.1f} BPM, delta={f['delta_bpm']:+.1f}",
                  f"    Reference: {a['reference_bpm']} -> {b['reference_bpm']} BPM; stable={f['reference_stable_across_transition']}",
                  f"    Face delta XY (pixels): {f['rgb_xy_delta_px']}; center-depth delta (m): {f['center_field_depth_delta_m']}",
                  f"    Finding: {f['interpretation']}",
                  f"    Evidence: comparison lines {a['source_line']} and {b['source_line']}"]
        for label in ('spectrum_before','spectrum_after'):
            spec=f[label]
            if spec:
                lines.append(f"    {label}: {spec['status']}; peak={spec.get('observed_peak_bpm','—')} BPM; double/fund power={spec.get('double_over_fundamental_power','—')}")
    lines += ['  Ratios flag candidate harmonics only; spectra do not establish physiological cause.',
              '  Reference uses uncorrected host reception and trailing windows.',
              '  Native depth ROI is center-field, NOT verified subject distance.', '']
    return '\n'.join(lines)


def analyze(folder, output=None, *, min_jump_bpm=20.0, harmonic_ratio_tolerance=0.12, max_reference_change_bpm=5.0):
    folder=Path(folder).resolve(strict=True)
    raw=sorted((folder/'kinect').glob('heart_rgb_*.jsonl'))
    if len(raw)!=1:raise ValueError('Expected precisely one preserved Kinect RGB JSONL')
    ble=folder/'esp32_events.jsonl'; pairs=folder/'comparison_candidates.jsonl'; manifest=folder/'manifest.json'
    for p in (ble,pairs,manifest):
        if not p.is_file(): raise FileNotFoundError(p)
    meta=json.loads(manifest.read_text())
    expected=meta.get('kinect_log_sha256')
    if expected and expected!=digest(raw[0]): raise ValueError('Kinect source SHA-256 mismatch')
    expected=meta.get('serial_raw_sha256')
    if expected and (folder/'esp32_serial.raw').is_file() and digest(folder/'esp32_serial.raw')!=expected:
        raise ValueError('Serial raw SHA-256 mismatch')
    inputs={p.name:{'path':str(p),'sha256':digest(p)} for p in (raw[0],ble,pairs,manifest)}
    roi_latest={}; bpm=defaultdict(list); refs=[]; mae=defaultdict(list); depths=[]
    counts=Counter(); normalized=[]; prev_t={}
    def emit(source,n,obj,kind,t=None,**fields):
        data={'schema':SCHEMA,'kind':kind,'source_file':source.name,'source_line':n,
              'host_monotonic_s':t,**fields}
        normalized.append(data)
        if valid(t):
            if source.name in prev_t and t<prev_t[source.name]: counts['timestamp_regressions']+=1
            prev_t[source.name]=t
    for n,e in records(raw[0]):
        event=e.get('event'); counts[f'kinect_{event}']+=1
        t=e.get('monotonic_s');t=float(t) if valid(t) else None
        if event=='roi_sample':
            regions=e.get('regions') or {}
            if isinstance(regions,dict):
                for name,region in regions.items():
                    if not isinstance(region,dict):continue
                    xy=region.get('roi_xywh'); rgb=region.get('rgb_mean')
                    if not (isinstance(xy,list) and len(xy)==4):continue
                    roi_latest[name]=region
                    emit(raw[0],n,e,'rgb_region_sample',t,region=name,
                         rgb_xywh=xy,rgb_mean=rgb,valid_pixels=region.get('valid_pixels'),
                         color_seq=e.get('color_seq'),depth_seq=e.get('depth_seq'))
        elif event=='depth_observation':
            z=e.get('center_depth_m')
            if valid(z) and z>0: depths.append(float(z))
            emit(raw[0],n,e,'native_depth_center',t,depth_center_m=z,
                 native_depth_xywh=e.get('depth_frame_xywh'),
                 native_depth_resolution=e.get('depth_frame_resolution'),
                 valid_pixels=e.get('valid_depth_pixels'),
                 sampled_pixels=e.get('sampled_depth_pixels'),
                 attribution='CENTER_FIELD_NOT_REGISTERED_TO_FACE',
                 depth_seq=e.get('depth_seq'))
        elif event in ('baseline_candidate','rgb_candidate'):
            result=e.get('result') or {}
            if not isinstance(result,dict):continue
            region='forehead' if event=='baseline_candidate' else e.get('region')
            method='baseline_green' if event=='baseline_candidate' else result.get('method')
            value=result.get('bpm') if event=='baseline_candidate' else result.get('bpm_candidate')
            if valid(value) and value>0 and region and method:
                bpm[(region,method)].append(float(value))
                emit(raw[0],n,e,'optical_pulse_estimate',t,region=region,method=method,
                     bpm=float(value),window_s=result.get('window_s'),segment=e.get('segment'))
    for n,e in records(ble):
        if e.get('event')!='s5w_indication':continue
        t_ns=e.get('host_monotonic_ns');t=t_ns/1e9 if valid(t_ns) else None
        for packet in e.get('decoded') or []:
            if not isinstance(packet,dict):continue
            v=packet.get('bpm_candidate')
            if packet.get('crc_valid') and packet.get('nonzero') and valid(v) and v>0:
                refs.append(float(v))
                emit(ble,n,e,'reference_pulse_estimate',t,bpm=float(v),
                     device_ms=e.get('esp32_ms'),raw_hex=e.get('raw_hex'),
                     crc_valid=True,spo2_candidate=packet.get('spo2_pct_candidate'))
    for n,e in records(pairs):
        if e.get('event')!='comparison_candidate':continue
        key=(e.get('kinect_region'),e.get('method'))
        diff=e.get('bpm_difference_vs_window_mean')
        if valid(diff):mae[key].append(abs(float(diff)))
        emit(pairs,n,e,'window_comparison',
             e['kinect_window_end_monotonic_ns']/1e9 if valid(e.get('kinect_window_end_monotonic_ns')) else None,
             region=key[0],method=key[1],kinect_bpm=e.get('kinect_bpm_candidate'),
             vibeat_window_mean_bpm=e.get('vibeat_window_mean_bpm'),
             difference_bpm=diff,reference_samples=e.get('vibeat_window_samples'))
    frequency_review=detect_frequency_switches(raw[0],pairs,min_jump_bpm=min_jump_bpm,
        harmonic_ratio_tolerance=harmonic_ratio_tolerance,max_reference_change_bpm=max_reference_change_bpm)
    lines=['KINECTTRACE | PULSETRACE RESEARCH EXAMINATION','='*54,
           f'Session: {folder.name}','', 'PULSE COMPARISON',
           f"  Vibeat median: {statistics.median(refs):.1f} BPM ({len(refs)} valid packets)" if refs else '  Vibeat: no verified packets',
           '  ROI / method                    Kinect BPM   Windows   Paired MAE']
    for k,values in sorted(bpm.items(),key=lambda kv:(kv[0]!=('forehead','baseline_green'),kv[0])):
        errors=mae.get(k)
        lines.append(f"  {(str(k[0])+'/'+str(k[1])):<31} {statistics.median(values):10.1f} {len(values):9d}   {statistics.mean(errors):6.2f}" if errors else
                     f"  {(str(k[0])+'/'+str(k[1])):<31} {statistics.median(values):10.1f} {len(values):9d}       —")
    lines+=['','RGB REGIONS | NATIVE 1920×1080']
    for region,info in sorted(roi_latest.items()):
        x,y,w,h=info['roi_xywh']
        lines.append(f'  {region}: x={x} y={y} w={w} h={h} center=({x+w/2:.1f},{y+h/2:.1f}) px')
        lines.append(f"    RGB mean: {info.get('rgb_mean')} valid pixels: {info.get('valid_pixels')}")
    lines+=['','DEPTH | NATIVE 512×424']
    if depths:
        z=statistics.median(depths)
        lines.append(f'  Center-field median: {z:.3f} m / {z*3.280839895:.2f} ft ({len(depths)} observations)')
    else: lines.append('  Center-field: no measurements recorded')
    lines.append('  Center-field depth is NOT verified person/face distance.')
    lines+=['','EVIDENCE INTEGRITY',
            f"  Timestamp regressions: {counts['timestamp_regressions']}",
            f'  Normalized observations: {len(normalized)}',
            f'  Preserved source files: {len(inputs)}',
            '  Original input files: read-only', '',
            'FINDINGS',
            '  OBSERVED: Kinect pulse estimates and Vibeat reference packets remain distinct.',
            '  CALCULATED: Medians and paired-window MAE are derived from preserved candidates.',
            '  INFERENCE: No physiological cause or accuracy claim established.',
            '']
    lines.append(frequency_findings_text(frequency_review))
    dest=Path(output) if output else folder/'kinecttrace_pulsetrace_v2'
    dest.mkdir(parents=True,exist_ok=True)
    # Fail if output exists: don't silently overwrite evidence from a prior analysis.
    for name in ('normalized_observations.jsonl','pulse_trace_report.txt','pulse_trace_manifest.json','frequency_review.json'):
        if (dest/name).exists():raise FileExistsError(f'Refusing to overwrite prior output: {dest/name}')
    (dest/'frequency_review.json').write_text(json.dumps(frequency_review,indent=2,allow_nan=False)+'\n')
    normalized_path=dest/'normalized_observations.jsonl'
    with normalized_path.open('x',encoding='utf-8') as f:
        for row in normalized:f.write(json.dumps(row,separators=(',',':'),allow_nan=False)+'\n')
    (dest/'pulse_trace_report.txt').write_text('\n'.join(lines),encoding='utf-8')
    (dest/'pulse_trace_manifest.json').write_text(json.dumps({'schema':SCHEMA,
        'source_files':inputs,'normalized_sha256':digest(normalized_path),
        'observation_counts':dict(counts),'frequency_review_sha256':digest(dest/'frequency_review.json'), 'source_folder':str(folder)},indent=2)+'\n')
    return '\n'.join(lines)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('run',type=Path,help='Preserved synchronized run folder')
    p.add_argument('--output',type=Path)
    p.add_argument('--min-jump-bpm',type=float,default=20.0)
    p.add_argument('--harmonic-ratio-tolerance',type=float,default=0.12)
    p.add_argument('--max-reference-change-bpm',type=float,default=5.0)
    a=p.parse_args()
    print(analyze(a.run,a.output,min_jump_bpm=a.min_jump_bpm,
        harmonic_ratio_tolerance=a.harmonic_ratio_tolerance,
        max_reference_change_bpm=a.max_reference_change_bpm))
if __name__=='__main__':main()
