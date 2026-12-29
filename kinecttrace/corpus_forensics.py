"""Evidence-first, reference-blind-feature pulse corpus attribution.

API: examine_session(session) and examine_all(sessions). Original data are read-only.
Reference used solely for scoring; no inferred lighting, motion or USB cause.
"""
from __future__ import annotations
import bisect
import math
import statistics
from pathlib import Path


def _ok(v):
    return isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v)


def _rho(xs,ys):
    if len(xs)<4 or len(set(xs))<2 or len(set(ys))<2: return None
    def ranks(v):
        indices=sorted(range(len(v)),key=lambda i:v[i]); out=[0.]*len(v); i=0
        while i<len(v):
            j=i+1
            while j<len(v) and v[indices[j]]==v[indices[i]]:j+=1
            r=(i+j-1)/2+1
            for k in range(i,j):out[indices[k]]=r
            i=j
        return out
    a,b=ranks(xs),ranks(ys);ma=statistics.mean(a);mb=statistics.mean(b)
    denom=sum((v-ma)**2 for v in a)*sum((v-mb)**2 for v in b)
    return round(sum((v-ma)*(w-mb) for v,w in zip(a,b))/denom**.5,6) if denom>0 else None


def _samples(log):
    # Import the original Core parser, preserving its JSONL integrity checks.
    from .core_corpus import rows, CorpusError
    result=[]
    for lineno,e in rows(log):
        if e.get('event')!='roi_sample':continue
        region=(e.get('regions') or {}).get('forehead') or {}
        rgb=region.get('rgb_mean'); roi=region.get('roi_xywh')
        t=e.get('monotonic_s')
        if not (_ok(t) and isinstance(rgb,list) and len(rgb)==3 and all(_ok(v) for v in rgb)
                and isinstance(roi,list) and len(roi)==4 and all(_ok(v) for v in roi)):
            continue
        result.append((float(t),tuple(float(v) for v in rgb),tuple(float(v) for v in roi)))
    result.sort(key=lambda x:x[0])
    for a,b in zip(result,result[1:]):
        if b[0]<=a[0]: raise CorpusError(f'Duplicate or regressing ROI timestamps: {log}')
    return result


def _window_features(samples,ends,window_s=20.0):
    times=[e[0] for e in samples]
    output={}
    for end in ends:
        if not _ok(end):continue
        at=float(end)/1e9
        lo=bisect.bisect_left(times,at-window_s)
        hi=bisect.bisect_right(times,at)
        seg=samples[lo:hi]
        if len(seg)<2:continue
        tt=[x[0] for x in seg]
        rgb=[x[1] for x in seg]
        ctrx=[x[2][0]+x[2][2]/2 for x in seg]
        ctry=[x[2][1]+x[2][3]/2 for x in seg]
        bright=[.299*x[0]+.587*x[1]+.114*x[2] for x in rgb]
        gaps=[b-a for a,b in zip(tt,tt[1:])]
        output[end]={
            'sample_count':len(seg),
            'duration_s':round(tt[-1]-tt[0],5),
            'green_std':round(statistics.pstdev([x[1] for x in rgb]),6),
            'luma_std':round(statistics.pstdev(bright),6),
            'roi_center_x_range_px':round(max(ctrx)-min(ctrx),6),
            'roi_center_y_range_px':round(max(ctry)-min(ctry),6),
            'maximum_interarrival_ms':round(1000*max(gaps),5),
            'median_interarrival_ms':round(1000*statistics.median(gaps),5),
        }
    return output


def examine_session(session):
    """Measured session-level and window-level feature alignment for GREEN only."""
    windows=session.get('forehead_green_windows') or []
    logs=[x['path'] for x in session.get('kinect_logs') or []]
    if not windows or len(logs)!=1:
        return {'status':'NOT_ASSESSABLE','reason':'Requires one optical log and paired GREEN windows','paired_windows':0}
    source=Path(logs[0]); roi_samples=_samples(source)
    if not roi_samples:
        return {'status':'NOT_ASSESSABLE','reason':'No valid forehead ROI samples in source','paired_windows':0}
    end_times={w.get('window_end_monotonic_ns') for w in windows if _ok(w.get('window_end_monotonic_ns'))}
    feature_map=_window_features(roi_samples,end_times)
    pair=[]
    for w in windows:
        feats=feature_map.get(w.get('window_end_monotonic_ns'))
        if feats is None:continue
        pair.append({'source_comparison_line':w['line'],'absolute_error_bpm':w['absolute_error_bpm'],
                     'estimated_bpm':w['estimated_bpm'],'reference_bpm':w['reference_bpm'],
                     'window_end_monotonic_ns':w['window_end_monotonic_ns'],**feats})
    if not pair:
        return {'status':'NOT_ASSESSABLE','reason':'Unmatched source clock domains','paired_windows':0,
                'source_optical_samples':len(roi_samples)}
    metrics=('green_std','luma_std','roi_center_x_range_px','roi_center_y_range_px',
             'maximum_interarrival_ms','median_interarrival_ms','sample_count')
    relations={k:{'spearman_rho':_rho([x[k] for x in pair],[x['absolute_error_bpm'] for x in pair]),
                  'paired_windows':len(pair),'qualification':'DESCRIPTIVE_ONLY_OVERLAPPING_WINDOWS'} for k in metrics}
    return {'status':'MEASURED','paired_windows':len(pair),'green_windows_total':len(windows),
            'source_optical_samples':len(roi_samples),
            'median_green_std':round(statistics.median(x['green_std'] for x in pair),6),
            'median_luma_std':round(statistics.median(x['luma_std'] for x in pair),6),
            'median_roi_x_range_px':round(statistics.median(x['roi_center_x_range_px'] for x in pair),6),
            'median_max_interarrival_ms':round(statistics.median(x['maximum_interarrival_ms'] for x in pair),6),
            'associations':relations,'windows':pair,
            'evidence':{'kinect_log':str(source),
                'comparison_lines':[x['source_comparison_line'] for x in pair]},
            'limitations':['Temporal optical means are not full-frame pixel motion or skin segmentation.',
               'RGB luma proxy is not lux; ROI displacement is not physical motion.',
               'Overlapping windows are dependent; correlations are not causal significance tests.']}


def examine_all(sessions):
    """Analyze all scored sessions; non-scored sessions remain explicitly unassessable."""
    scored=[]
    for s in sessions:
        f=examine_session(s)
        s['optical_forensics']=f
        green=next((m for m in s.get('method_results',[]) if m['region']=='forehead' and m['method']=='baseline_green' and m['window_mae_bpm'] is not None),None)
        if green and f['status']=='MEASURED':
            scored.append({'recording':s['name'],'mae_bpm':green['window_mae_bpm'],
                'paired_windows':f['paired_windows'],
                'median_green_std':f['median_green_std'],
                'median_luma_std':f['median_luma_std'],
                'median_roi_x_range_px':f['median_roi_x_range_px'],
                'median_max_interarrival_ms':f['median_max_interarrival_ms']})
    metric_names=['median_green_std','median_luma_std','median_roi_x_range_px','median_max_interarrival_ms']
    associations={k:{'spearman_across_sessions':_rho([s[k] for s in scored],[s['mae_bpm'] for s in scored]),
                     'sessions':len(scored),'interpretation':'DESCRIPTIVE_NO_CAUSAL_ATTRIBUTION'} for k in metric_names}
    ordered=sorted(scored,key=lambda s:s['mae_bpm'])
    n=len(ordered)//4
    return {'status':'MEASURED' if scored else 'INSUFFICIENT_EVIDENCE',
            'scored_sessions':len([s for s in sessions if any(m['region']=='forehead' and m['method']=='baseline_green' and m['window_mae_bpm'] is not None for m in s.get('method_results',[]))]),
            'feature_aligned_sessions':len(scored),
            'unassessable_scored_sessions':[s['name'] for s in sessions if s['optical_forensics']['status']!='MEASURED' and any(m['region']=='forehead' and m['method']=='baseline_green' and m['window_mae_bpm'] is not None for m in s.get('method_results',[]))],
            'ranked_feature_sessions':ordered,
            'lowest_error_quartile':ordered[:n] if n else [],
            'highest_error_quartile':ordered[-n:] if n else [],
            'correlations':associations,
            'interpretation':'RELATIONSHIP_DESCRIPTIVE_ONLY',
            'method':'Measured 20-second optical windows are aligned to archived host monotonic end timestamps; rank correlations computed across sessions without fitting thresholds.'}
