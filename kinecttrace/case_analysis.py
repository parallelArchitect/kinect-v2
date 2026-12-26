"""KinectTrace Core: comparative, evidence-grounded case investigator.

This is deterministic cross-instrument *interpretation*, not causal inference.
Consumes Core-governed reports and independent PulseTrace API results. Does not
recompute or change V7. No ML, agents, camera access, or source writes.
"""
from __future__ import annotations
from collections import Counter
from hashlib import sha256
from pathlib import Path
import json
import math
import statistics

class CaseError(ValueError):
    pass

def _need(ok, why):
    if not ok: raise CaseError(why)

def _float(row, name):
    v = row.get(name)
    if v is None: return None
    _need(isinstance(v,(float,int)) and not isinstance(v,bool) and math.isfinite(float(v)), f'Invalid {name}')
    return float(v)

def _read(path):
    p=Path(path).expanduser().resolve(strict=True)
    return json.loads(p.read_text(encoding='utf-8'))

def _hash(path):
    h=sha256()
    with Path(path).open('rb') as fp:
        for chunk in iter(lambda:fp.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()

def verify_case(run, governed_path, examiner_path):
    """Validate published Core artifacts AND current source index before analysis."""
    run=Path(run).expanduser().resolve(strict=True)
    gov_path=Path(governed_path).expanduser().resolve(strict=True)
    examiner=_read(examiner_path)
    gov=_read(gov_path)
    _need(run.is_dir(), 'Missing original recording directory')
    _need(not gov_path.is_relative_to(run), 'Report resides within original evidence')
    _need(gov.get('recording')==run.name and examiner.get('recording')==run.name,'Recording identity mismatch')
    _need(gov.get('status')=='SOURCE_RECONCILIATION_PASS' and not gov.get('same_metric_contradictions'), 'Source reconciliation unaccepted')
    _need(examiner.get('status')=='ACCEPTED_MEASUREMENTS_ONLY' and not examiner.get('same_metric_contradictions'),'Examiner report is not accepted')
    _need(examiner.get('governor_report_sha256')==_hash(gov_path),'Examiner-to-governor hash mismatch')
    idx=run/'kinect/rgb_evidence/frames.ndjson'
    actual=_hash(idx)
    _need(actual==gov['verified_source_index']['sha256']==examiner.get('source_index_sha256'),'Original index SHA256 mismatch')
    _need(len(examiner['measurements'])==examiner['claim_count'],'Claim count mismatch')
    # Must audit typed measurements, not trust a PASS string alone.
    from .measurement_contracts import audit_governor_report
    audit=audit_governor_report(gov)
    _need(audit['status']=='MEASUREMENT_CONTRACT_PASS','Failed independent measurement audit')
    _need(audit['examiner_measurements']==examiner['measurements'],'Published measurements differ from current contract audit')
    return gov, {'index_sha256':actual, 'governor_sha256':_hash(gov_path),
                 'claim_count':examiner['claim_count'],'source_integrity_scope':examiner.get('integrity_scope')}

def _pulse_case(gov, pulse):
    _need((pulse.get('run') or pulse.get('recording'))==gov['recording'],'PulseTrace recording mismatch')
    rows=pulse.get('window_measurements')
    _need(isinstance(rows,list) and rows,'PulseTrace windows absent')
    gmap={int(r['window']):r for r in gov['window_reconciliation']}
    _need(len(gmap)==len(gov['window_reconciliation']) and len(gmap)==len(rows),'Pulse/governor window population mismatch')
    result=[]
    for r in rows:
        w=int(r['window']); _need(w in gmap,f'Pulse window {w} absent from governor')
        g=gmap[w]
        _need(int(r['source_window_end_monotonic_ns'])==g['source_window_end_monotonic_ns'],f'Window {w} clock mismatch')
        err=_float(r,'abs_error_bpm')
        if err is None:
            # Missing is missing: it is not zero error.
            pass
        _need(err is None or err>=0,'Negative absolute pulse error')
        result.append({'window':w,'end_host_monotonic_ns':g['end_host_monotonic_ns'],
                       'kinect_bpm':_float(r,'kinect_bpm'),
                       'reference_bpm':_float(r,'vibeat_window_mean_bpm'),
                       'absolute_error_bpm':err,
                       'color_sequence_discontinuity_events':g['color_sequence_discontinuity_events'],
                       'skipped_color_sequence_ids':g['skipped_color_sequence_ids'],
                       'optical_archive_index_nonadjacency_events':g['optical_sample_archive_index_nonadjacency_events'],
                       'optical_samples':g['optical_samples_in_window']})
    return sorted(result,key=lambda r:r['window'])

def _stats(rows):
    errors=[r['absolute_error_bpm'] for r in rows if r['absolute_error_bpm'] is not None]
    return {'total_windows':len(rows),'reference_valid_windows':len(errors),
            'reference_missing_windows':len(rows)-len(errors),
            'window_mean_absolute_error_bpm':round(statistics.mean(errors),6) if errors else None,
            'window_median_absolute_error_bpm':round(statistics.median(errors),6) if errors else None,
            'worst_window':max((r for r in rows if r['absolute_error_bpm'] is not None),key=lambda x:x['absolute_error_bpm'],default=None)}

def _contrast(a,b,metric):
    # Strictly observational; windows overlap and are not independent trials.
    valid=[(r[metric],r['absolute_error_bpm']) for r in a+b if r['absolute_error_bpm'] is not None]
    distinct={x for x,_ in valid}
    if len(distinct)<2: return {'status':'NO_METRIC_VARIATION','different_values':len(distinct)}
    groups={str(k):[err for value,err in valid if value==k] for k in sorted(distinct)}
    # Report only exact observed strata, not a model of causation.
    return {'status':'DESCRIPTIVE_ONLY_OVERLAPPING_WINDOWS',
            'metric':metric,'groups':{k:{'n':len(v),'mean_absolute_error_bpm':round(statistics.mean(v),5)} for k,v in groups.items()},
            'limitation':'Overlapping pulse windows, confounding and shared sequence gaps preclude causal attribution.'}

def compare_cases(run_a, governor_a, examiner_a, pulse_a,
                  run_b, governor_b, examiner_b, pulse_b):
    ga,pa=verify_case(run_a,governor_a,examiner_a)
    gb,pb=verify_case(run_b,governor_b,examiner_b)
    _need(ga['recording']!=gb['recording'],'Expected independent recordings')
    a=_pulse_case(ga,pulse_a);b=_pulse_case(gb,pulse_b)
    sa,sb=_stats(a),_stats(b)
    ca,cb=ga['counts'],gb['counts']
    findings=[]
    def add(code,classification,message,support):
        findings.append({'id':code,'classification':classification,'finding':message,'evidence':support})
    if ca['skipped_color_sequence_ids']==cb['skipped_color_sequence_ids']:
        add('SEQUENCE_EQUAL','OBSERVED','Both recordings have the same total skipped camera color IDs.',
            {'recording_a':ca['skipped_color_sequence_ids'],'recording_b':cb['skipped_color_sequence_ids'],
             'implication':'This aggregate count cannot by itself distinguish the two recordings.'})
    if sa['window_mean_absolute_error_bpm'] is not None and sb['window_mean_absolute_error_bpm'] is not None:
        ae,be=sa['window_mean_absolute_error_bpm'],sb['window_mean_absolute_error_bpm']
        add('PULSE_ERROR_DIFFERENCE','DERIVED',f'Window-mean pulse absolute error differs: {ae:.3f} vs {be:.3f} BPM.',
            {'difference_a_minus_b_bpm':round(ae-be,6),'method':'Mean of per-window absolute errors with reference available; overlapping windows; not session-level MAE.'})
    # Link the independently identified longest acquisition stall to actual
    # pulse analysis windows, without calling it a cause.
    stall_reviews=[]
    for label,gov,rows in [('A',ga,a),('B',gb,b)]:
        longest=gov.get('largest_interval')
        if longest:
            next_ts=int(longest['next_host_monotonic_ns'])
            matches=[r for r in gov['window_reconciliation'] if r['start_host_monotonic_ns']<next_ts<=r['end_host_monotonic_ns']]
            errors={r['window']:r['absolute_error_bpm'] for r in rows}
            stall_reviews.append({'recording':label,'max_interarrival_ms':longest['elapsed_ms'],
                'before_archive_index':longest['prior_archive_index'], 'after_archive_index':longest['next_archive_index'],
                'after_host_monotonic_ns':next_ts,
                'overlapping_pulse_windows':[{'window':r['window'],'absolute_error_bpm':errors[r['window']]} for r in matches],
                'assessment':'CO_OCCURRENCE_ONLY_NOT_CAUSAL'})
    if stall_reviews:
        add('MAX_INTERVAL_ALIGNMENT','DERIVED','Longest RGB delivery stalls were aligned to the actual pulse-analysis intervals.',
            {'events':stall_reviews})
    transitions=[]
    for label,gov,rows in [('A',ga,a),('B',gb,b)]:
        lookup={r['window']:r for r in rows}
        for t in gov.get('green_transitions',[]):
            w=t.get('aligned_window')
            found=lookup.get(w) if w is not None else None
            transitions.append({'recording':label,'window':w,'delta_bpm':t.get('delta_bpm'),
                'alignment':t.get('alignment_status'),'absolute_error_bpm':found['absolute_error_bpm'] if found else None,
                'color_sequence_discontinuity_events':t.get('color_sequence_discontinuities'),
                'archive_index_nonadjacency_events':t.get('optical_sample_archive_index_nonadjacency_events')})
    if transitions:
        add('PULSE_TRANSITIONS','OBSERVED','PulseTrace frequency transitions were aligned to independently reconciled frame windows.',
            {'events':transitions,'limitation':'Temporal co-occurrence alone does not establish which process caused a pulse estimate change.'})
    coverage={'camera_sequence':'VERIFIED_SOURCE_INDEX','host_interarrival':'VERIFIED_SOURCE_INDEX',
              'pulse_reference':'INDEPENDENT_PULSETRACE_API','lighting':'NOT_EXAMINED_IN_THIS_ANALYSIS',
              'native_usb_transfers':'NOT_OBSERVED','gpu_processing':'NOT_OBSERVED',
              'sensor_exposure':'NOT_OBSERVED','human_motion':'NOT_EXAMINED_IN_THIS_ANALYSIS'}
    add('ROOT_CAUSE','UNDETERMINED','No causal explanation of pulse error established by this evidence set.',
        {'missing_independent_stages':['native USB transfer diagnostics','GPU processing timing','motion/context examination','verified aligned lighting measurements']})
    return {'schema':'kinecttrace.core_comparative_investigation.v1',
            'status':'EVIDENCE_BACKED_COMPARISON_COMPLETE_NOT_CAUSAL_DIAGNOSIS',
            'recordings':{'A':{'recording':ga['recording'],'provenance':pa,'frame_counts':ca,'pulse':sa},
                          'B':{'recording':gb['recording'],'provenance':pb,'frame_counts':cb,'pulse':sb}},
            'pulse_windows':{'A':a,'B':b},'transitions':transitions,'max_interval_alignment':stall_reviews,
            'cross_window_association':_contrast(a,b,'color_sequence_discontinuity_events'),
            'findings':findings,'instrument_coverage':coverage,
            'limits':['Source frame index rehashed and contracts reaudited; full RGB frame bytes not rehashed in this invocation.',
                      'The compared windows overlap; differences are descriptive, not independent-trial statistical tests.',
                      'No exposure, lighting, USB, GPU, motion or glasses causation is claimed.']}

def render_text(report):
    r=report['recordings'];a=r['A'];b=r['B']
    def fmt(v):return 'NOT_OBSERVED' if v is None else f'{v:.3f}'
    lines=['KINECTTRACE — FORENSIC COMPARATIVE FINDINGS',
        f"A {a['recording']}  |  B {b['recording']}",
        f"Pulse mean absolute error (window-based): A {fmt(a['pulse']['window_mean_absolute_error_bpm'])} vs B {fmt(b['pulse']['window_mean_absolute_error_bpm'])} BPM",
        f"Reference-valid pulse windows: A {a['pulse']['reference_valid_windows']} vs B {b['pulse']['reference_valid_windows']}",
        f"Camera color discontinuities: A {a['frame_counts']['color_sequence_discontinuities']} vs B {b['frame_counts']['color_sequence_discontinuities']}",
        f"Camera color IDs skipped: A {a['frame_counts']['skipped_color_sequence_ids']} vs B {b['frame_counts']['skipped_color_sequence_ids']}",
        f"Longest delivered RGB interval: A {fmt(a['frame_counts']['largest_host_interarrival_ms'])} vs B {fmt(b['frame_counts']['largest_host_interarrival_ms'])} ms",
        'FINDINGS:']
    for f in report['findings']:
        lines.append(f"  [{f['classification']}] {f['id']}: {f['finding']}")
    for label in ('A','B'):
        worst=r[label]['pulse']['worst_window']
        if worst:
            lines.append(f"  WORST_REFERENCE_WINDOW {label}: window={worst['window']} abs_error_bpm={worst['absolute_error_bpm']:.3f} color_sequence_events={worst['color_sequence_discontinuity_events']} archived_index_nonadjacency={worst['optical_archive_index_nonadjacency_events']}")
    for event in report['max_interval_alignment']:
        lines.append(f"  LONGEST_RGB_STALL {event['recording']}: {event['max_interarrival_ms']} ms; associated_window_errors={event['overlapping_pulse_windows']}")
    for event in report['transitions']:
        lines.append(f"  TRANSITION {event['recording']} window={event['window']} delta_bpm={event['delta_bpm']} error_bpm={event['absolute_error_bpm']} color_sequence_events={event['color_sequence_discontinuity_events']} archive_nonadjacency={event['archive_index_nonadjacency_events']}")
    lines+=['CAUSAL STATUS: UNDETERMINED. Sequence skips do NOT establish USB loss.',
            'EVIDENCE SCOPE: Index hashes + Core report linkage + typed contract audit verified; RGB frame bytes not rehashed here.']
    return '\n'.join(lines)+'\n'

def publish(report, output, run_dirs):
    p=Path(output).expanduser().resolve()
    for run in run_dirs:
        _need(not p.is_relative_to(Path(run).expanduser().resolve()),'Refusing to write inside original evidence')
    _need(not p.exists() and not p.with_suffix('.txt').exists(),'Refusing to overwrite existing report')
    p.parent.mkdir(parents=True,exist_ok=True)
    raw=(json.dumps(report,indent=2,sort_keys=True,allow_nan=False)+'\n').encode()
    txt=render_text(report).encode()
    try:
        with p.open('xb') as fp:fp.write(raw)
        with p.with_suffix('.txt').open('xb') as fp:fp.write(txt)
    except BaseException:
        p.unlink(missing_ok=True);p.with_suffix('.txt').unlink(missing_ok=True)
        raise
    return p
