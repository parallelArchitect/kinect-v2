"""KinectTrace examiner-grade reporting for evidence-validated comparative cases.

Does not alter instrument algorithms, infer unsupported causes, or modify sources.
The generator accepts ONLY a report returned by verified compare_cases().
"""
from __future__ import annotations
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
from html import escape
from pathlib import Path
import json
import math
import os
import statistics

SCHEMA='kinecttrace.examiner_case_report.v1'

class ReportError(ValueError): pass

def require(value, message):
    if not value: raise ReportError(message)

def fmt(value, digits=3):
    if value is None: return 'NOT OBSERVED'
    return f'{value:,.{digits}f}' if isinstance(value,float) else str(value)

def percent(x, y):
    return None if y==0 else round(100*x/y,3)

def _top(rows, key, n=5):
    valid=[r for r in rows if r.get(key) is not None]
    return sorted(valid,key=lambda r:(-r[key],r['window']))[:n]

def _stats(rows, key):
    values=[float(r[key]) for r in rows if r.get(key) is not None]
    return {'n':len(values), 'median':round(statistics.median(values),4) if values else None,
            'min':round(min(values),4) if values else None,'max':round(max(values),4) if values else None}

def assemble(case):
    require(case.get('schema')=='kinecttrace.core_comparative_investigation.v1','Expected verified comparative Core output')
    require(case.get('status')=='EVIDENCE_BACKED_COMPARISON_COMPLETE_NOT_CAUSAL_DIAGNOSIS','Case not accepted')
    require(isinstance(case.get('recordings'),dict) and isinstance(case.get('pulse_windows'),dict),'Missing case evidence')
    reports=case['recordings']; windows=case['pulse_windows']
    require(set(reports)=={'A','B'} and set(windows)=={'A','B'},'Expected two verified recording inputs')
    for label in ('A','B'):
        p=reports[label]['provenance']
        require(isinstance(p.get('index_sha256'),str) and len(p['index_sha256'])==64,'No verified index hash')
        require(isinstance(p.get('governor_sha256'),str) and len(p['governor_sha256'])==64,'No verified Core hash')
        require(len(windows[label])==reports[label]['pulse']['total_windows'],'Window count inconsistency')
        require(reports[label]['pulse']['reference_valid_windows']==sum(r.get('absolute_error_bpm') is not None for r in windows[label]),'Reference coverage inconsistent')
    a,b=reports['A'],reports['B']
    ae,be=a['pulse']['window_mean_absolute_error_bpm'],b['pulse']['window_mean_absolute_error_bpm']
    skipped_a=a['frame_counts']['skipped_color_sequence_ids']
    skipped_b=b['frame_counts']['skipped_color_sequence_ids']
    findings=[]
    def add(id_,classification,title,assessment,evidence,limitation=None):
        findings.append({'id':id_,'classification':classification,'title':title,'assessment':assessment,'evidence':evidence,'limitation':limitation})
    if ae is not None and be is not None:
        add('PULSE_ACCURACY_DIVERGENCE','DERIVED','Large difference in reference-based optical pulse error',
            f'Run A mean absolute window error {ae:.3f} BPM; Run B {be:.3f} BPM; difference A−B {ae-be:+.3f} BPM.',
            {'A_reference_valid_windows':a['pulse']['reference_valid_windows'],
             'B_reference_valid_windows':b['pulse']['reference_valid_windows'],
             'method':'Arithmetic mean of absolute errors in reference-valid overlapping analysis windows'},
            'Overlapping windows are not independent trials. Difference is descriptive, not causal.')
    else:
        add('PULSE_REFERENCE_COVERAGE','UNDETERMINED','Insufficient reference for complete pulse accuracy comparison',
            'At least one recording lacks validated reference-comparable windows.',{'A':ae,'B':be})
    if skipped_a==skipped_b:
        add('SEQUENCE_SKIPS_NOT_DISCRIMINATIVE','DERIVED','Equal cumulative skipped camera color IDs',
            f'Each run skipped {skipped_a} color sequence IDs; the aggregate skipped-ID count does not distinguish the runs.',
            {'A_skipped_camera_color_ids':skipped_a,'B_skipped_camera_color_ids':skipped_b},
            'Camera sequence skips are not measurements of USB transfer failures.')
    else:
        add('SEQUENCE_SKIP_DIFFERENCE','OBSERVED','Camera sequence skips differ',
            f'Run A {skipped_a} skipped IDs, Run B {skipped_b}.',{'A_skips':skipped_a,'B_skips':skipped_b},
            'Does not establish root cause or USB loss.')
    for label in ('A','B'):
        rows=windows[label]
        worst=_top(rows,'absolute_error_bpm',3)
        if worst:
            add(f'{label}_WORST_REFERENCE_WINDOWS','OBSERVED',f'Largest verified pulse errors in run {label}',
                'Highest absolute-error windows are shown with independently reconciled sequence counters.',
                {'recording':reports[label]['recording'],'windows':worst},
                'Sequence events counted in a 20-second window do not individually identify why a frequency estimate changed.')
        transitions=[t for t in case.get('transitions',[]) if t.get('recording')==label]
        if transitions:
            add(f'{label}_PULSE_TRANSITIONS','DERIVED',f'Pulse frequency discontinuities in run {label}',
                f'{len(transitions)} identified PulseTrace transitions aligned to preserved frame windows.',
                {'recording':reports[label]['recording'],'transitions':transitions},
                'Time-alignment establishes co-occurrence, not direction of causation.')
    for event in case.get('max_interval_alignment',[]):
        label=event['recording']
        err=[r['absolute_error_bpm'] for r in event.get('overlapping_pulse_windows',[]) if r.get('absolute_error_bpm') is not None]
        add(f'{label}_RGB_STALL','DERIVED',f'Longest RGB delivery interval in run {label}',
            f"Interval {fmt(event['max_interarrival_ms'])} ms; {len(event.get('overlapping_pulse_windows',[]))} overlapping pulse windows; window errors " +
            (f'{min(err):.3f}–{max(err):.3f} BPM' if err else 'not observed') + '.',
            {'recording':reports[label]['recording'],'before_archive_index':event.get('before_archive_index'),
             'after_archive_index':event.get('after_archive_index'),
             'after_host_monotonic_ns':event.get('after_host_monotonic_ns'),
             'overlapping_pulse_windows':event.get('overlapping_pulse_windows',[])},
            'A delivery stall is not proof of USB loss or the cause of an optical frequency change.')
    add('CAUSAL_ATTRIBUTION','UNDETERMINED','Root cause not established',
        'The available verified instruments establish acquisition and optical differences, but do not identify a causal mechanism.',
        {'missing_independent_measurements':{k:v for k,v in case.get('instrument_coverage',{}).items() if v in ('NOT_OBSERVED','NOT_EXAMINED_IN_THIS_ANALYSIS')}},
        'Do not attribute failures to glasses, lighting, motion, GPU, USB, or sensor hardware without appropriate evidence.')
    summaries={}
    for label in ('A','B'):
        r=reports[label];rows=windows[label]
        valid=r['pulse']['reference_valid_windows']
        summaries[label]={
            'recording':r['recording'],'verified_index_sha256':r['provenance']['index_sha256'],
            'governor_report_sha256':r['provenance']['governor_sha256'],
            'verified_claims':r['provenance']['claim_count'],
            'source_integrity_scope':r['provenance']['source_integrity_scope'],
            'window_mae_bpm':r['pulse']['window_mean_absolute_error_bpm'],
            'window_median_absolute_error_bpm':r['pulse']['window_median_absolute_error_bpm'],
            'valid_reference_windows':valid,'all_windows':r['pulse']['total_windows'],
            'reference_coverage_pct':percent(valid,r['pulse']['total_windows']),
            'sequence_discontinuity_events':r['frame_counts']['color_sequence_discontinuities'],
            'skipped_color_sequence_ids':r['frame_counts']['skipped_color_sequence_ids'],
            'max_rgb_interarrival_ms':r['frame_counts']['largest_host_interarrival_ms'],
            'per_window_color_discontinuities':_stats(rows,'color_sequence_discontinuity_events'),
            'top_error_windows':_top(rows,'absolute_error_bpm'),
            'top_skipped_sequence_windows':_top(rows,'skipped_color_sequence_ids'),
        }
    return {'schema':SCHEMA,'case_type':'COMPARATIVE_PULSE_ACQUISITION_FORENSICS',
            'status':'ACCEPTED_OBSERVATIONS_CAUSE_UNDETERMINED',
            'methodology':'Existing PulseTrace measurement API; independently reconciled FrameTrace index; Core contract validation; direct window and timestamp alignment.',
            'summary':summaries,'findings':findings,
            'instrument_coverage':case.get('instrument_coverage',{}),
            'transition_events':case.get('transitions',[]),
            'interval_events':case.get('max_interval_alignment',[]),
            'window_evidence':windows,
            'source_report_schema':case['schema'],
            'limitations':list(case.get('limits',[]))+[
                'No assumption that native USB or GPU logs belong to either recording unless recording identity and clocks are verified.',
                'No full-frame RGB content was independently rehashed during this examination.',
                'A passing contract is not evidence that an instrument identifies an optical error cause.'
            ]}

CSS='''body{margin:0;background:#f0f3f7;color:#172638;font:15px/1.55 system-ui,sans-serif}main{max-width:1060px;margin:28px auto;padding:32px;background:white;box-shadow:0 6px 24px #d7dce2}h1{font-size:28px}h2{margin-top:35px;padding-bottom:7px;border-bottom:2px solid #1c587c}h3{margin-bottom:4px}.eyebrow{color:#387394;text-transform:uppercase;letter-spacing:.14em;font-weight:700}table{border-collapse:collapse;width:100%;margin:16px 0}th,td{border:1px solid #dae0e9;padding:9px;vertical-align:top;text-align:left}th{background:#e8f0f5}.state{background:#fff2d7;padding:11px;border-left:4px solid #d29b2b}.finding{border-left:4px solid #1b638b;background:#f7fafc;margin:14px 0;padding:14px}.finding.unknown{border-color:#b77828}.tag{font-size:12px;letter-spacing:.04em;font-weight:700}.small{font-size:12px;color:#56697a}code{overflow-wrap:anywhere}ul{padding-left:24px}@media print{body{background:white}main{margin:0;box-shadow:none;padding:0}.finding{break-inside:avoid}}'''

def _cell(s): return escape(fmt(s))
def _table(headers, rows):
    return '<table><thead><tr>'+''.join('<th>'+escape(str(h))+'</th>' for h in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+_cell(v)+'</td>' for v in row)+'</tr>' for row in rows)+'</tbody></table>'

def render_html(r):
    a,b=r['summary']['A'],r['summary']['B']
    cards=_table(['Measurement','Run A','Run B'],[
        ('Recording',a['recording'],b['recording']),
        ('Window MAE (BPM)',a['window_mae_bpm'],b['window_mae_bpm']),
        ('Median absolute error (BPM)',a['window_median_absolute_error_bpm'],b['window_median_absolute_error_bpm']),
        ('Reference-valid / total windows',f"{a['valid_reference_windows']} / {a['all_windows']}",f"{b['valid_reference_windows']} / {b['all_windows']}"),
        ('Camera color-sequence discontinuities',a['sequence_discontinuity_events'],b['sequence_discontinuity_events']),
        ('Skipped camera color-sequence IDs',a['skipped_color_sequence_ids'],b['skipped_color_sequence_ids']),
        ('Longest delivered RGB interval (ms)',a['max_rgb_interarrival_ms'],b['max_rgb_interarrival_ms']),
        ('Core-verified claims',a['verified_claims'],b['verified_claims'])])
    findings=[]
    for f in r['findings']:
        cls='unknown' if f['classification']=='UNDETERMINED' else ''
        findings.append(f'<section class="finding {cls}"><div class="tag">{escape(f["classification"])} · {escape(f["id"])}</div>'+
            f'<h3>{escape(f["title"])}</h3><p>{escape(f["assessment"])}</p>'+
            (f'<p><strong>Limit:</strong> {escape(f["limitation"])}</p>' if f.get('limitation') else '')+
            '<details><summary>Exact supporting measurements / identifiers</summary><pre>'+escape(json.dumps(f['evidence'],indent=2,sort_keys=True))+'</pre></details></section>')
    coverage=_table(['Instrument / evidence','Status'],sorted(r['instrument_coverage'].items()))
    window_html=[]
    for label in ('A','B'):
        s=r['summary'][label]
        window_html.append(f'<h3>Run {label}: highest absolute pulse errors</h3>'+_table(['Window','Kinect BPM','Reference BPM','Absolute error BPM','Color-sequence events','Archive-index omissions'],[
            (w['window'],w['kinect_bpm'],w['reference_bpm'],w['absolute_error_bpm'],w['color_sequence_discontinuity_events'],w['optical_archive_index_nonadjacency_events']) for w in s['top_error_windows']]))
        window_html.append(f'<details><summary>Run {label}: all {len(r["window_evidence"][label])} pulse analysis windows</summary>'+_table(['Window','Host end monotonic ns','Error BPM','Color-sequence events','Skipped color IDs','Archive-index omissions'],[
            (w['window'],w['end_host_monotonic_ns'],w['absolute_error_bpm'],w['color_sequence_discontinuity_events'],w['skipped_color_sequence_ids'],w['optical_archive_index_nonadjacency_events']) for w in r['window_evidence'][label]])+'</details>')
    hashes=_table(['Evidence','Run A','Run B'], [('Original RGB archive index SHA-256',a['verified_index_sha256'],b['verified_index_sha256']),('Governed report SHA-256',a['governor_report_sha256'],b['governor_report_sha256']),('RGB frame byte verification scope',a['source_integrity_scope'],b['source_integrity_scope'])])
    limits=''.join('<li>'+escape(x)+'</li>' for x in r['limitations'])
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">'
        '<title>KinectTrace | Forensic Examiner Report</title><style>'+CSS+'</style></head><body><main>'
        '<p class="eyebrow">KinectTrace / Core-verified forensic examination</p><h1>Comparative acquisition &amp; optical pulse examination</h1>'
        '<div class="state"><strong>Evidence accepted · Root cause UNDETERMINED</strong><br>Cross-instrument measurements are validated. No unsupported transport, GPU, motion, lighting, or glasses diagnosis is published.</div>'
        '<h2>Executive comparison</h2>'+cards+'<h2>Evidence-backed findings</h2>'+''.join(findings)
        +'<h2>Examiner window review</h2>'+''.join(window_html)+'<h2>Instrument coverage</h2>'+coverage
        +'<h2>Provenance &amp; evidence integrity</h2>'+hashes+'<p>'+escape(r['methodology'])+'</p>'
        +'<h2>Scope and limitations</h2><ul>'+limits+'</ul>'
        +'<footer class="small">Generated from individually validated measurement contracts. Original evidence is read-only. Machine-readable forensic findings accompany this HTML.</footer></main></body></html>')

def render_text(r):
    a,b=r['summary']['A'],r['summary']['B']
    lines=['KINECTTRACE — EXAMINER FORENSIC REPORT','STATUS: ACCEPTED EVIDENCE; CAUSAL ATTRIBUTION UNDETERMINED','',
        f"A: {a['recording']}",f"B: {b['recording']}",
        f"PULSE WINDOW MAE: A {fmt(a['window_mae_bpm'])} BPM / B {fmt(b['window_mae_bpm'])} BPM",
        f"REFERENCE-VALID WINDOWS: A {a['valid_reference_windows']}/{a['all_windows']} / B {b['valid_reference_windows']}/{b['all_windows']}",
        f"COLOR SEQUENCE DISCONTINUITIES: A {a['sequence_discontinuity_events']} / B {b['sequence_discontinuity_events']}",
        f"SKIPPED COLOR IDS: A {a['skipped_color_sequence_ids']} / B {b['skipped_color_sequence_ids']}",
        f"LONGEST HOST RGB INTERVAL: A {fmt(a['max_rgb_interarrival_ms'])} ms / B {fmt(b['max_rgb_interarrival_ms'])} ms",'','FORENSIC FINDINGS:']
    for f in r['findings']:
        lines+= [f"[{f['classification']}] {f['id']}: {f['assessment']}"]
        if f.get('limitation'):lines+=['  LIMIT: '+f['limitation']]
        lines+=['  EVIDENCE: '+json.dumps(f['evidence'],sort_keys=True,allow_nan=False)]
    lines+=['','SOURCE INTEGRITY:']
    for label in ('A','B'):
        s=r['summary'][label]
        lines+=[f"  {label} index SHA-256: {s['verified_index_sha256']}",f"  {label} governor SHA-256: {s['governor_report_sha256']}"]
    lines+=['','EVIDENCE COVERAGE:']+[f'  {k}: {v}' for k,v in sorted(r['instrument_coverage'].items())]
    lines+=['','LIMITATIONS:']+['  '+v for v in r['limitations']]
    return '\n'.join(lines)+'\n'

def publish(r, path, run_dirs):
    """Exclusive output: three case-linked files, source directories never writable."""
    target=Path(path).expanduser().resolve()
    require(target.suffix.lower()=='.json','Output must end in .json')
    for run in run_dirs:
        require(not target.is_relative_to(Path(run).expanduser().resolve()),'Refusing output within source recording')
    outputs=[target,target.with_suffix('.html'),target.with_suffix('.txt')]
    require(all(not p.exists() for p in outputs),'Output exists; refusal to overwrite')
    target.parent.mkdir(parents=True,exist_ok=True)
    data=(json.dumps(r,sort_keys=True,indent=2,ensure_ascii=False,allow_nan=False)+'\n').encode('utf-8')
    rendered=[data,render_html(r).encode('utf-8'),render_text(r).encode('utf-8')]
    created=[]
    try:
        for out,body in zip(outputs,rendered):
            with out.open('xb') as fp:
                created.append(out)
                fp.write(body);fp.flush();os.fsync(fp.fileno())
    except BaseException:
        for out in created:out.unlink(missing_ok=True)
        raise
    return outputs
