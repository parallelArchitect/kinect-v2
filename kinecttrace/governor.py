"""KinectTrace deterministic forensic governor (read-only, API-first).

Different metrics are never converted into one another: sequence-id discontinuity,
missing sequence-id count, and archived-index/optical-sample omissions differ.
No agent, machine learning, arbitrary loss threshold, or fault attribution.
"""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from hashlib import sha256
from pathlib import Path
import json

SCHEMA = 'kinecttrace_governor_reconciliation_v1'

class EvidenceContractError(ValueError):
    pass

def require(ok, message):
    if not ok:
        raise EvidenceContractError(message)

def digest(path):
    p=Path(path)
    h=sha256()
    with p.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):
            h.update(block)
    return {'path':str(p.resolve()),'sha256':h.hexdigest(),'bytes':p.stat().st_size}

def read_jsonl(path):
    with Path(path).open('r',encoding='utf-8') as stream:
        for line_no,line in enumerate(stream,1):
            if not line.strip():
                raise EvidenceContractError(f'Empty source record {path}:{line_no}')
            try: obj=json.loads(line)
            except ValueError as exc: raise EvidenceContractError(f'Invalid JSONL {path}:{line_no}') from exc
            require(isinstance(obj,dict),f'Nonobject source record {path}:{line_no}')
            yield obj

def _validate_index(index_path, manifest_path, raw_path):
    m=json.loads(Path(manifest_path).read_text(encoding='utf8'))
    entries=list(read_jsonl(index_path))
    require(entries,'Empty RGB archive index')
    require(m.get('status')=='COMPLETE','Archive manifest is not COMPLETE')
    require(digest(index_path)['sha256']==m.get('index_sha256'),'Frame index SHA256 mismatch')
    require(int(m.get('frames',-1))==len(entries),'RGB frame count mismatch')
    frame_bytes=int(m.get('bytes_per_frame',0))
    require(frame_bytes>0,'Invalid bytes_per_frame')
    require(Path(raw_path).stat().st_size==len(entries)*frame_bytes,'RGB raw data length mismatch')
    seen=set()
    for i,e in enumerate(entries):
        require(int(e['index'])==i and int(e['byte_offset'])==i*frame_bytes and int(e['bytes'])==frame_bytes,
                f'Frame index offset/count mismatch at {i}')
        seq=int(e['color_seq']); ts=int(e['capture_return_monotonic_ns'])
        require(seq not in seen,f'Duplicate color_seq {seq}')
        seen.add(seq)
        if i:
            prev=entries[i-1]
            require(seq>int(prev['color_seq']),f'Color sequence regression at {i}')
            require(ts>int(prev['capture_return_monotonic_ns']),f'Host monotonic regression at {i}')
    return entries

# KT_ZSTD_GOVERNOR_PLUGIN_V1
# Explicit opt-in external evidence provider. Legacy reconciliation unchanged.
def _validate_recording_index(run, index, manifest, raw):
    import importlib
    import os
    import hashlib

    metadata = json.loads(Path(manifest).read_text(encoding='utf8'))
    codec = metadata.get('storage_codec')
    if codec is None or codec in ('raw', 'raw-bgra-v1'):
        return _validate_index(index, manifest, raw)
    require(codec == 'zstd-frame-v1', f'Unsupported RGB storage codec: {codec!r}')

    # The operator authorizes this particular external plugin by name.
    # No arbitrary module names, filesystem loaders or implicit imports.
    name = os.environ.get('KINECTTRACE_RGB_EVIDENCE_PLUGIN', '')
    require(name == 'kinecttrace_native_rgb_compat',
            'ZSTD provider is not explicitly authorized: KINECTTRACE_RGB_EVIDENCE_PLUGIN')
    try:
        plugin = importlib.import_module(name)
    except ImportError as exc:
        raise EvidenceContractError('Authorized ZSTD provider is not installed/importable') from exc

    require(callable(getattr(plugin, 'is_native', None)) and
            callable(getattr(plugin, 'frame_index', None)) and
            callable(getattr(plugin, 'raw_path', None)),
            'Authorized provider does not expose required read-only contract')
    require(plugin.is_native(Path(manifest).parent), 'Provider cannot handle declared codec')
    rgb, entries, times = plugin.frame_index(run)
    require(Path(rgb).resolve() == Path(manifest).parent.resolve(),
            'ZSTD provider returned a different recording')
    require(entries and len(entries) == metadata.get('frames'),
            'ZSTD index/frame count mismatch')
    require(digest(index)['sha256'] == metadata.get('index_sha256'),
            'ZSTD original frame index SHA256 mismatch')

    # The existing native adapter exposes 1920x1080x4 logical BGRA.
    expected_bytes = 1920 * 1080 * 4
    if metadata.get('bytes_per_frame') is not None:
        require(int(metadata['bytes_per_frame']) == expected_bytes,
                'Unsupported ZSTD native RGB frame size')
    source = plugin.raw_path(rgb)
    require(hasattr(source, 'open') and hasattr(source, 'stat'),
            'ZSTD provider lacks read-only frame access')
    require(source.stat().st_size == len(entries) * expected_bytes,
            'Logical ZSTD source length mismatch')

    seen = set()
    total = hashlib.sha256()
    with source.open('rb') as handle:
        for i, entry in enumerate(entries):
            require(int(entry['index']) == i and
                    int(entry['byte_offset']) == i * expected_bytes and
                    int(entry['bytes']) == expected_bytes,
                    f'ZSTD normalized frame index mismatch {i}')
            seq = int(entry['color_seq'])
            ts = int(entry['capture_return_monotonic_ns'])
            require(seq not in seen and
                    (i == 0 or seq > int(entries[i - 1]['color_seq'])),
                    f'ZSTD color sequence invalid at {i}')
            require(i == 0 or ts > int(entries[i - 1]['capture_return_monotonic_ns']),
                    f'ZSTD host timestamp invalid at {i}')
            seen.add(seq)
            frame = handle.read(expected_bytes)
            require(len(frame) == expected_bytes, f'ZSTD frame truncated {i}')
            # Independently hash bytes returned by the authorized decoder.
            require(hashlib.sha256(frame).hexdigest() == entry['sha256_bgra'],
                    f'ZSTD decoded frame SHA256 mismatch {i}')
            total.update(frame)
    full_hash = (metadata.get('stream_sha256') or {}).get('color_bgra')
    require(full_hash and total.hexdigest() == full_hash,
            'ZSTD aggregate decoded BGRA SHA256 mismatch')
    return entries


def independently_reconcile(run, pulse_report, frame_report, *, window_duration_s=20.,
                            prior_correlation=None):
    """Check both instrument reports against original index and optical source.

    The `archive_index_gap` field counts missing archive indices between successive
    *optical ROI samples*, NOT color-sequence numbers missing at the sensor.
    An archive with 992 consecutive records therefore has 0 archive-index gaps
    whenever consecutive optical samples also point to adjacent archive records.
    """
    run=Path(run).expanduser().resolve(strict=True)
    require(run.is_dir(),'Recording directory required')
    require(window_duration_s>0,'Window duration must be positive')
    require(pulse_report.get('run',pulse_report.get('recording'))==run.name,'Pulse report recording mismatch')
    require(frame_report.get('recording')==run.name,'FrameTrace report recording mismatch')
    base=run/'kinect/rgb_evidence'; index=base/'frames.ndjson'; manifest=base/'manifest.json'; raw=base/'color_bgra.frames'
    entries=_validate_recording_index(run,index,manifest,raw)
    require(frame_report.get('source_frame_index_sha256')==digest(index)['sha256'], 'FrameTrace provenance mismatch')
    seq_to_index={int(e['color_seq']):i for i,e in enumerate(entries)}
    jumps=[]; differences=[]
    for i in range(1,len(entries)):
        prev=entries[i-1]; curr=entries[i]
        a,b=int(prev['color_seq']),int(curr['color_seq'])
        t0,t1=int(prev['capture_return_monotonic_ns']),int(curr['capture_return_monotonic_ns'])
        event={'prior_archive_index':i-1,'next_archive_index':i,'prior_color_seq':a,'next_color_seq':b,
               'skipped_color_ids':b-a-1,'elapsed_ms':round((t1-t0)/1e6,6),
               'prior_host_monotonic_ns':t0,'next_host_monotonic_ns':t1}
        differences.append(event)
        if b-a>1:jumps.append(event)
    total_skipped=sum(e['skipped_color_ids'] for e in jumps)
    require(frame_report.get('color_sequence_gap_count')==len(jumps),'FrameTrace discontinuity count contradicts original index')
    require(frame_report.get('color_sequence_ids_skipped')==total_skipped,'FrameTrace skipped-id count contradicts original index')
    require(frame_report.get('rgb_frames_archived')==len(entries),'FrameTrace archive count contradicts source')
    max_interval=max(differences,key=lambda x:x['elapsed_ms']) if differences else None
    if max_interval is not None and frame_report.get('host_interarrival_ms_max') is not None:
        require(abs(float(frame_report['host_interarrival_ms_max'])-max_interval['elapsed_ms'])<0.000002,
                'FrameTrace maximum interarrival contradicts original index')
    optical_paths=sorted((run/'kinect').glob('heart_rgb_*.jsonl'))
    require(len(optical_paths)==1,'Expected exactly one original optical JSONL')
    optical_path=optical_paths[0]
    optical=[]
    for event in read_jsonl(optical_path):
        if event.get('event')=='roi_sample' and (event.get('regions') or {}).get('forehead',{}).get('roi_xywh') is not None:
            seq=int(event['color_seq']); ts=float(event['monotonic_s'])
            require(seq in seq_to_index,f'Optical color_seq {seq} lacks archived frame')
            optical.append({'color_seq':seq,'index':seq_to_index[seq],'host_monotonic_s':ts})
    require(optical,'No original optical ROI samples')
    optical.sort(key=lambda x:x['host_monotonic_s'])
    windows=pulse_report.get('window_measurements')
    require(isinstance(windows,list) and windows,'Missing PulseTrace window measurements')
    gap_times=[g['next_host_monotonic_ns'] for g in jumps]
    window_rows=[]; discrepancies=[]
    width_ns=round(window_duration_s*1e9)
    for w in windows:
        end=int(w['source_window_end_monotonic_ns']); start=end-width_ns
        # FrameTrace uses observed next-delivered-frame time in (start,end].
        left=bisect_right(gap_times,start);right=bisect_right(gap_times,end)
        color_events=jumps[left:right]
        # Older PulseTrace selects optical ROI samples within its window and
        # counts nonadjacent *archived frame indices* between successive samples.
        roi=[o for o in optical if start/1e9 <= o['host_monotonic_s'] <= end/1e9]
        idx=[o['index'] for o in roi]
        archive_omissions=sum(b-a != 1 for a,b in zip(idx,idx[1:]))
        row={'window':int(w['window']),'start_host_monotonic_ns':start,'end_host_monotonic_ns':end,
             'color_sequence_discontinuity_events':len(color_events),
             'skipped_color_sequence_ids':sum(g['skipped_color_ids'] for g in color_events),
             'optical_sample_archive_index_nonadjacency_events':archive_omissions,
             'optical_samples_in_window':len(roi),
             'source_window_end_monotonic_ns':end,'measurement_domains_differ':True}
        temporal=w.get('temporal_forehead') or {}
        reported=temporal.get('archived_delivered_frame_gap_count')
        if reported is not None and int(reported)!=archive_omissions:
            discrepancies.append({'window':row['window'],'metric':'OPTICAL_SAMPLE_ARCHIVE_INDEX_NONADJACENCY',
                                  'reported':reported,'independently_computed':archive_omissions,
                                  'status':'SAME_METRIC_DISAGREEMENT'})
        window_rows.append(row)
    if prior_correlation is not None:
        require(prior_correlation.get('recording')==run.name,'Prior correlation recording mismatch')
        old={int(w['window']):w for w in prior_correlation.get('pulse_windows',[])}
        for row in window_rows:
            prior=old.get(row['window'])
            if prior is None:
                discrepancies.append({'window':row['window'],'metric':'PRIOR_CORRELATION_WINDOW','status':'MISSING_PRIOR_WINDOW'})
            elif int(prior['delivered_rgb_sequence_discontinuities_in_window'])!=row['color_sequence_discontinuity_events']:
                discrepancies.append({'window':row['window'],'metric':'COLOR_SEQUENCE_DISCONTINUITY',
                                      'reported':prior['delivered_rgb_sequence_discontinuities_in_window'],
                                      'independently_computed':row['color_sequence_discontinuity_events'],
                                      'status':'SAME_METRIC_DISAGREEMENT'})
    transitions=[]
    for f in (pulse_report.get('pulse_trace_spectral_review') or {}).get('forehead_green_findings',[]):
        after=f.get('after') or {}
        if after.get('time_s') is None:continue
        end=round(float(after['time_s'])*1e9)
        match=min(window_rows,key=lambda w:abs(w['end_host_monotonic_ns']-end))
        # Accept only exact transition/window alignment within rounding tolerance.
        aligned=abs(match['end_host_monotonic_ns']-end)<=1_000_000
        transitions.append({'delta_bpm':f.get('delta_bpm'),
                            'aligned_window':match['window'] if aligned else None,
                            'alignment_status':'EXACT_HOST_WINDOW_END_WITHIN_1MS' if aligned else 'UNRESOLVED',
                            'color_sequence_discontinuities':match['color_sequence_discontinuity_events'] if aligned else None,
                            'optical_sample_archive_index_nonadjacency_events':match['optical_sample_archive_index_nonadjacency_events'] if aligned else None})
    report={'schema':SCHEMA,'recording':run.name,
       'status':'SOURCE_RECONCILIATION_PASS' if not discrepancies else 'SOURCE_CONTRADICTION_DETECTED',
       'measurement_contract':{
           'color_sequence_discontinuities':'count adjacent delivered RGB frames where color_seq increases by >1',
           'skipped_color_sequence_ids':'sum(next_color_seq-prior_color_seq-1)',
           'optical_sample_archive_index_nonadjacency':'count successive ROI sample pairs whose positions in archived frames are not adjacent',
           'clock':'host monotonic, optical ROI sample vs camera.read completion; not sensor exposure',
           'window':'trailing interval of window_duration_s ending at recorded GREEN window end',
           'window_duration_s':window_duration_s},
       'verified_source_index':digest(index),'verified_source_manifest':digest(manifest),
       'verified_source_optical':digest(optical_path),
       'counts':{'archived_rgb_frames':len(entries),'color_sequence_discontinuities':len(jumps),
                 'skipped_color_sequence_ids':total_skipped,'original_optical_roi_samples':len(optical),
                 'largest_host_interarrival_ms':max_interval['elapsed_ms'] if max_interval else None},
       'largest_interval':max_interval, 'window_reconciliation':window_rows,
       'green_transitions':transitions,'same_metric_contradictions':discrepancies,
       'resolved_apparent_conflict':{
            'status':'DIFFERENT_MEASUREMENT_DOMAINS',
            'explanation':'A skipped camera color sequence ID does not imply an absent archived frame between optical ROI sample indices. Both counters can be correct.',
            'not_concluded':['USB packet loss','sensor exposure interruption','GPU bottleneck','pulse error root cause']},
       'instrument_coverage':{'frame_index':'PRESENT','optical_roi':'PRESENT',
                              'usb_native_events':'NOT_ASSESSED','gpu_processing_events':'NOT_ASSESSED'}}
    return report


def write_report(report, destination, *, original_run):
    output=Path(destination).expanduser().resolve()
    run=Path(original_run).expanduser().resolve()
    require(not output.is_relative_to(run),'Refusing to write into original recording')
    require(not output.exists(),'Refusing to overwrite existing derived report')
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(report,indent=2,sort_keys=True)+'\n',encoding='utf8')
    return output



def govern_preserved_examiner(report):
    """Bounded Governor gate for previously verified examiner measurements."""
    if not isinstance(report, dict) or report.get('status') != 'RECONCILED_DESCRIPTIVE_EXAMINATION':
        raise EvidenceContractError('INVALID_PRESERVED_EXAMINATION')
    m = report.get('measurements') or {}
    n = m.get('native_frames')
    if type(n) is not int or n <= 0:
        raise EvidenceContractError('MISSING_NATIVE_FRAME_COUNT')
    if m.get('facial_xyz_region_frames') != 3*n or m.get('exact_rgb_roi_matches') != n:
        raise EvidenceContractError('FACIAL_PROVENANCE_COVERAGE_FAIL')
    if m.get('exact_sequence_lighting_matches') != n:
        raise EvidenceContractError('LIGHTING_PROVENANCE_COVERAGE_FAIL')
    if m.get('windows_with_3d') != m.get('pulse_method_windows'):
        raise EvidenceContractError('PULSE_GEOMETRY_COVERAGE_FAIL')
    if report.get('scientific_interpretation', {}).get('causation') != 'NOT_ESTABLISHED':
        raise EvidenceContractError('UNSUPPORTED_CAUSAL_CLAIM')
    return {'status':'PASS','contract':'PREVIOUSLY_VALIDATED_REPORT_REUSE',
            'source_integrity':report.get('evidence_integrity_status'),
            'causal_status':'NOT_ESTABLISHED'}


def govern_host_timing(case):
    """Validate preserved experimental timing against its colocated archive index.

    Hashes identify inspected bytes, not independent authentication of the probe.
    Missing/partial coverage is explicit; no raw image decoding is needed.
    """
    root = Path(case).expanduser().resolve(strict=True)
    require(root.is_dir(), 'Expected case directory')
    paths = list(root.glob('joint_*/kinect/*.loop_timing.ndjson'))
    if not paths:
        return {'status': 'NOT_ACQUIRED', 'GPUTrace': 'NOT_OBSERVED_FOR_THIS_SESSION'}
    require(len(paths) == 1, 'Ambiguous timing evidence')
    path = paths[0]
    index = path.parent / 'rgb_evidence' / 'frames.ndjson'
    manifest = index.parent / 'manifest.json'
    # Native recordings use frame_manifest.json in some versions.
    if not manifest.is_file():
        manifest = index.parent / 'frame_manifest.json'
    for p in (path, index, manifest):
        require(p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(root), 'Unsafe or missing timing source')
    def load_once(p):
        data = p.read_bytes()
        return data, {'path': str(p.resolve()), 'sha256': sha256(data).hexdigest(), 'bytes': len(data)}
    timing_bytes, timing_source = load_once(path)
    index_bytes, index_source = load_once(index)
    manifest_bytes, manifest_source = load_once(manifest)
    provenance = [timing_source, index_source, manifest_source]
    meta = json.loads(manifest_bytes)
    require(meta.get('status') == 'COMPLETE', 'Archive index not sealed')
    require(meta.get('index_sha256') == provenance[1]['sha256'], 'Frame index hash mismatch')
    entries = [json.loads(line) for line in index_bytes.splitlines()]
    require(len(entries) == meta.get('frames'), 'Frame index count mismatch')
    pairs = [(e['depth_seq'], e['color_seq']) for e in entries]
    require(len(set(pairs)) == len(pairs), 'Duplicate archive pairs')
    positions = {pair: i for i, pair in enumerate(pairs)}
    rows = [json.loads(line) for line in timing_bytes.splitlines()]
    require(bool(rows), 'Empty timing evidence')
    previous = -1
    previous_end = -1
    for row in rows:
        require(type(row.get('duplicate')) is bool, 'Missing duplicate flag')
        pair = (row.get('depth_seq'), row.get('color_seq'))
        require(all(type(x) is int and x >= 0 for x in pair) and pair in positions, 'Unmatched timing sequence')
        pos = positions[pair]
        require(pos > previous, 'Timing sequence order or duplicate mismatch')
        previous = pos
        fields = ['read_start_ns', 'read_end_ns', 'writer_start_ns', 'writer_end_ns', 'depth_end_ns']
        if not row['duplicate']:
            fields += ['pose_start_ns']
            require((row.get('resize_end_ns') is None) == (row.get('predict_end_ns') is None), 'Incomplete prediction timing')
            if row.get('resize_end_ns') is not None:
                fields += ['resize_end_ns', 'predict_end_ns']
            fields += ['pose_end_ns', 'roi_end_ns', 'estimator_end_ns', 'loop_end_ns']
        stamps = [row.get(f) for f in fields]
        require(all(type(x) is int and x >= 0 for x in stamps), 'Invalid timing timestamp')
        require(stamps == sorted(stamps) and stamps[0] >= previous_end, 'Host timing order violation')
        previous_end = stamps[-1]
    from .frametrace_timing import summarize_timing
    return {'status': 'HOST_TIMING_RECONCILED', 'coverage': 'FULL' if len(rows) == len(entries) else 'PARTIAL',
            'timed_rows': len(rows), 'archive_rows': len(entries), 'provenance': provenance,
            'clock': 'HOST_MONOTONIC_NS', 'GPUTrace': 'NOT_OBSERVED_FOR_THIS_SESSION',
            'measurements': summarize_timing(rows), 'source_policy': 'READ_ONLY'}
