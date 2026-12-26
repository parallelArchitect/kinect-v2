"""KinectTrace cross-instrument forensic correlation (read-only, dataset-neutral).

Accepts outputs of independently callable instruments. No hardware, USB-loss,
exposure, GPU-performance, or causal diagnosis is inferred from RGB gaps.
"""
from __future__ import annotations
from bisect import bisect_right
from collections import Counter
import hashlib
import json
from pathlib import Path
from typing import Mapping

SCHEMA = 'kinecttrace_cross_instrument_v1'


def _require(value, message):
    if not value:
        raise ValueError(message)


def source_digest(path):
    p = Path(path)
    h = hashlib.sha256()
    with p.open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            h.update(block)
    return {'path':str(p.resolve()), 'sha256':h.hexdigest(), 'bytes':p.stat().st_size}


def _stage(status, observations=None, limitations=None, source=None):
    return {'status':status, 'observations':observations or {},
            'limitations':limitations or [], 'source':source}


def _optional_instrument(payload, name):
    if payload is None:
        return _stage('NOT_OBSERVED', limitations=[f'No {name} evidence supplied; cannot assert {name} was healthy or faulty.'])
    if not isinstance(payload, Mapping):
        raise TypeError(f'{name} must be a parsed evidence report mapping')
    return _stage('SOURCE_REPORT_PRESENT', source=payload.get('source') or payload.get('sources'),
                  observations={'instrument':payload.get('instrument') or payload.get('schema'),
                                'report_supplied':True},
                  limitations=[f'{name} report requires source-specific clock/sequence reconciliation before fault attribution.'])


def _lighting_instrument(lighting):
    if lighting is None:
        return _stage('NOT_OBSERVED',limitations=['No LightingTrace output supplied.'])
    if not isinstance(lighting, Mapping):
        raise TypeError('lighting must be a LightingTrace/SDK result mapping')
    return _stage('SOURCE_REPORT_PRESENT', source=lighting.get('timeline_jsonl'),
                  observations={'full_rgb_bytewise_sha256':lighting.get('full_rgb_bytewise_sha256'),
                                'exact_forehead_roi_frames':lighting.get('exact_forehead_roi_frames'),
                                'whole_image_luma_time_series_std':lighting.get('whole_image_luma_time_series_std'),
                                'forehead_roi_luma_time_series_std':lighting.get('forehead_roi_luma_time_series_std')},
                  limitations=['RGB encoded luma is not lux; no measured exposure or camera low-light flag.'])


def correlate(pulse: Mapping, frametrace: Mapping, *, lighting: Mapping | None = None,
              usb: Mapping | None = None, gpu: Mapping | None = None,
              recorder: Mapping | None = None, window_duration_s: float = 20.0):
    """Evidence-linked interval correlation. The timebase is host arrival.

    PulseTrace `window_measurements` windows and FrameTrace `gap_events` must
    refer to the SAME recording and monotonic-clock domain. Gaps are counted
    at their *next-delivered-frame* boundary; not claimed to measure missing
    camera exposures or USB transfers. The width is user-configured or sourced
    by the caller from the estimator; never inferred from BPM data.
    """
    _require(isinstance(pulse,Mapping) and isinstance(frametrace,Mapping), 'Pulse and FrameTrace source reports required')
    record=pulse.get('run') or pulse.get('recording')
    _require(record and record == frametrace.get('recording'), 'Mismatched or unnamed recording')
    _require(float(window_duration_s)>0, 'Window duration must be positive')
    raw=frametrace.get('gap_events')
    _require(isinstance(raw,list),'FrameTrace gap_events required')
    gaps=sorted(raw,key=lambda g:int(g['next_host_monotonic_ns']))
    times=[int(g['next_host_monotonic_ns']) for g in gaps]
    _require(all(b>a for a,b in zip(times,times[1:])), 'Duplicate or nonmonotonic gap timestamps')
    windows=pulse.get('window_measurements')
    _require(isinstance(windows,list) and windows,'PulseTrace window_measurements required')
    width_ns=round(float(window_duration_s)*1e9)
    rows=[]
    for row in windows:
        end=int(row['source_window_end_monotonic_ns']); start=end-width_ns
        left=bisect_right(times,start);right=bisect_right(times,end)
        matched=gaps[left:right]
        rows.append({'window':int(row['window']), 'start_monotonic_ns':start,
                     'end_monotonic_ns':end,'kinect_bpm':row.get('kinect_bpm'),
                     'vibeat_window_mean_bpm':row.get('vibeat_window_mean_bpm'),
                     'abs_error_bpm':row.get('abs_error_bpm'),
                     'delivered_rgb_sequence_discontinuities_in_window':len(matched),
                     'skipped_color_sequence_ids_in_window':sum(int(g['skipped_color_sequence_ids']) for g in matched),
                     'sequence_gap_next_frame_indices':[int(g['next_frame_index']) for g in matched],
                     'timing_domain':'HOST_CAPTURE_RETURN_MONOTONIC'})
    first_gap= max(gaps,key=lambda g:int(g['elapsed_host_ms'])) if gaps else None
    major_interval=None
    # A max interarrival can occur without a sequence gap; examine all frames
    # by using dedicated FrameTrace max field, not just gap entries.
    if frametrace.get('host_interarrival_ms_max') is not None:
        major_interval={'maximum_observed_delivered_frame_interval_ms':frametrace['host_interarrival_ms_max'],
                        'timestamp_semantics':'HOST_CAPTURE_RETURN_MONOTONIC',
                        'paired_frame_identity':'REQUIRES_FRAME_INDEX_IF_NOT_IN_GAP_EVENTS'}
        if first_gap and abs(float(first_gap['elapsed_host_ms'])-float(frametrace['host_interarrival_ms_max']))<1e-4:
            major_interval.update({'paired_frame_identity':'IN_GAP_EVENTS', 'frame_index_before':first_gap['previous_frame_index'],
                    'frame_index_after':first_gap['next_frame_index'],
                    'color_seq_before':first_gap['previous_color_seq'],
                    'color_seq_after':first_gap['next_color_seq'],
                    'interval_start_monotonic_ns':first_gap['previous_host_monotonic_ns'],
                    'interval_end_monotonic_ns':first_gap['next_host_monotonic_ns']})
    stages={'rgb_delivery':_stage('OBSERVED_DERIVED', {
                'archived_frames':frametrace.get('rgb_frames_archived'),
                'sequence_discontinuities':frametrace.get('color_sequence_gap_count'),
                'skipped_color_sequence_ids':frametrace.get('color_sequence_ids_skipped'),
                'max_host_interarrival_ms':frametrace.get('host_interarrival_ms_max')},
                ['Sequence gaps reflect delivered frames, not necessarily dropped frames or USB losses.'],
                frametrace.get('source_frame_index_sha256')),
            'lighting':_lighting_instrument(lighting),
            'usb':_optional_instrument(usb,'USB'), 'gpu':_optional_instrument(gpu,'GPU'),
            'recorder':_optional_instrument(recorder,'recorder queue/backlog')}
    # A frequency jump cannot be attributed to a gap if no gap was observed
    # during the specific 20-s trailing window, even if other windows had gaps.
    transition_reviews=[]
    review=pulse.get('pulse_trace_spectral_review') or {}
    for f in review.get('forehead_green_findings',[]):
        after=f.get('after') or {}
        ts=after.get('time_s')
        if ts is None:continue
        target=int(round(float(ts)*1e9))
        associated=min(rows,key=lambda r:abs(r['end_monotonic_ns']-target))
        if abs(associated['end_monotonic_ns']-target)>1_000_000_000:
            transition_reviews.append({'transition_bpm':f.get('delta_bpm'),'alignment':'UNRESOLVED_CLOCK_OR_WINDOW',
                                       'matched_window':None})
        else:
            transition_reviews.append({'transition_bpm':f.get('delta_bpm'),
                'after_time_s':ts, 'matched_window':associated['window'],
                'delivered_rgb_sequence_discontinuities_in_window':associated['delivered_rgb_sequence_discontinuities_in_window'],
                'skipped_color_sequence_ids_in_window':associated['skipped_color_sequence_ids_in_window'],
                'alignment':'HOST_TIME_NEAREST_RECORDED_WINDOW_END',
                'interpretation':'NO_GAP_IN_WINDOW_DOES_NOT_EXCLUDE_USB_ERRORS' if associated['delivered_rgb_sequence_discontinuities_in_window']==0 else 'TEMPORAL_ASSOCIATION_ONLY'})
    return {'schema':SCHEMA,'recording':record, 'status':'OBSERVATIONAL_COMPLETE',
            'source_contract':{'window_duration_seconds':float(window_duration_s),
                'pulse_clock':'HOST_MONOTONIC_FROM_SOURCE',
                'frame_clock':'HOST_CAPTURE_RETURN_MONOTONIC',
                'native_exposure_timestamp':'NOT_OBSERVED'},
            'stages':stages,'max_interval':major_interval,
            'pulse_windows':rows, 'spectral_transition_reviews':transition_reviews,
            'dispositions':{'usb_root_cause':'UNDETERMINED', 'gpu_root_cause':'UNDETERMINED',
                            'lighting_root_cause':'UNDETERMINED', 'recording_root_cause':'UNDETERMINED'},
            'interpretation':'No causal attribution without independent stage evidence and reconciled clocks.'}


def save_report(report, destination, *, source_directories=()):
    output=Path(destination).expanduser().resolve()
    for source in source_directories:
        if output.is_relative_to(Path(source).expanduser().resolve()):
            raise ValueError('Refusing to write derived output inside original evidence directory')
    if output.exists():raise FileExistsError(output)
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(report,indent=2,sort_keys=True)+'\n',encoding='utf8')
    return output
