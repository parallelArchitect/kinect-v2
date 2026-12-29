#!/usr/bin/env python3
"""PulseTrace: deterministic, read-only forensic reconciliation of synchronized sessions.

Consumes existing V7 Kinect JSONL, ESP32/Vibeat comparisons, and independently
hashed archival RGB frames. Never corrects BPM or alters source evidence.
Generated reports are new, fail-closed, and independent of frozen V7.
"""
from __future__ import annotations
import argparse
from bisect import bisect_left
from collections import Counter
from itertools import combinations
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import statistics
import sys

import numpy as np
import kinecttrace_native_rgb_compat as native_rgb  # KINECTTRACE_NATIVE_RGB_COMPAT_V1

FRAME_BYTES = 1920 * 1080 * 4
DEFAULT_RUNS = ("joint_20261125T063151Z", "joint_20261125T063745Z")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def hashfile(path):
    digest = sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def objects(path):
    with Path(path).open(encoding="utf8") as stream:
        for line_no, line in enumerate(stream, 1):
            if line.strip():
                item = json.loads(line)
                require(isinstance(item, dict), f"Invalid event object: {path}:{line_no}")
                yield item


def median(numbers):
    return round(float(statistics.median(numbers)), 5) if numbers else None


def finite(value):
    return isinstance(value, (int, float)) and math.isfinite(value)


def associate(samples, end_time, width=20.0):
    # The monitor uses a trailing optical analysis window; never infer exposure time.
    start = end_time - width
    return [s for s in samples if start <= s["monotonic_s"] <= end_time]


def temporal_metrics(samples):
    if len(samples) < 2:
        return {"samples": len(samples), "status": "INSUFFICIENT_SAMPLES"}
    times = np.array([s["monotonic_s"] for s in samples], dtype=np.float64)
    rgb = np.array([s["rgb_mean"] for s in samples], dtype=np.float64)
    luma = rgb @ np.array([0.299, 0.587, 0.114])
    deltas = np.diff(times)
    require(bool(np.all(deltas > 0)), "ROI timestamps repeated or reversed")
    # No tunable thresholds; these are observations only, not a pass/fail heuristic.
    return {
        "samples": len(samples),
        "duration_s": round(float(times[-1] - times[0]), 4),
        "luma_mean": round(float(luma.mean()), 5),
        "luma_std": round(float(luma.std()), 5),
        "luma_range": round(float(np.ptp(luma)), 5),
        "luma_first_last_delta": round(float(luma[-1] - luma[0]), 5),
        "green_mean": round(float(rgb[:, 1].mean()), 5),
        "green_std": round(float(rgb[:, 1].std()), 5),
        "green_range": round(float(np.ptp(rgb[:, 1])), 5),
        "sample_interval_median_ms": round(float(np.median(deltas) * 1000), 5),
        "sample_interval_max_ms": round(float(deltas.max() * 1000), 5),
        "roi_center_range_px": [
            round(float(np.ptp([s["roi"][0] + s["roi"][2]/2 for s in samples])), 4),
            round(float(np.ptp([s["roi"][1] + s["roi"][3]/2 for s in samples])), 4)
        ],
        "status": "MEASURED"
    }


def frame_index(run):
    rgb = run / "kinect/rgb_evidence"
    if native_rgb.is_native(rgb):
        return native_rgb.frame_index(run)
    m = json.loads((rgb / "manifest.json").read_text())
    index = rgb / "frames.ndjson"
    raw = rgb / "color_bgra.frames"
    require(m.get("status") == "COMPLETE" and m.get("failed_writes") == 0,
            f"RGB acquisition not complete: {run.name}")
    require(m.get("bytes_per_frame") == FRAME_BYTES, "RGB archival frame format differs")
    require(hashfile(index) == m.get("index_sha256"), "Frame index SHA256 differs")
    entries = list(objects(index))
    require(len(entries) == m["frames"] > 0, "RGB frame index count mismatch")
    require(raw.stat().st_size == len(entries)*FRAME_BYTES, "RGB archive size mismatch")
    for i, e in enumerate(entries):
        require(e["index"] == i and e["byte_offset"] == i*FRAME_BYTES and
                e["bytes"] == FRAME_BYTES, f"RGB archive index offset mismatch at {i}")
    times = [int(e["capture_return_monotonic_ns"]) for e in entries]
    require(all(b > a for a,b in zip(times, times[1:])), "RGB timestamp ordering invalid")
    return rgb, entries, times


def closest_frame(times, target_ns):
    i = bisect_left(times, target_ns)
    return min((j for j in (i - 1, i) if 0 <= j < len(times)),
               key=lambda j: abs(times[j] - target_ns))


def inspect_frame(raw, entry, roi):
    x,y,w,h = map(int, roi)
    require(w > 0 and h > 0 and 0 <= x < 1920 and 0 <= y < 1080 and
            x+w <= 1920 and y+h <= 1080, "Invalid source forehead ROI")
    with raw.open("rb") as stream:
        stream.seek(int(entry["byte_offset"]))
        b = stream.read(FRAME_BYTES)
    require(len(b) == FRAME_BYTES, "Archived frame short read")
    require(sha256(b).hexdigest() == entry["sha256_bgra"],
            f"Archived frame SHA mismatch: {entry['index']}")
    arr = np.frombuffer(b, dtype=np.uint8).reshape(1080,1920,4)
    # Stored source is BGRX/BGRA: luma on stored encoded color, not lux.
    bgr = arr[:,:,:3].astype(np.float64)
    luminance = bgr @ np.array([0.114,0.587,0.299])
    patch = luminance[y:y+h,x:x+w]
    channel_patch = arr[y:y+h,x:x+w,:3]
    return {
        "frame_index":int(entry["index"]),"color_seq":int(entry["color_seq"]),
        "source_sha256":entry["sha256_bgra"],
        "frame_to_window_end_s":None,
        "host_capture_return_monotonic_ns":int(entry["capture_return_monotonic_ns"]),
        "roi_xywh":[x,y,w,h],
        "whole_frame_luma_mean":round(float(luminance.mean()),5),
        "whole_frame_luma_std":round(float(luminance.std()),5),
        "whole_frame_dark_fraction_0":round(float(np.mean(luminance==0)),8),
        "whole_frame_bright_fraction_255":round(float(np.mean(luminance==255)),8),
        "forehead_luma_mean":round(float(patch.mean()),5),
        "forehead_luma_std":round(float(patch.std()),5),
        "forehead_channel_zero_fraction":round(float(np.mean(channel_patch==0)),8),
        "forehead_channel_255_fraction":round(float(np.mean(channel_patch==255)),8),
        "status":"FRAME_SHA256_VERIFIED"
    }


def sample_for_frame(samples, seq, time_s):
    matched = [s for s in samples if s["color_seq"]==seq]
    if matched:
        return matched[-1], "EXACT_COLOR_SEQUENCE"
    return min(samples,key=lambda s:abs(s["monotonic_s"]-time_s)), "NEAREST_HOST_TIME_NOT_EXACT_SEQUENCE"


def load_run(run):
    logs=list((run/"kinect").glob("heart_rgb_*.jsonl"))
    require(len(logs)==1, f"Expected one Kinect JSONL: {run.name}")
    events=list(objects(logs[0]))
    counts=Counter(e.get("event") for e in events)
    require(counts["session_end"] == 1, "Missing/repeated session_end")
    samples=[]
    for e in events:
        if e.get("event") != "roi_sample":continue
        roi=(e.get("regions") or {}).get("forehead") or {}
        color=roi.get("rgb_mean")
        xywh=roi.get("roi_xywh")
        if not (isinstance(color,list) and len(color)==3 and all(finite(v) for v in color)
                and isinstance(xywh,list) and len(xywh)==4):continue
        samples.append({"monotonic_s":float(e["monotonic_s"]),
                        "color_seq":int(e["color_seq"]),"rgb_mean":color,"roi":xywh})
    require(len(samples)>100,"Insufficient forehead samples")
    samples.sort(key=lambda s:s["monotonic_s"])
    comparisons=[e for e in objects(run/"comparison_candidates.jsonl")
                 if e.get("kinect_region")=="forehead" and e.get("method")=="baseline_green"
                 and finite(e.get("bpm_difference_vs_window_mean"))
                 and finite(e.get("kinect_window_end_monotonic_ns"))]
    require(len(comparisons)>0,"No paired GREEN measurement windows")
    original=json.loads((run/"manifest.json").read_text())
    require(original.get("kinect_exit_code")==0 and not original.get("serial_errors"),
            "Acquisition did not exit successfully")
    require(int(original.get("s5w_valid_packets_observed",0))>0,"No CRC valid Vibeat packets")
    rgb,entries,times=frame_index(run)
    ids={int(e["color_seq"]) for e in entries}
    require({s["color_seq"] for s in samples}.issubset(ids),
            "ROI samples have no matching archived RGB frame IDs")
    return logs[0],counts,samples,comparisons,rgb,entries,times


def analyze_run(run, output, *, glasses=None):
    log, counts,samples,windows,rgb,entries,times=load_run(run)
    raw=native_rgb.raw_path(rgb)
    per=[]
    for ordinal,c in enumerate(windows,1):
        end_ns=int(c["kinect_window_end_monotonic_ns"])
        end_s=end_ns/1e9
        series=associate(samples,end_s,20)
        require(series, f"No foreground samples within GREEN window {ordinal}")
        indices=[]
        seq_lookup={int(e["color_seq"]):i for i,e in enumerate(entries)}
        for sample in series:
            indices.append(seq_lookup[sample["color_seq"]])
        interval=[(times[j]-times[i])/1e6 for i,j in zip(indices,indices[1:])]
        time_metrics=temporal_metrics(series)
        time_metrics["archived_delivered_frame_gap_count"]=sum((j-i)!=1 for i,j in zip(indices,indices[1:]))
        time_metrics["archive_interval_max_ms"]=round(max(interval),4) if interval else None
        per.append({"window":ordinal,"kinect_bpm":c.get("kinect_bpm_candidate"),
            "vibeat_window_mean_bpm":c.get("vibeat_window_mean_bpm"),
            "delta_bpm":round(float(c["bpm_difference_vs_window_mean"]),5),
            "abs_error_bpm":round(abs(float(c["bpm_difference_vs_window_mean"])),5),
            "source_window_end_monotonic_ns":end_ns,
            "source_comparison_ordinal":ordinal,
            "temporal_forehead":time_metrics,
            "source_frame_seq_first_last":[series[0]["color_seq"],series[-1]["color_seq"]]})
    worst=max(per,key=lambda e:e["abs_error_bpm"])
    best=min(per,key=lambda e:e["abs_error_bpm"])
    selected={}
    for label,item in (("worst",worst),("best",best)):
        target=item["source_window_end_monotonic_ns"]
        idx=closest_frame(times,target)
        e=entries[idx]
        sample,method=sample_for_frame(samples,int(e["color_seq"]),int(e["capture_return_monotonic_ns"])/1e9)
        frame=inspect_frame(raw,e,sample["roi"])
        frame["frame_to_window_end_s"]=round((times[idx]-target)/1e9,6)
        frame["roi_attribution"]=method
        selected[label]={"window":item["window"],"frame":frame}
    # Preserve PulseTrace's independent spectral findings; never reclassify by
    # using the Vibeat reference as a fitted frequency threshold.
    review_path=run/"kinecttrace_pulsetrace_v2/frequency_review.json"
    frequency_review={"status":"NOT_PRESENT"}
    if review_path.is_file():
        prior=json.loads(review_path.read_text())
        findings=prior.get("findings",[])
        require(isinstance(findings,list),"Invalid existing PulseTrace findings")
        frequency_review={"status":"PRESERVED_EXISTING_PULSETRACE",
          "source_sha256":hashfile(review_path),
          "transition_count_reported":prior.get("transition_count"),
          "forehead_green_findings":[f for f in findings if
             f.get("region")=="forehead" and f.get("method")=="baseline_green"],
          "other_findings_count":sum(1 for f in findings if
             (f.get("region"),f.get("method"))!=("forehead","baseline_green")),
          "interpretation":"INDEPENDENT_SPECTRAL_INSTRUMENT_FINDINGS_NOT_CAUSAL_PROOF"}
    errors=[r["abs_error_bpm"] for r in per]
    lumas=[r["temporal_forehead"].get("luma_std") for r in per]
    motion=[r["temporal_forehead"].get("roi_center_range_px") for r in per]
    mean_error=sum(errors)/len(errors)
    result={
      "schema":"pulsetrace_evidence_reconciliation_v1",
      "run":run.name,"examiner_annotation":{"glasses":glasses,"source":"USER_REPORTED" if glasses is not None else "NOT_REPORTED"},
      "source_sha256":{"kinect":hashfile(log),"comparison":hashfile(run/"comparison_candidates.jsonl"),
          "rgb_frame_index":hashfile(rgb/"frames.ndjson"),"rgb_manifest":hashfile(rgb/"manifest.json")},
      "evidence":{"source_roi_samples":len(samples),"green_windows":len(windows),"archived_rgb_frames":len(entries),
          "rgb_frame_index_sha256":"PASS","selected_rgb_frame_sha256":"PASS",
          "full_rgb_bytewise_sha256":"PREVIOUSLY_ACCEPTED_NOT_RERUN_HERE",
          "temporal_boundary":"Host monotonic reception and optical window timestamps; sensor exposure timing not established"},
      "metrics":{"green_mae_bpm":round(mean_error,5),"green_median_absolute_error_bpm":median(errors),
          "maximum_absolute_error_bpm":round(max(errors),5),
          "window_forehead_luma_std_median":median([x for x in lumas if x is not None]),
          "window_roi_center_x_range_median_px":median([x[0] for x in motion if x]),
          "window_roi_center_y_range_median_px":median([x[1] for x in motion if x])},
      "selected_verified_frames":selected,
      "pulse_trace_spectral_review":frequency_review,
      "window_measurements":per,
      "findings":[
          {"code":"GREEN_REFERENCE_DISAGREEMENT","observation":"Per-window error measured against concurrently received reference",
           "worst_window":worst["window"],"worst_abs_error_bpm":worst["abs_error_bpm"],
           "interpretation":"ESTIMATOR_OUTPUT_DIFFERS_FROM_REFERENCE","cause":"NOT_ESTABLISHED"},
          {"code":"TEMPORAL_BRIGHTNESS_MEASURED","observation":"Forehead mean RGB per optical sample, not reconstructed frame pixels",
           "comparison":"See window_measurements and selected_verified_frames",
           "interpretation":"BRIGHTNESS_ASSOCIATION_REQUIRES_EXAMINER_REVIEW","cause":"NOT_ESTABLISHED"}
      ],"notes":["No Vibeat-conditioned retuning or estimator changes.",
         "Two frames are selected for source-pixel lighting measurements; complete-frame luma time-series is separate.",
         "Correlated observations do not establish optical, illumination, motion or harmonic causation."]}
    output.write_text(json.dumps(result,indent=2)+"\n")
    return result



# Quantitative, within-run attribution review. Overlapping windows are NOT
# independent observations; shifted controls are descriptive diagnostics.
def _rank(values):
    order=sorted(range(len(values)),key=lambda i:values[i])
    ranks=[0.0]*len(values)
    i=0
    while i<len(order):
        j=i+1
        while j<len(order) and values[order[j]]==values[order[i]]:
            j+=1
        mid=(i+j-1)/2+1
        for k in range(i,j):ranks[order[k]]=mid
        i=j
    return ranks


def _pearson(x,y):
    n=len(x)
    if n<3:return None
    ax=sum(x)/n;ay=sum(y)/n
    xx=sum((v-ax)**2 for v in x);yy=sum((v-ay)**2 for v in y)
    if xx<=1e-24 or yy<=1e-24:return None
    return sum((a-ax)*(b-ay) for a,b in zip(x,y))/(xx*yy)**.5


def _spearman(x,y):
    return _pearson(_rank(x),_rank(y)) if len(x)>=3 else None


def _round_or_none(value):
    return round(value,6) if value is not None and math.isfinite(value) else None


def _robust_association(rows,key):
    paired=[(float(r['abs_error_bpm']),float(r[key]),int(r['window']))
            for r in rows if finite(r.get(key)) and finite(r.get('abs_error_bpm'))]
    if len(paired)<5:
        return {'status':'INSUFFICIENT_PAIRED_WINDOWS','paired_windows':len(paired)}
    e=[p[0] for p in paired];v=[p[1] for p in paired]
    rho=_spearman(e,v)
    delta_rho=_spearman([e[i]-e[i-1] for i in range(1,len(e))],
                        [v[i]-v[i-1] for i in range(1,len(v))])
    med=statistics.median(v)
    low=[e[i] for i in range(len(e)) if v[i]<med]
    high=[e[i] for i in range(len(e)) if v[i]>med]
    # Circular shifts preserve each sequence's internal serial structure,
    # but cannot establish significance with shared drift/nonstationarity.
    shifts=[]
    for shift in range(1,len(v)):
        candidate=_spearman(e,v[shift:]+v[:shift])
        if candidate is not None:shifts.append(candidate)
    shift_fraction=(sum(abs(t)>=abs(rho)-1e-12 for t in shifts)/len(shifts)) if shifts and rho is not None else None
    return {'status':'DESCRIPTIVE_ASSOCIATION' if rho is not None else 'CONSTANT_OR_UNDEFINED',
            'paired_windows':len(paired),
            'spearman_abs_error_vs_metric':_round_or_none(rho),
            'spearman_first_differences':_round_or_none(delta_rho),
            'shift_control_fraction_abs_at_least_observed':_round_or_none(shift_fraction),
            'shift_control_count':len(shifts),
            'metric_median':_round_or_none(med),
            'abs_error_median_below_metric_median':_round_or_none(statistics.median(low)) if low else None,
            'abs_error_median_above_metric_median':_round_or_none(statistics.median(high)) if high else None,
            'below_count':len(low),'above_count':len(high),
            'constant_values':len(set(v))==1,
            'interpretation':'ASSOCIATION_ONLY_OVERLAPPING_WINDOWS_NOT_INDEPENDENT'}


def attribution(result):
    rows=[]
    for r in result['window_measurements']:
        temporal=r['temporal_forehead']
        centers=temporal.get('roi_center_range_px')
        row={'window':r['window'],'abs_error_bpm':r['abs_error_bpm'],
             'forehead_luma_std':temporal.get('luma_std'),
             'forehead_green_std':temporal.get('green_std'),
             'forehead_luma_range':temporal.get('luma_range'),
             'optical_interval_median_ms':temporal.get('sample_interval_median_ms'),
             'optical_interval_max_ms':temporal.get('sample_interval_max_ms'),
             'archived_interval_max_ms':temporal.get('archive_interval_max_ms'),
             'delivered_frame_gap_count':temporal.get('archived_delivered_frame_gap_count'),
             'roi_x_range_px':centers[0] if centers else None,
             'roi_y_range_px':centers[1] if centers else None,
             'samples':temporal.get('samples')}
        rows.append(row)
    fields=('forehead_luma_std','forehead_green_std','forehead_luma_range',
            'optical_interval_median_ms','optical_interval_max_ms',
            'archived_interval_max_ms','delivered_frame_gap_count',
            'roi_x_range_px','roi_y_range_px','samples')
    associations={k:_robust_association(rows,k) for k in fields}
    # Cross-run temporal correlation is intentionally not calculated: different
    # initial illumination, subject placement, and reference rates confound it.
    findings=[]
    for key,item in associations.items():
        rho=item.get('spearman_abs_error_vs_metric')
        delta=item.get('spearman_first_differences')
        if rho is None:
            classification='NOT_ASSESSABLE'
        elif delta is None:
            classification='ASSOCIATION_DESCRIPTIVE_ONLY'
        elif rho*delta<0:
            classification='DIRECTION_INCONSISTENT_BETWEEN_LEVELS_AND_CHANGES'
        else:
            classification='DIRECTION_CONSISTENT_NOT_CAUSAL'
        findings.append({'metric':key,'assessment':classification,
                         'evidence_windows':[r['window'] for r in rows if finite(r.get(key))],
                         'source':'window_measurements.temporal_forehead',
                         'reason':'Window overlap, shared trends and unmeasured confounders prevent causal attribution.'})
    review=result['pulse_trace_spectral_review']
    spectral={'source_status':review['status'],
              'green_transition_count':len(review.get('forehead_green_findings',[])) if review['status']=='PRESERVED_EXISTING_PULSETRACE' else None,
              'transition_findings':review.get('forehead_green_findings',[]),
              'competing_peak_reconstruction':'NOT_MEASURED_FROM_RAW_SPECTRA',
              'why':'Existing transition records are preserved; no unarchived spectrum values are inferred.'}
    return {'schema':'pulsetrace_quantitative_attribution_v2',
            'run':result['run'],'green_windows':len(rows),
            'source_hashes':result['source_sha256'],
            'metrics':associations,'per_window_inputs':rows,
            'spectral':spectral,'assessments':findings,
            'whole_image_temporal_luma':'NOT_AVAILABLE_IN_V1_WINDOW_MEASUREMENTS',
            'cause':'NOT_ESTABLISHED',
            'methodology':{'association':'Spearman rank coefficient, within run, without fitting thresholds',
                 'change_association':'Spearman of consecutive window differences',
                 'overlap_control':'All nonzero circular shifts as descriptive negative controls, not p-values',
                 'median_contrast':'Median absolute BPM error above versus below observed metric median',
                 'independence':'Consecutive 20-second optical windows overlap; coefficients are NOT independent-sample significance tests',
                 'timing':'Host receipt timestamps, not exposure time',
                 'blinding':'Reference BPM used to score error only, not to modify optical frequency estimate',
                 'source_integrity':'Read-only prior result plus separately verified original evidence'}}


def attribution_report(reports):
    lines=['PULSETRACE | QUANTITATIVE ANOMALY ATTRIBUTION V2',
           'DESCRIPTIVE ONLY | NO ESTIMATOR TUNING | NO CAUSAL CLAIMS',
           'Overlapping optical windows are dependent; circular shifts are not p-values.','']
    for a in reports:
        lines += ['RUN '+a['run']+f" | {a['green_windows']} GREEN windows",'']
        for key,item in a['metrics'].items():
            lines += [f"  {key}: rho={item.get('spearman_abs_error_vs_metric')} "
                      f"delta_rho={item.get('spearman_first_differences')} "
                      f"shift_fraction={item.get('shift_control_fraction_abs_at_least_observed')} "
                      f"pairs={item.get('paired_windows')}"]
        lines += [f"  Existing PulseTrace GREEN transitions: {a['spectral']['green_transition_count']}",
                  '  CAUSE: NOT_ESTABLISHED','']
    lines += ['Whole-frame time-series cannot be inferred from V1 per-window ROI summaries.',
              'No statistical independence or source-of-error attribution claimed.']
    return "\n".join(lines)+"\n"


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo",type=Path,default=Path.home()/"kinect_v2_research")
    p.add_argument("--run",action="append",help="Existing joint recording name; repeat to compare")
    p.add_argument("--output",type=Path,help="New derived-result folder; will not overwrite")
    p.add_argument("--self-test",action="store_true")
    args=p.parse_args(argv)
    if args.self_test:
        return self_test()
    repo=args.repo.expanduser().resolve()
    names=args.run or DEFAULT_RUNS
    out=(args.output or repo/"results/pulsetrace_quantitative_attribution_20261125").expanduser().resolve()
    require(not out.exists(),f"Output exists; original report preserved: {out}")
    out.mkdir(parents=True)
    summaries=[]
    quantitative=[]
    try:
        for name in names:
            run=(repo/"results/kinect_vibeat_sync"/name).resolve()
            require(run.is_dir() and run.parent == (repo/"results/kinect_vibeat_sync").resolve(),
                    f"Unrecognized recording: {name}")
            file=out/(name+".json")
            annotation=True if name=="joint_20261125T063745Z" else None
            print("RECONCILING",name,flush=True)
            result=analyze_run(run,file,glasses=annotation)
            summaries.append(result)
            a=attribution(result)
            (out/(name+"_attribution.json")).write_text(json.dumps(a,indent=2)+"\n")
            quantitative.append(a)
            print("  GREEN_MAE",result["metrics"]["green_mae_bpm"],
                  "WINDOWS",result["evidence"]["green_windows"],
                  "RGB_SELECTED_HASH=PASS",flush=True)
        if len(summaries)>1:
            a,b=summaries[:2]
            comparison={"run_a":a["run"],"run_b":b["run"],
               "green_mae_delta_b_minus_a":round(b["metrics"]["green_mae_bpm"]-a["metrics"]["green_mae_bpm"],5),
               "forehead_luma_std_median_a":a["metrics"]["window_forehead_luma_std_median"],
               "forehead_luma_std_median_b":b["metrics"]["window_forehead_luma_std_median"],
               "glasses_reported_in_run_b":b["examiner_annotation"]["glasses"],
               "causal_attribution":"NOT_ESTABLISHED"}
            (out/"comparison.json").write_text(json.dumps(comparison,indent=2)+"\n")
        lines=["PULSETRACE | SYNCHRONIZED EVIDENCE RECONCILIATION",
               "Source evidence read-only | estimator unchanged | host timestamps are not exposure timestamps", ""]
        for run_result in summaries:
            metrics=run_result["metrics"]
            lines.extend([f"RUN: {run_result['run']}",
                f"  Glasses (examiner reported): {run_result['examiner_annotation']['glasses']}",
                f"  GREEN windows: {run_result['evidence']['green_windows']}",
                f"  Mean absolute error vs Vibeat: {metrics['green_mae_bpm']:.3f} BPM",
                f"  Median forehead temporal luma variability: {metrics['window_forehead_luma_std_median']}",
                f"  PulseTrace GREEN frequency transitions: {len(run_result['pulse_trace_spectral_review'].get('forehead_green_findings',[])) if run_result['pulse_trace_spectral_review']['status']=='PRESERVED_EXISTING_PULSETRACE' else 'NOT_AVAILABLE'}"])
            for label, selection in run_result["selected_verified_frames"].items():
                idx=selection["window"]
                frame=selection["frame"]
                chosen=run_result["window_measurements"][idx-1]
                lines.extend([f"  {label.upper()} window {idx}: error={chosen['delta_bpm']:+.2f} BPM",
                  f"    RGB frame index {frame['frame_index']} SHA256 {frame['source_sha256']}",
                  f"    Frame forehead luma={frame['forehead_luma_mean']} whole={frame['whole_frame_luma_mean']}",
                  f"    Temporal ROI luma std={chosen['temporal_forehead'].get('luma_std')}",
                  f"    Timing from optical window end={frame['frame_to_window_end_s']} seconds"])
            lines.extend(["  CAUSE: NOT_ESTABLISHED", ""])
        (out/"reconciliation_report.txt").write_text("\n".join(lines)+"\n")
        (out/"attribution_report.txt").write_text(attribution_report(quantitative))
        (out/"README.txt").write_text(
            "PulseTrace evidence reconciliation, observational only. Original V7, RGB archive, "
            "ESP32/Vibeat packets and LightingTrace remain unchanged. Compare window_measurements "
            "and selected_verified_frames. Source SHA-256 values recorded in each JSON.\n")
        print("ATTRIBUTION=COMPLETE_QUANTITATIVE_NO_ESTIMATOR_CHANGES")
        print("REPORT",out)
        return 0
    except Exception as exc:
        (out/"FAILED.txt").write_text(f"{type(exc).__name__}: {exc}\n")
        print("RECONCILIATION=FAILED",str(exc),file=sys.stderr)
        return 2


def self_test():
    # Unit contracts exercise synthetic RGB frame integrity and temporal diagnostics.
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as d:
        f=Path(d)/"frame.frames"
        frame=np.zeros((1080,1920,4),dtype=np.uint8)
        frame[20:30,40:50,:3]=[100,120,140]
        raw=frame.tobytes();f.write_bytes(raw)
        entry={"index":0,"color_seq":12,"capture_return_monotonic_ns":1000000000,
               "byte_offset":0,"sha256_bgra":sha256(raw).hexdigest()}
        outcome=inspect_frame(f,entry,[40,20,10,10])
        require(outcome["forehead_luma_mean"]>0,"Luma measurement failed")
        with f.open("r+b") as h:h.seek(0);h.write(b"X")
        try:inspect_frame(f,entry,[40,20,10,10])
        except ValueError as e:require("SHA mismatch" in str(e),"Wrong corruption result")
        else:raise AssertionError("Corrupted RGB frame accepted")
    s=[{"monotonic_s":i/30,"rgb_mean":[60+i,40+i,30+i],"roi":[10,10,12,9]}
       for i in range(12)]
    require(temporal_metrics(s)["status"]=="MEASURED","Temporal metrics failed")
    synthetic={'run':'synthetic','source_sha256':{},
       'pulse_trace_spectral_review':{'status':'NOT_PRESENT'},
       'window_measurements':[{'window':i+1,'abs_error_bpm':float(i+1),
          'temporal_forehead':{'luma_std':i+1,'green_std':i+1,
            'sample_interval_max_ms':40+i,'roi_center_range_px':[0,1],
            'archived_delivered_frame_gap_count':0}} for i in range(12)]}
    res=attribution(synthetic)
    require(res['metrics']['forehead_luma_std']['spearman_abs_error_vs_metric']==1.0,
            'Association calibration failed')
    require(res['metrics']['delivered_frame_gap_count']['status']=='CONSTANT_OR_UNDEFINED',
            'Constant-value guard failed')
    require(res['cause']=='NOT_ESTABLISHED','Unsupported causal promotion')
    print('SELF_TEST=PASS_HASH_CORRUPTION_TEMPORAL_AND_QUANTITATIVE_ATTRIBUTION')
    return 0

if __name__=="__main__":
    raise SystemExit(main())
