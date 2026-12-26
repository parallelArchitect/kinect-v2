#!/usr/bin/env python3
"""Read-only KinectTrace PulseTrace/LightingTrace evidence APIs.

Uses the preserved V7 schema and the previously executed pulsetrace_reconcile_v2
backend. Does not change native Kinect acquisition, frozen V7, or source files.

Public entry points:
  examine_pulse_recording(run, verify_all_rgb=True) -> dict
  examine_lighting_frame(run, frame_index, roi=None) -> dict
  examine_lighting_timeline(run, output_jsonl=None) -> dict
  examine_sync_recording(run, output_dir, all_frames=True) -> dict

No hidden auto-inference of Kinect exposure timestamps or RGB-depth registration.
"""
from __future__ import annotations
import kinecttrace_native_rgb_compat as native_rgb  # KINECTTRACE_NATIVE_RGB_COMPAT_V1
import argparse
from bisect import bisect_right
import hashlib
import importlib
import inspect
import sys
import json
from pathlib import Path
import statistics
import tempfile

import numpy as np

# FrameTrace on preserved Zstd archives must not require PulseTrace.
# PulseTrace functions still fail explicitly if their optional backend is absent.
try:
    import pulsetrace_reconcile_v2 as backend
except ModuleNotFoundError as _kt_missing_backend:
    if _kt_missing_backend.name != 'pulsetrace_reconcile_v2':
        raise
    class _KinectTraceOptionalBackend:
        def __getattr__(self, key):
            raise ModuleNotFoundError('PulseTrace backend pulsetrace_reconcile_v2 is unavailable; '
                                      'FrameTrace remains independently usable')
    backend = _KinectTraceOptionalBackend()



class EvidenceError(ValueError):
    """Missing, corrupted, or contradictory preserved evidence."""


def _check(ok, detail):
    if not ok:
        raise EvidenceError(detail)


def _resolve(run):
    path = Path(run).expanduser().resolve(strict=True)
    _check(path.is_dir(), f'Not a recording directory: {path}')
    return path


def _source_frame(raw_handle, entry):
    size = backend.FRAME_BYTES
    _check(int(entry['bytes']) == size, 'Unexpected stored frame size')
    raw_handle.seek(int(entry['byte_offset']))
    data = raw_handle.read(size)
    _check(len(data) == size, f'Short read at frame {entry["index"]}')
    actual = hashlib.sha256(data).hexdigest()
    _check(actual == entry['sha256_bgra'], f'FRAME_SHA256_MISMATCH index={entry["index"]}')
    return np.frombuffer(data, dtype=np.uint8).reshape(1080, 1920, 4)


def _source_roi(samples, color_seq):
    # Exact sequence attribution only, never nearest-time guessed facial location.
    roi = samples.get(int(color_seq))
    if roi is None:
        return None
    x, y, w, h = map(int, roi)
    _check(w > 0 and h > 0 and x >= 0 and y >= 0 and x+w <= 1920 and y+h <= 1080,
           f'Invalid forehead ROI for sequence {color_seq}')
    return [x, y, w, h]


def _pixel_lighting(frame, roi):
    # Exact arithmetic on source encoded BGR channels; Y' approx is NOT lux.
    bgr = frame[:, :, :3]
    channel_means = [float(bgr[:, :, k].mean()) for k in range(3)]
    whole = float(channel_means[0]*0.114 + channel_means[1]*0.587 + channel_means[2]*0.299)
    out = {'whole_image_luma_mean_yprime': round(whole, 6),
           'whole_image_bgr_mean': [round(x, 6) for x in channel_means],
           'whole_image_channel_zero_fraction': round(float(np.count_nonzero(bgr == 0)/bgr.size), 8),
           'whole_image_channel_255_fraction': round(float(np.count_nonzero(bgr == 255)/bgr.size), 8),
           'source_format': 'BGRX/BGRA 1920x1080x4',
           'measurement_domain': 'Source encoded RGB pixel intensity, not illuminance'}
    if roi is None:
        out['forehead'] = {'status':'NO_EXACT_COLOR_SEQ_ROI'}
    else:
        x,y,w,h = roi
        patch = bgr[y:y+h,x:x+w,:]
        pm = [float(patch[:,:,k].mean()) for k in range(3)]
        luma = float(pm[0]*0.114 + pm[1]*0.587 + pm[2]*0.299)
        out['forehead'] = {'status':'EXACT_FRAME_SEQUENCE_ROI', 'roi_xywh':roi,
            'bgr_mean':[round(v,6) for v in pm], 'luma_mean_yprime':round(luma,6),
            'channel_zero_fraction':round(float(np.count_nonzero(patch==0)/patch.size),8),
            'channel_255_fraction':round(float(np.count_nonzero(patch==255)/patch.size),8)}
    return out


def _open_source(run):
    run = _resolve(run)
    rgb, entries, times = backend.frame_index(run)
    raw = native_rgb.raw_path(rgb)
    manifest = native_rgb.manifest(rgb)
    logs = list((run/'kinect').glob('heart_rgb_*.jsonl'))
    _check(len(logs)==1, 'Expected one original Kinect JSONL')
    samples = {}
    for event in backend.objects(logs[0]):
        if event.get('event') != 'roi_sample':
            continue
        forehead = (event.get('regions') or {}).get('forehead') or {}
        if isinstance(forehead.get('roi_xywh'),list) and len(forehead['roi_xywh'])==4:
            seq = int(event['color_seq'])
            _check(seq not in samples or samples[seq] == forehead['roi_xywh'],
                   f'Conflicting forehead ROI at color sequence {seq}')
            samples[seq] = forehead['roi_xywh']
    _check(len({int(x['color_seq']) for x in entries}) == len(entries),
           'Duplicated archived color sequence ID')
    return run, raw, manifest, entries, times, samples


def examine_lighting_frame(run, frame_index, roi=None):
    """Read and hash one source frame, measure its RGB pixels and source ROI."""
    run, raw, manifest, entries, times, samples = _open_source(run)
    i = int(frame_index)
    _check(0 <= i < len(entries), f'Frame index out of range: {i}')
    item=entries[i]
    with raw.open('rb') as stream:
        frame=_source_frame(stream,item)
        exact=_source_roi(samples,item['color_seq']) if roi is None else list(map(int,roi))
        measurements=_pixel_lighting(frame, exact)
    return {'schema':'kinecttrace_lighting_frame_v1', 'recording':run.name,
        'frame_index':i, 'color_seq':item['color_seq'], 'depth_seq':item['depth_seq'],
        'host_capture_return_monotonic_ns':item['capture_return_monotonic_ns'],
        'host_utc':item.get('host_utc'), 'source_frame_sha256':item['sha256_bgra'],
        'frame_sha256_status':'PASS', 'roi_provenance':'EXAMINER_SUPPLIED' if roi is not None else
            ('EXACT_COLOR_SEQUENCE' if exact is not None else 'NO_MATCHING_ROI'),
        'lighting':measurements}


def examine_lighting_timeline(run, output_jsonl=None):
    """Bytewise verify every archived RGB frame and measure whole image + exact ROIs.

    Streams frames one by one; if output_jsonl is given, writes derived data after
    successful verification into an output separate from original recording.
    """
    run, raw, manifest, entries, times, samples = _open_source(run)
    output = Path(output_jsonl).expanduser().resolve() if output_jsonl is not None else None
    if output is not None:
        _check(not output.is_relative_to(run), 'Derived output must be outside source recording')
        _check(not output.exists(), f'Refusing to overwrite existing report: {output}')
        output.parent.mkdir(parents=True,exist_ok=True)
    digest=hashlib.sha256()
    count=0
    roi_count=0
    prev_seq=None
    contiguous=0
    missing_seq=0
    frame_gaps=0
    rows=[] if output is None else None
    whole=[]
    roi_luma=[]
    timeline_observations=[]
    with raw.open('rb') as stream:
        if output is None:
            sink=None
        else:
            sink=output.with_suffix(output.suffix+'.partial').open('x',encoding='utf8')
        try:
            for i,item in enumerate(entries):
                frame=_source_frame(stream,item)
                digest.update(frame.tobytes())
                roi=_source_roi(samples,item['color_seq'])
                light=_pixel_lighting(frame,roi)
                row={'index':i,'color_seq':int(item['color_seq']),
                     'depth_seq':int(item['depth_seq']),
                     'host_monotonic_ns':int(item['capture_return_monotonic_ns']),
                     'source_frame_sha256':item['sha256_bgra'],
                     'forehead_roi_exact':roi is not None, 'lighting':light}
                if prev_seq is not None:
                    d=int(item['color_seq'])-prev_seq
                    _check(d>0, f'Non-increasing Kinect color sequence at frame {i}')
                    missing_seq += d-1
                    if d>1:frame_gaps+=1
                    else:contiguous+=1
                prev_seq=int(item['color_seq'])
                count+=1
                whole.append(light['whole_image_luma_mean_yprime'])
                timeline_observations.append({'time_ns':int(item['capture_return_monotonic_ns']),
                    'whole_luma':light['whole_image_luma_mean_yprime'],
                    'forehead_luma':light['forehead'].get('luma_mean_yprime')})
                if roi is not None:
                    roi_count+=1
                    roi_luma.append(light['forehead']['luma_mean_yprime'])
                if sink is not None:
                    sink.write(json.dumps(row,separators=(',',':'))+'\n')
                else:
                    rows.append(row)
                if count % 100 == 0 or count == len(entries):
                    print(f'  RGB_PIXELS_HASHED_AND_MEASURED {count}/{len(entries)}',flush=True)
            _check(digest.hexdigest()==manifest['frames_sha256'], 'RGB_AGGREGATE_SHA256_MISMATCH')
            _check(count==manifest['frames'], 'Archived frame count mismatch')
        except BaseException:
            if sink is not None:
                sink.close()
                output.with_suffix(output.suffix+'.partial').unlink(missing_ok=True)
            raise
        else:
            if sink is not None:
                sink.close()
                output.with_suffix(output.suffix+'.partial').rename(output)
    return {'schema':'kinecttrace_lighting_timeline_v1','recording':run.name,
        'full_rgb_bytewise_sha256':'PASS','frames':count,'exact_forehead_roi_frames':roi_count,
        'no_matching_roi_frames':count-roi_count,'rgb_source_sha256':digest.hexdigest(),
        'delivered_sequence_discontinuity_count':frame_gaps,
        'color_sequence_ids_skipped_between_delivered_frames':missing_seq,
        'whole_image_luma_time_series_std':round(float(np.std(whole)),6),
        'forehead_roi_luma_time_series_std':round(float(np.std(roi_luma)),6) if roi_luma else None,
        'measurement_domain':'encoded RGB; not calibrated lux',
        'timeline_jsonl':str(output) if output is not None else None,
        'rows':rows,'observations':timeline_observations}


def _kinecttrace_zstd_frame_report(run):
    """FrameTrace: fail-closed source verification before timing reconciliation.

    This is the same public FrameTrace instrument, not a new acquisition path.
    Source sequence omissions do not establish physical frame/USB packet loss.
    """
    from pathlib import Path as _Path
    import hashlib as _hashlib
    import importlib.util as _importlib_util
    import json as _json
    import statistics as _statistics

    run = _Path(run).expanduser().resolve(strict=True)
    base = run / 'kinect/rgb_evidence'
    parent = next((p for p in (run, *run.parents)
                   if (p / 'tools/kinecttrace_acceptance_runtime.py').is_file()), None)
    if parent is None:
        raise EvidenceError('Installed KinectTrace native archive verifier not found')
    spec = _importlib_util.spec_from_file_location(
        '_kinecttrace_installed_archive_verifier', parent/'tools/kinecttrace_acceptance_runtime.py')
    mod = _importlib_util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    checks, ok = mod.verify_archive(base)
    if not ok:
        raise EvidenceError('NATIVE_ARCHIVE_INTEGRITY_FAIL: '+_json.dumps(checks,sort_keys=True))

    idx = base / 'frames.ndjson'
    entries=[]
    with idx.open(encoding='utf8') as f:
        for lineno,line in enumerate(f,1):
            if not line.strip():raise EvidenceError(f'Empty frame index record {lineno}')
            item=_json.loads(line)
            if not isinstance(item,dict):raise EvidenceError(f'Invalid frame index record {lineno}')
            entries.append(item)
    manifest=_json.loads((base/'manifest.json').read_text())
    n=len(entries)
    if n!=int(manifest['frames']) or n<2:
        raise EvidenceError('Invalid frame count for temporal reconciliation')
    gaps=[]
    deltas=[]
    for i,entry in enumerate(entries):
        if int(entry['index'])!=i:
            raise EvidenceError('Frame index order mismatch')
        if i==0:continue
        prev=entries[i-1]
        a,b=int(prev['color_seq']),int(entry['color_seq'])
        t0,t1=int(prev['capture_return_monotonic_ns']),int(entry['capture_return_monotonic_ns'])
        if b<=a or t1<=t0:
            raise EvidenceError('Color sequence or monotonic clock regression')
        dt=t1-t0
        deltas.append(dt)
        if b-a>1:
            gaps.append({'previous_frame_index':i-1, 'next_frame_index':i,
                         'previous_color_seq':a, 'next_color_seq':b,
                         'skipped_color_sequence_ids':b-a-1,
                         'previous_host_monotonic_ns':t0,
                         'next_host_monotonic_ns':t1,
                         'elapsed_host_ms':round(dt/1e6,6)})
    total_ns=int(entries[-1]['capture_return_monotonic_ns'])-int(entries[0]['capture_return_monotonic_ns'])
    sorted_ns=sorted(deltas)
    def pct95(xs):
        rank=.95*(len(xs)-1)
        lower=int(rank)
        frac=rank-lower
        return xs[lower]*(1-frac)+xs[min(lower+1,len(xs)-1)]*frac
    return {
        'schema':'kinecttrace_frametrace_rgb_v1', 'recording':run.name,
        'source_frame_index_sha256':_hashlib.sha256(idx.read_bytes()).hexdigest(),
        'source_manifest_sha256':_hashlib.sha256((base/'manifest.json').read_bytes()).hexdigest(),
        'frame_index_sha256_status':'PASS',
        'native_source_stream_integrity':'PASS_INDEPENDENT_DECOMPRESSION_SHA256',
        'rgb_frames_archived':n,
        'first_color_sequence':int(entries[0]['color_seq']),
        'last_color_sequence':int(entries[-1]['color_seq']),
        'color_sequence_gap_count':len(gaps),
        'color_sequence_ids_skipped':sum(g['skipped_color_sequence_ids'] for g in gaps),
        'host_interarrival_ms_median':round(_statistics.median(deltas)/1e6,6),
        'host_interarrival_ms_p95':round(pct95(sorted_ns)/1e6,6),
        'host_interarrival_ms_max':round(max(deltas)/1e6,6),
        'host_elapsed_seconds':round(total_ns/1e9,6),
        'effective_archived_fps':round((n-1)*1e9/total_ns,6),
        'gap_events':gaps,
        'source_semantics':'Delivered RGB frames only. Sequence ID gaps do not establish USB packet loss.',
        'temporal_boundary':'Camera read completion on host monotonic clock, not exposure time.',
        'reference_measurement':'NOT_REQUIRED_FOR_FRAMETRACE',
        'optical_roi':'NOT_REQUIRED_FOR_FRAMETRACE'}

def examine_frame_recording(run):
    """FrameTrace API: read-only delivered RGB sequence/timing reconciliation.

    The color sequence may advance while an application is processing; gaps
    are NOT automatically dropped USB packets or failed camera exposures.
    Validates frame-index SHA256 and archive layout through the established backend.
    """
    # Native writer archives retain the original bytes under length-prefixed Zstd.
    # Delegate source integrity verification to the installed forensic contract.
    from pathlib import Path as _KtPath
    _kt_manifest = _KtPath(run) / 'kinect/rgb_evidence/manifest.json'
    if _kt_manifest.is_file():
        import json as _kt_json
        _kt_codec = _kt_json.loads(_kt_manifest.read_text()).get('storage_codec')
        if _kt_codec == 'zstd-frame-v1':
            return _kinecttrace_zstd_frame_report(run)
    run, raw, manifest, entries, times, samples = _open_source(run)
    gaps=[]
    deltas=[]
    for prev, cur in zip(entries, entries[1:]):
        a, b = int(prev['color_seq']), int(cur['color_seq'])
        ts0, ts1 = int(prev['capture_return_monotonic_ns']), int(cur['capture_return_monotonic_ns'])
        _check(b>a, f'Frame sequence repeated or regressed: {a} -> {b}')
        _check(ts1>ts0, 'Capture-return monotonic clock regressed')
        delta=ts1-ts0
        deltas.append(delta)
        if b-a>1:
            gaps.append({'previous_frame_index':int(prev['index']),
                'next_frame_index':int(cur['index']),
                'previous_color_seq':a,'next_color_seq':b,
                'skipped_color_sequence_ids':b-a-1,
                'previous_host_monotonic_ns':ts0,'next_host_monotonic_ns':ts1,
                'elapsed_host_ms':round(delta/1e6,6)})
    return {'schema':'kinecttrace_frametrace_rgb_v1', 'recording':run.name,
        'source_frame_index_sha256':backend.hashfile(run/'kinect/rgb_evidence/frames.ndjson'),
        'source_manifest_sha256':backend.hashfile(run/'kinect/rgb_evidence/manifest.json'),
        'frame_index_sha256_status':'PASS',
        'rgb_frames_archived':len(entries),
        'first_color_sequence':int(entries[0]['color_seq']),
        'last_color_sequence':int(entries[-1]['color_seq']),
        'color_sequence_gap_count':len(gaps),
        'color_sequence_ids_skipped':sum(g['skipped_color_sequence_ids'] for g in gaps),
        'host_interarrival_ms_median':round(float(np.median(deltas))/1e6,6) if deltas else None,
        'host_interarrival_ms_p95':round(float(np.percentile(deltas,95))/1e6,6) if deltas else None,
        'host_interarrival_ms_max':round(max(deltas)/1e6,6) if deltas else None,
        'gap_events':gaps,
        'source_semantics':'Delivered RGB frames only. Gaps do not prove USB losses or identify skipped processing.',
        'temporal_boundary':'Camera read completion on host monotonic clock, not exposure time.'}


def correlate_frame_gaps(pulse, frame_report):
    """Map each observed frame-sequence gap to pulse-window time boundaries."""
    rows=[]
    for w in pulse['window_measurements']:
        end=int(w['source_window_end_monotonic_ns'])
        start=end-20_000_000_000
        matches=[g for g in frame_report['gap_events'] if start < g['next_host_monotonic_ns'] <= end]
        rows.append({'window':int(w['window']), 'abs_error_bpm':w['abs_error_bpm'],
            'gap_events_in_window':len(matches),
            'skipped_color_sequence_ids_in_window':sum(g['skipped_color_sequence_ids'] for g in matches),
            'gap_event_next_frame_indices':[g['next_frame_index'] for g in matches],
            'source_window_end_monotonic_ns':end})
    return {'schema':'kinecttrace_frametrace_pulse_alignment_v1', 'rows':rows,
        'association':backend._robust_association(rows,'gap_events_in_window'),
        'interpretation':'Temporal co-occurrence only; overlapping windows are dependent.'}


def probe_lightingtrace_api():
    """Discover real installed SDK entry points; does not fabricate or invoke results."""
    repo=Path(__file__).resolve().parents[3]
    existing=repo/'lightingtrace_v3'
    if existing.is_dir() and str(existing) not in sys.path:
        sys.path.insert(0,str(existing))
    discovered=[]
    for module_name, function_name in (('lightingtrace','examine_image'),
                                       ('kinecttrace','examine_lighting')):
        try:
            module=importlib.import_module(module_name)
        except ImportError as exc:
            discovered.append({'entrypoint':f'{module_name}.{function_name}',
                               'status':'IMPORT_FAILED', 'detail':str(exc)})
            continue
        fn=getattr(module,function_name,None)
        discovered.append({'entrypoint':f'{module_name}.{function_name}',
            'status':'CALLABLE' if callable(fn) else 'NOT_EXPORTED',
            'module_path':str(getattr(module,'__file__',None)),
            'signature':str(inspect.signature(fn)) if callable(fn) else None})
    return discovered


def examine_pulse_recording(run, *, glasses=None, verify_all_rgb=True):
    """PulseTrace quantitative SDK API: existing V2 backend, no model changes."""
    run=_resolve(run)
    with tempfile.TemporaryDirectory(prefix='kinecttrace_pulse_api_') as temp:
        result=backend.analyze_run(run,Path(temp)/'reconcile.json',glasses=glasses)
    result['quantitative_attribution']=backend.attribution(result)
    if verify_all_rgb:
        # True bytewise acceptance, independent of selected-frame checks.
        source=_open_source(run)
        raw, manifest, entries=source[1],source[2],source[3]
        digest=hashlib.sha256()
        with raw.open('rb') as stream:
            for e in entries:
                frame=_source_frame(stream,e)
                digest.update(frame.tobytes())
        _check(digest.hexdigest()==manifest['frames_sha256'], 'RGB_AGGREGATE_SHA256_MISMATCH')
        result['evidence']['full_rgb_bytewise_sha256']='PASS_VERIFIED_IN_THIS_CALL'
    return result


def _external_lighting_analysis(source_path):
    """Invoke an actual installed LightingTrace API; report its exact entrypoint."""
    inventory=probe_lightingtrace_api()
    for item in inventory:
        if item['status']!='CALLABLE':
            continue
        module_name, function_name=item['entrypoint'].split('.')
        fn=getattr(importlib.import_module(module_name),function_name)
        params=inspect.signature(fn).parameters
        try:
            if 'image_path' in params:
                response=fn(image_path=source_path)
            elif 'path' in params:
                response=fn(path=source_path)
            else:
                response=fn(source_path)
        except Exception as exc:
            raise EvidenceError(f'LightingTrace SDK invocation failed at {item["entrypoint"]}: {type(exc).__name__}: {exc}') from exc
        return {'status':'EXECUTED_EXISTING_API','entrypoint':item['entrypoint'],
                'module_path':item['module_path'],'signature':item['signature'],
                'response':response}
    raise EvidenceError('No callable LightingTrace SDK entrypoint. Inventory: '+json.dumps(inventory))


def export_verified_frame(run, frame_index, export_dir):
    """Export a verified source frame losslessly, with immutable source provenance."""
    import cv2
    run, raw, _, entries, _, _=_open_source(run)
    i=int(frame_index)
    _check(0<=i<len(entries),'Frame index out of range')
    out=Path(export_dir).expanduser().resolve()
    _check(not out.is_relative_to(run),'Derived output must be outside source recording')
    out.mkdir(parents=True,exist_ok=True)
    png=out/f'{run.name}_source_rgb_frame_{i:04d}.png'
    _check(not png.exists(),f'Refusing overwrite of {png}')
    with raw.open('rb') as stream:
        frame=_source_frame(stream,entries[i])
        ok=cv2.imwrite(str(png),frame[:,:,:3])
    _check(ok,'Lossless PNG export failed')
    evidence={'source_frame_sha256':entries[i]['sha256_bgra'],
        'source_frame_index':i,'color_seq':entries[i]['color_seq'],
        'host_capture_return_monotonic_ns':entries[i]['capture_return_monotonic_ns'],
        'derived_png_path':str(png),'derived_png_sha256':backend.hashfile(png),
        'transform':'Lossless BGR PNG from source BGRX/BGRA frame; fourth channel excluded'}
    png.with_suffix('.provenance.json').write_text(json.dumps(evidence,indent=2)+'\n')
    return evidence


def examine_existing_lightingtrace(run, frame_index, export_dir):
    """Verified frame -> lossless derived PNG -> installed LightingTrace public API.

    May return non-JSON objects; intended for library callers, not CLI persistence.
    """
    exported=export_verified_frame(run,frame_index,export_dir)
    return {**exported,
            'lightingtrace_api':_external_lighting_analysis(Path(exported['derived_png_path']))}


def _cross_instrument_windows(pulse, timeline):
    """Join directly measured frame pixels to recorded optical window ends.

    Host timing only. No sensor exposure timestamp inferred, no new estimator.
    """
    observations=timeline['observations']
    results=[]
    for window in pulse['window_measurements']:
        end=int(window['source_window_end_monotonic_ns'])
        start=end-20_000_000_000
        scope=[r for r in observations if start<=r['time_ns']<=end]
        full=[r['whole_luma'] for r in scope]
        face=[r['forehead_luma'] for r in scope if r['forehead_luma'] is not None]
        results.append({'window':window['window'], 'abs_error_bpm':window['abs_error_bpm'],
            'source_window_end_monotonic_ns':end,
            'delivered_frames_in_window':len(scope),'exact_roi_frames_in_window':len(face),
            'full_image_luma_std':round(float(np.std(full)),6) if len(full)>1 else None,
            'forehead_source_pixel_luma_std':round(float(np.std(face)),6) if len(face)>1 else None,
            'full_image_luma_range':round(max(full)-min(full),6) if len(full)>1 else None,
            'forehead_source_pixel_luma_range':round(max(face)-min(face),6) if len(face)>1 else None})
    associations={key:backend._robust_association(results,key)
        for key in ('full_image_luma_std','forehead_source_pixel_luma_std',
                    'full_image_luma_range','forehead_source_pixel_luma_range',
                    'delivered_frames_in_window','exact_roi_frames_in_window')}
    return {'schema':'kinecttrace_direct_pixel_pulse_window_reconciliation_v1',
        'window_rows':results,'within_recording_associations':associations,
        'timebase':'Host monotonic on Kinect camera.read return; exposure time not known',
        'interpretation':'DESCRIPTIVE_CORRELATIONS_ONLY_OVERLAPPING_WINDOWS_NOT_INDEPENDENT'}


def _jsonl_evidence_examination(run, output_dir, *, glasses=None):
    """Execute existing PulseTrace against immutable JSONL evidence when RGB frames were not archived.

    A missing RGB-frame contract must not be silently treated as an empty archive;
    the independent PulseTrace reader runs on the evidence it actually accepts.
    """
    from collections import Counter
    from kinecttrace_pulsetrace_v2 import detect_frequency_switches

    run = _resolve(run)
    kinect_dir = run / 'kinect'
    optical_files = sorted(kinect_dir.glob('heart_rgb_*.jsonl'))
    _check(len(optical_files) == 1,
           f'Expected exactly one optical JSONL source in {kinect_dir}; found {len(optical_files)}')
    optical = optical_files[0]
    comparison = run / 'comparison_candidates.jsonl'
    _check(comparison.is_file(), f'Comparison evidence not found: {comparison}')
    review_path = run / 'kinecttrace_pulsetrace_v2' / 'frequency_review.json'
    _check(review_path.is_file(), f'Existing PulseTrace frequency review not found: {review_path}')

    optical_sha = backend.hashfile(optical)
    comparison_sha = backend.hashfile(comparison)
    existing = json.loads(review_path.read_text())
    _check(existing.get('source_kinect_sha256') == optical_sha,
           'PulseTrace original optical source SHA-256 mismatch')
    _check(existing.get('source_comparison_sha256') == comparison_sha,
           'PulseTrace original comparison source SHA-256 mismatch')

    # Re-run the existing independent instrument, rather than reporting a cached result.
    review = detect_frequency_switches(optical, comparison)
    _check(isinstance(review, dict) and isinstance(review.get('findings'), list),
           'PulseTrace API returned an invalid findings contract')
    _check(review.get('source_kinect_sha256') == optical_sha and
           review.get('source_comparison_sha256') == comparison_sha,
           'PulseTrace execution did not establish matching source provenance')

    events = Counter()
    for lineno, line in enumerate(optical.open(encoding='utf-8'), 1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise EvidenceError(f'Malformed optical JSONL line {lineno}') from exc
        _check(isinstance(event, dict), f'Unexpected optical JSONL record at {lineno}')
        events[str(event.get('event', 'unknown'))] += 1

    # The comparison values are observations from an independent BLE instrument;
    # they are never provided to the optical estimator or peak-selection logic.
    comparison_events = Counter()
    for lineno, line in enumerate(comparison.open(encoding='utf-8'), 1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise EvidenceError(f'Malformed comparison JSONL line {lineno}') from exc
        _check(isinstance(event, dict), f'Unexpected comparison JSONL record at {lineno}')
        comparison_events[str(event.get('event', 'unknown'))] += 1

    frame_manifest = kinect_dir / 'rgb_evidence' / 'manifest.json'
    report = {
        'schema': 'kinecttrace_pulse_integrated_sdk_v1',
        'status': 'COMPLETE_FOR_AVAILABLE_EVIDENCE',
        'recording': run.name,
        'source_originals_modified': False,
        'glasses_examiner_reported': glasses,
        'evidence_contract': 'OPTICAL_JSONL_WITH_SYNCHRONIZED_COMPARISON',
        'pulse_trace': {'status': 'EXECUTED', 'instrument': 'kinecttrace_pulsetrace_v2.detect_frequency_switches',
                        'review': review, 'optical_event_counts': dict(events),
                        'comparison_event_counts': dict(comparison_events)},
        'frame_trace': {'status': 'NOT_EXECUTED',
                        'reason': 'No RGB archive manifest at expected contract path',
                        'expected_path': str(frame_manifest)},
        'lighting_trace': {'status': 'NOT_EXECUTED',
                           'reason': 'Source RGB frame archive contract not established'},
        'provenance': {'optical_jsonl': str(optical), 'optical_sha256': optical_sha,
                       'comparison_jsonl': str(comparison), 'comparison_sha256': comparison_sha,
                       'preserved_frequency_review': str(review_path)},
        'limitations': ['No original RGB pixel inspection in this evidence mode.',
                        'Kinect and BLE measurements remain independently produced.',
                        'Reference comparison uses uncorrected host-reception timing.',
                        'A pulse-frequency transition does not by itself identify physical cause.'],
    }
    out = Path(output_dir).expanduser().resolve()
    _check(not out.is_relative_to(run), 'Output must not modify original recording')
    _check(not out.exists(), f'Refusing overwrite of existing report: {out}')
    out.mkdir(parents=True)
    (out / 'sdk_report.json').write_text(json.dumps(report, indent=2, default=str) + '\n')
    (out / 'sdk_summary.txt').write_text('\n'.join([
        'KINECTTRACE CORE | EVIDENCE-CONTRACT DISPATCH',
        'RUN ' + run.name,
        'PULSETRACE EXECUTED',
        'TRANSITIONS ' + str(len(review['findings'])),
        'OPTICAL_SHA256 MATCH',
        'COMPARISON_SHA256 MATCH',
        'SOURCE_RGB_FRAME_ANALYSIS NOT_EXECUTED (RGB archive not established)',
        'CAUSE REQUIRES ORIGINAL RGB PIXELS FOR CAMERA-LEVEL ATTRIBUTION',
        'REPORT ' + str(out / 'sdk_report.json'), '',
    ]))
    return report


def examine_sync_recording(run, output_dir, *, glasses=None, all_frames=True,
                           call_existing_lightingtrace=False):
    """SDK orchestration; pulse & lighting APIs remain callable independently."""
    run=_resolve(run)
    out=Path(output_dir).expanduser().resolve()
    _check(not out.is_relative_to(run),'Output must not modify original recording')
    _check(not out.exists(),f'Refusing overwrite of existing report: {out}')
    if not (run / 'kinect' / 'rgb_evidence' / 'manifest.json').is_file():
        return _jsonl_evidence_examination(run, out, glasses=glasses)
    out.mkdir(parents=True)
    pulse=examine_pulse_recording(run,glasses=glasses,verify_all_rgb=not all_frames)
    if all_frames:
        lighting=examine_lighting_timeline(run,out/'lightingtrace_rgb_frame_timeline.jsonl')
        cross_instrument=_cross_instrument_windows(pulse,lighting)
    else:
        lighting={'status':'NOT_REQUESTED'}
        cross_instrument={'status':'NOT_REQUESTED'}
    frametrace=examine_frame_recording(run)
    gap_attribution=correlate_frame_gaps(pulse,frametrace)
    external=[]
    verified_exports=[]
    export_cache={}
    for name,item in pulse['selected_verified_frames'].items():
        idx=item['frame']['frame_index']
        if idx not in export_cache:
            export_cache[idx]=export_verified_frame(run,idx,out/'source_frames')
        exported=export_cache[idx]
        verified_exports.append({'selection':name, **exported})
        if call_existing_lightingtrace:
            external.append({'selection':name, **exported,
                'lightingtrace_api':_external_lighting_analysis(Path(exported['derived_png_path']))})
    attribution=pulse.pop('quantitative_attribution')
    report={'schema':'kinecttrace_pulse_integrated_sdk_v1','status':'COMPLETE',
        'recording':run.name,'glasses_examiner_reported':glasses,
        'source_originals_modified':False,'green_mae_bpm':pulse['metrics']['green_mae_bpm'],
        'pulse_recording':pulse,'attribution':attribution,
        'frametrace':frametrace,'frametrace_pulse_alignment':gap_attribution,
        'lighting':{k:v for k,v in lighting.items() if k not in ('rows','observations')},
        'direct_pixel_pulse_reconciliation':cross_instrument,
        'verified_examiner_png_exports':verified_exports,
        'existing_lightingtrace':external,
        'source_constraints':['Host arrival is not sensor exposure time.',
            'Frame continuity is delivered-sequence continuity, not USB packet loss.',
            'Center-field depth is not registered facial depth.',
            'Association does not establish a causal mechanism.']}
    (out/'sdk_report.json').write_text(json.dumps(report,indent=2,default=str)+'\n')
    (out/'sdk_summary.txt').write_text('\n'.join([
        'KINECTTRACE / PULSETRACE SDK | PRESERVED SOURCE EXAMINATION',
        f'RUN {run.name}', f'GREEN_MAE_BPM {report["green_mae_bpm"]}',
        f'WINDOWS {len(pulse["window_measurements"])}',
        f'RGB_VERIFICATION {lighting.get("full_rgb_bytewise_sha256",pulse["evidence"]["full_rgb_bytewise_sha256"])}',
        f'LIGHTING_EXACT_ROI_FRAMES {lighting.get("exact_forehead_roi_frames","NOT_SCANNED")}',
        f'GREEN_SPECTRAL_TRANSITIONS {attribution["spectral"]["green_transition_count"]}',
        f'EXISTING_LIGHTINGTRACE_CALLED {len(external)}',
        f'FRAMETRACE_GAPS {frametrace["color_sequence_gap_count"]}',
        'CAUSE NOT_ESTABLISHED', f'JSON {out/"sdk_report.json"}', ''])+'\n')
    return report


def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('run',type=Path,nargs='?',help='Preserved joint_* recording directory')
    ap.add_argument('--output',type=Path)
    ap.add_argument('--glasses',choices=('yes','no','unknown'),default='unknown')
    ap.add_argument('--no-full-timeline',action='store_true')
    ap.add_argument('--existing-lightingtrace',action='store_true',
                    help='Also call installed public LightingTrace API on selected verified frames')
    ap.add_argument('--probe-lightingtrace',action='store_true',
                    help='Inspect installed LightingTrace SDK entrypoints without modifying sources')
    ap.add_argument('--frame-only',action='store_true',
                    help='Run only the independent FrameTrace evidence audit')
    ap.add_argument('--self-test',action='store_true')
    args=ap.parse_args(argv)
    if args.self_test:
        return self_test()
    if args.probe_lightingtrace:
        print(json.dumps(probe_lightingtrace_api(),indent=2))
        return 0
    if args.frame_only:
        if args.run is None: ap.error('Recording directory required with --frame-only')
        print(json.dumps(examine_frame_recording(args.run),indent=2))
        return 0
    if args.run is None or args.output is None:
        ap.error('A recording path and --output are required')
    glasses={'yes':True,'no':False,'unknown':None}[args.glasses]
    report=examine_sync_recording(args.run,args.output,glasses=glasses,
        all_frames=not args.no_full_timeline,
        call_existing_lightingtrace=args.existing_lightingtrace)
    print('SDK_EXAMINATION='+report['status'],report['recording'],flush=True)
    print((Path(args.output).expanduser().resolve()/'sdk_summary.txt').read_text(),flush=True)
    print('REPORT',Path(args.output).expanduser().resolve()/'sdk_report.json',flush=True)
    return 0


def self_test():
    from tempfile import TemporaryDirectory
    # Actual source pixels + SHA and dark/bright channel measurements.
    with TemporaryDirectory() as d:
        p=Path(d)/'rgb.frames'
        a=np.zeros((1080,1920,4),dtype=np.uint8)
        a[:,:,:3]=[30,60,90]
        a[12:16,9:14,:3]=[100,120,140]
        raw=a.tobytes();p.write_bytes(raw)
        e={'index':0,'color_seq':4,'bytes':len(raw),'byte_offset':0,
           'sha256_bgra':hashlib.sha256(raw).hexdigest()}
        with p.open('rb') as h:
            f=_source_frame(h,e)
            light=_pixel_lighting(f,[9,12,5,4])
        _check(abs(light['forehead']['luma_mean_yprime']-123.7)<.001,'Incorrect source RGB channel weighting')
        _check(light['forehead']['status']=='EXACT_FRAME_SEQUENCE_ROI','Wrong provenance')
        _check(_pixel_lighting(f,None)['forehead']['status']=='NO_EXACT_COLOR_SEQ_ROI','Missing ROI invented')
        with p.open('r+b') as h:h.seek(0);h.write(b'X')
        try:
            with p.open('rb') as h:_source_frame(h,e)
        except EvidenceError as exc:
            _check('SHA256_MISMATCH' in str(exc),'Incorrect integrity failure')
        else:raise AssertionError('Corrupted source accepted')
    print('SDK_SELF_TEST=PASS_SOURCE_RGB_SHA256_CORRUPTION_ROI_AND_LIGHTING')
    return 0


if __name__=='__main__':
    raise SystemExit(main())
