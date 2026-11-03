#!/usr/bin/env python3
"""Forensic audit of an existing Kinect v2 knee 3D trajectory (no capture/replay).

Rep candidates are explicitly marked exploratory; do not interpret surface
landmark angles as validated anatomical joint angles. Original files untouched.
"""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from datetime import datetime, timezone

import numpy as np
from scipy.signal import find_peaks, savgol_filter

SIDES = ('left', 'right')

def digest(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for part in iter(lambda: f.read(1 << 20), b''):
            h.update(part)
    return h.hexdigest()

def num(s):
    try:
        v = float(s)
        return v if math.isfinite(v) else math.nan
    except (ValueError, TypeError):
        return math.nan

def read_trace(path):
    with path.open(newline='') as f:
        rows=list(csv.DictReader(f))
    if not rows: raise ValueError('Empty trajectory CSV')
    need=('pair_index','arrival_s','color_sequence',
          'left_knee_flexion_3d_deg','right_knee_flexion_3d_deg')
    if not all(k in rows[0] for k in need):
        raise ValueError('Trajectory CSV missing required columns')
    t=np.array([num(r['arrival_s']) for r in rows],float)
    ix=np.array([int(r['pair_index']) for r in rows],int)
    seq=np.array([int(r['color_sequence']) for r in rows],int)
    a=np.array([[num(r[f'{s}_knee_flexion_3d_deg']) for s in SIDES] for r in rows])
    if not (np.all(np.isfinite(t)) and np.all(np.diff(t)>0)):
        raise ValueError('arrival_s timestamps must be strictly increasing and finite')
    if not (np.array_equal(ix,np.arange(len(ix))) and np.all(np.diff(seq)>0)):
        raise ValueError('Pair indices or sequence numbers are not monotonically consistent')
    return rows,t,ix,seq,a

def smooth_bounded(t, a, seconds):
    """Break at missing data / temporal gaps. No smoothing across missing samples."""
    medstep=float(np.median(np.diff(t))) if len(t)>1 else 1/30
    if seconds<=0:return a.copy(), 1
    window=max(3,int(round(seconds/medstep)))
    if window%2==0:window+=1
    good=np.isfinite(a)
    result=np.full(len(a),np.nan)
    brk=np.flatnonzero(np.diff(t)>max(2.5*medstep,0.15))
    starts=np.r_[0,brk+1];ends=np.r_[brk+1,len(t)]
    for beg,end in zip(starts,ends):
        i=beg
        while i<end:
            if not good[i]:i+=1;continue
            j=i+1
            while j<end and good[j]:j+=1
            seg=a[i:j];w=min(window,len(seg) if len(seg)%2 else len(seg)-1)
            if w>=5:
                result[i:j]=savgol_filter(seg,w,2,mode='interp')
            elif w>=3:
                result[i:j]=np.convolve(np.pad(seg,(1,1),mode='edge'),np.ones(3)/3,mode='valid')
            else:result[i:j]=seg
            i=j
    return result,window

def summary_values(x):
    v=x[np.isfinite(x)]
    if not len(v):return {'count':0}
    return {'count':int(len(v)),'min':float(np.min(v)),'median':float(np.median(v)),
            'max':float(np.max(v)),'p95':float(np.percentile(v,95))}

def peak_candidates(t, curve, expected, separation_s):
    # Peak selection uses an explicit user-observed repetition count, NOT a classifier.
    good=np.isfinite(curve)
    if good.sum()<3:return [],[]
    step=float(np.median(np.diff(t)))
    spacing=max(1,int(round(separation_s/step)))
    cleaned=np.where(good,curve,-1e6)
    peaks,props=find_peaks(cleaned,distance=spacing,prominence=0)
    candidates=[]
    for k,i in enumerate(peaks):
        if not good[i]:continue
        if i<=0 or i>=len(t)-1:continue
        # Never count a peak whose immediate data neighborhood is missing.
        if not (good[i-1] and good[i+1]):continue
        candidates.append({'i':int(i),'t':float(t[i]),'prominence_deg':float(props['prominences'][k]),
                           'value_deg':float(curve[i])})
    selected=sorted(sorted(candidates,key=lambda p:(-p['prominence_deg'],-p['value_deg']))[:expected],
                    key=lambda p:p['i'])
    return candidates,selected

def borders(t,curve,selected):
    """Find troughs before, between, after peaks; retain as provisional boundaries."""
    if not selected:return []
    bounds=[]
    peaks=[p['i'] for p in selected]
    for left,right in zip(peaks,peaks[1:]):
        segment=curve[left:right+1]
        choices=np.flatnonzero(np.isfinite(segment))
        mid=left+int(choices[np.argmin(segment[choices])]) if len(choices) else (left+right)//2
        bounds.append(mid)
    prefix=curve[:peaks[0]+1];valid=np.flatnonzero(np.isfinite(prefix))
    start=int(valid[np.argmin(prefix[valid])]) if len(valid) else 0
    suffix=curve[peaks[-1]:];valid=np.flatnonzero(np.isfinite(suffix))
    end=peaks[-1]+int(valid[np.argmin(suffix[valid])]) if len(valid) else len(curve)-1
    return [start,*bounds,end]

def analyze(trace,report,out,expected,smoothing_s,separation_s,plateau_s):
    rows,t,ix,seq,angles=read_trace(trace)
    n=len(t)
    valid=np.isfinite(angles)
    medianflex=np.array([np.median(row[np.isfinite(row)]) if np.any(np.isfinite(row)) else np.nan
                         for row in angles])
    smoothed,window=smooth_bounded(t,medianflex,smoothing_s)
    candidate_peaks,selected=peak_candidates(t,smoothed,expected,separation_s)
    bounds=borders(t,smoothed,selected)
    dt=np.diff(t); meddt=float(np.median(dt)); gapmask=(dt>max(meddt*2.5,0.15))
    seq_missing=np.maximum(0,np.diff(seq)-1)
    pairing=np.array([num(r.get('pairing_delta_ms')) for r in rows])
    match={s:np.array([num(r.get(f'{s}_max_rgb_match_distance_px')) for r in rows]) for s in SIDES}
    stats={'recording_time_span_s':float(t[-1]-t[0]),
           'pair_count':n,'pairing_delta_ms':summary_values(pairing),
           'sequence_missing_positions_total':int(np.sum(seq_missing)),
           'host_arrival_interval_s':summary_values(dt),
           'large_arrival_gaps':[{'after_pair':int(ix[k]),'before_pair':int(ix[k+1]),
                                  'dt_s':float(dt[k]),'missing_sequence_positions':int(seq_missing[k])}
                                 for k in np.flatnonzero(gapmask)],
           'sides':{}}
    for j,s in enumerate(SIDES):
        v=angles[:,j]
        rawmax=int(np.nanargmax(v)) if np.isfinite(v).any() else None
        delta=np.diff(v)
        continuity=(np.diff(seq)==1)&(~gapmask)&np.isfinite(delta)&np.isfinite(v[:-1])&np.isfinite(v[1:])
        stats['sides'][s]={'coverage_count':int(np.isfinite(v).sum()),
            'coverage_pct':100*float(np.isfinite(v).mean()),
            'global_raw_flexion_deg':summary_values(v),
            'global_raw_max_source':({'pair_index':int(ix[rawmax]),'arrival_s':float(t[rawmax]),
                                      'sequence':int(seq[rawmax])} if rawmax is not None else None),
            'consecutive_absolute_angle_step_deg':summary_values(np.abs(delta[continuity])),
            'rgb_surface_match_distance_px':summary_values(match[s])}
    repetitions=[]
    for k,p in enumerate(selected):
        pk=p['i'];start=bounds[k];end=bounds[k+1]
        sl=slice(start,end+1)
        rec={'repetition_candidate':k+1,'start_pair':int(ix[start]),'peak_pair':int(ix[pk]),
             'end_pair':int(ix[end]),'start_arrival_s':float(t[start]),
             'peak_arrival_s':float(t[pk]),'end_arrival_s':float(t[end]),
             'duration_s':float(t[end]-t[start]),
             'descent_to_flexion_peak_s':float(t[pk]-t[start]),
             'extension_from_peak_s':float(t[end]-t[pk]),
             'bilateral_smooth_peak_deg':p['value_deg'],
             'bilateral_smooth_peak_prominence_deg':p['prominence_deg'],
             'missing_sequence_positions_within':int(np.sum(seq_missing[start:end])),
             'large_arrival_gaps_within':int(np.sum(gapmask[start:end])),
             'sides':{}}
        if not (start<pk<end):rec['boundary_warning']='Boundary coincides with peak; manual review required'
        for j,s in enumerate(SIDES):
            v=angles[sl,j]; good=np.flatnonzero(np.isfinite(v))
            if not len(good):
                rec['sides'][s]={'valid_measurements':0};continue
            rawlocal=int(good[np.argmax(v[good])]);rawglobal=start+rawlocal
            plateau=(np.abs(t[sl]-t[pk])<=plateau_s)&np.isfinite(v)
            plateau_vals=v[plateau]
            rec['sides'][s]={
                'valid_measurements':int(len(good)),
                'coverage_pct':100*len(good)/len(v),
                'raw_max_flexion_deg':float(v[rawlocal]),
                'raw_max_pair':int(ix[rawglobal]),
                'raw_max_arrival_s':float(t[rawglobal]),
                'flexion_at_bilateral_peak_deg':float(angles[pk,j]) if np.isfinite(angles[pk,j]) else None,
                'peak_window_median_deg':float(np.median(plateau_vals)) if len(plateau_vals) else None,
                'peak_window_count':int(len(plateau_vals)),
                'regional_p95_flexion_deg':float(np.percentile(v[good],95)),
                'surface_match_distance_px':summary_values(match[s][sl])}
        l=rec['sides'].get('left',{}).get('peak_window_median_deg')
        r=rec['sides'].get('right',{}).get('peak_window_median_deg')
        rec['left_minus_right_peak_window_median_deg']=(l-r if l is not None and r is not None else None)
        repetitions.append(rec)
    source={'trajectory_path':str(trace.resolve()),'trajectory_sha256':digest(trace)}
    if report.is_file():
        metadata=json.loads(report.read_text())
        source['previous_report_path']=str(report.resolve());source['previous_report_sha256']=digest(report)
        source['previous_report_status']=metadata.get('status')
        source['previous_report_native_xyz_sha256']=metadata.get('native_xyz_csv_sha256')
        if int(metadata.get('total_paired_frames',-1))!=n:
            raise ValueError('CSV pair count inconsistent with existing 3D report')
    conclusion=('CANDIDATE_COUNT_MATCHES_VISUAL_REFERENCE' if len(selected)==expected else
                'FEWER_CANDIDATES_THAN_VISUAL_REFERENCE')
    outcome={'analysis_status':'EXPLORATORY_REPETITION_LEVEL_FORENSIC_AUDIT',
             'generated_utc':datetime.now(timezone.utc).isoformat(),
             'source_integrity':source,'sampling':'Host arrival offset, not exposure-synchronized time',
             'user_observed_repetitions':expected,
             'candidate_selection':'Largest peak prominences in smoothed bilateral median flexion with minimum temporal separation. Count is constrained by independently observed repetitions, not inferred.',
             'candidate_count':len(selected),'candidate_status':conclusion,
             'candidate_peak_pool_count':len(candidate_peaks),
             'configuration':{'smoothing_window_s':smoothing_s,'actual_odd_smoothing_samples':window,
                              'minimum_peak_separation_s':separation_s,
                              'peak_plateau_half_window_s':plateau_s,
                              'expected_repetitions_from_visual_observation':expected},
             'whole_recording':stats,'repetition_candidates':repetitions,
             'interpretation_limits':[
                 'Selected events and boundaries are provisional; verify against RGB movement frames before accepting individual repetition labels.',
                 'Global maxima and per-repetition raw maxima may be isolated surface-matching artifacts; compare plateau medians, peak times and continuity.',
                 'Camera depth XYZ is reconstructed from registered visible surfaces at estimated YOLO joints, not validated anatomical joint centers.',
                 'No anatomical reference or clinical accuracy/diagnosis. No forced fit or interpolation through missing measurements.',
                 'User-confirmed five squats is reference information, not an automatically proven Kinect rep count.',
                 'No audio in MP4; knee popping cannot be verified or attributed to a movement phase.'
             ]}
    out.mkdir(parents=True,exist_ok=True)
    path=out/'knee_forensic_report.json'
    path.write_text(json.dumps(outcome,indent=2,allow_nan=False)+'\n')
    with (out/'knee_repetition_candidates.csv').open('w',newline='') as f:
        cols=['rep','start_s','peak_s','end_s','duration_s','left_raw_max_deg','right_raw_max_deg',
              'left_peak_window_median_deg','right_peak_window_median_deg','peak_difference_deg',
              'missing_sequence_positions','large_arrival_gaps']
        writer=csv.DictWriter(f,fieldnames=cols);writer.writeheader()
        for r in repetitions:
            l=r['sides'].get('left',{});rr=r['sides'].get('right',{})
            writer.writerow(dict(zip(cols,[r['repetition_candidate'],r['start_arrival_s'],r['peak_arrival_s'],r['end_arrival_s'],r['duration_s'],
                                            l.get('raw_max_flexion_deg'),rr.get('raw_max_flexion_deg'),
                                            l.get('peak_window_median_deg'),rr.get('peak_window_median_deg'),
                                            r.get('left_minus_right_peak_window_median_deg'),
                                            r['missing_sequence_positions_within'],r['large_arrival_gaps_within']])))
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        fig,ax=plt.subplots(figsize=(13,5))
        for j,s in enumerate(SIDES):ax.plot(t,angles[:,j],label=f'{s} raw 3D flexion',lw=.65,alpha=.6)
        ax.plot(t,smoothed,label='bilateral smoothed (event selection only)',color='black',lw=1.5)
        for k,p in enumerate(selected):
            ax.axvline(p['t'],ls=':',lw=1,alpha=.6)
            ax.text(p['t'],p['value_deg'],f'  {k+1}',fontsize=10)
        ax.set(xlabel='Recording host arrival offset (s)',ylabel='Exploratory 3D flexion (degrees)',
               title='Kinect v2 five-squat 3D trajectory — provisional repetition events')
        ax.legend();ax.grid(alpha=.2);fig.tight_layout()
        fig.savefig(out/'knee_forensic_trajectory.png',dpi=140);plt.close(fig)
    except ImportError:print('Matplotlib missing; plot omitted')
    print('=== 3D FORENSIC REPETITION AUDIT ===')
    print('Pairs:',n,'Candidates:',len(selected),'out of visually observed',expected)
    for r in repetitions:
        l=r['sides'].get('left',{});rr=r['sides'].get('right',{})
        print(f"REP {r['repetition_candidate']} candidate: peak @ {r['peak_arrival_s']:.2f}s | "
              f"L raw max {l.get('raw_max_flexion_deg')} | R raw max {rr.get('raw_max_flexion_deg')} | "
              f"L/R peak-window medians {l.get('peak_window_median_deg')} / {rr.get('peak_window_median_deg')}")
    print('REPORT:',path)
    print('CANDIDATES:',out/'knee_repetition_candidates.csv')
    print('PLOT:',out/'knee_forensic_trajectory.png')
    print('STATUS: Provisional motion segmentation; independent anatomical validation NOT ESTABLISHED')
    return outcome

def self_test():
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as d:
        d=Path(d);path=d/'knee_3d_trajectory.csv'
        t=np.arange(900)/30
        # Five known flexion cycles; deterministic and intentionally simple.
        centers=[2,6,10,14,18]
        signal=sum(100*np.exp(-.5*((t-c)/.65)**2) for c in centers)
        with path.open('w',newline='') as f:
            names=['pair_index','arrival_s','color_sequence','pairing_delta_ms',
                   'left_knee_flexion_3d_deg','right_knee_flexion_3d_deg']
            w=csv.DictWriter(f,fieldnames=names);w.writeheader()
            for i in range(len(t)):
                w.writerow(dict(zip(names,[i,float(t[i]),i,-10.875,10+signal[i],12+.98*signal[i]])))
        result=analyze(path,d/'does_not_exist.json',d/'output',5,.2,1.0,.15)
        peaks=[r['peak_arrival_s'] for r in result['repetition_candidates']]
        assert len(peaks)==5,(peaks,result['candidate_count'])
        assert all(abs(x-y)<.2 for x,y in zip(peaks,centers)),peaks
        assert (d/'output/knee_forensic_report.json').exists()
    print('SELF-TEST PASS: synthetic five-peak segmentation, CSV output and report generation')

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--self-test',action='store_true')
    ap.add_argument('--trajectory',type=Path,
                    default=Path.home()/'kinect_v2/results/biomechanics/knee_front_voice/3d/knee_3d_trajectory.csv')
    ap.add_argument('--report',type=Path,
                    default=Path.home()/'kinect_v2/results/biomechanics/knee_front_voice/3d/report_3d.json')
    ap.add_argument('--output',type=Path,
                    default=Path.home()/'kinect_v2/results/biomechanics/knee_front_voice/3d/forensic')
    ap.add_argument('--observed-reps',type=int,default=5)
    ap.add_argument('--smoothing-seconds',type=float,default=.2)
    ap.add_argument('--min-peak-separation-seconds',type=float,default=1.0)
    ap.add_argument('--peak-window-half-seconds',type=float,default=.15)
    args=ap.parse_args()
    if args.self_test:self_test();return
    if args.observed_reps<1 or not(0<=args.smoothing_seconds<=2 and args.min_peak_separation_seconds>0
                                   and 0<=args.peak_window_half_seconds<=1):ap.error('Invalid configuration')
    analyze(args.trajectory,args.report,args.output,args.observed_reps,args.smoothing_seconds,
            args.min_peak_separation_seconds,args.peak_window_half_seconds)

if __name__=='__main__':main()
