#!/usr/bin/env python3
"""Read-only examiner: existing KinectTrace Core evidence + existing PulseTrace API.

Does NOT calculate spectra, reinterpret V7, or implement instrument internals.
PulseTrace detect_frequency_switches may use reference stability as an examination
criterion; its transitions MUST NOT be described as reference-blind.
"""
import argparse
import csv
import hashlib
import importlib.util
import json
import math
from collections import Counter, defaultdict
from pathlib import Path


def sha256(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def read_jsonl(path):
    with path.open(encoding='utf-8') as f:
        for i, line in enumerate(f, 1):
            if line.strip():
                try:
                    row = json.loads(line)
                except json.JSONDecodeError as e:
                    raise ValueError(f'{path}:{i}: {e}') from e
                if not isinstance(row, dict):
                    raise ValueError(f'{path}:{i}: expected JSON object')
                yield i, row


def load_pulse_api(repo, override):
    if override:
        candidates = [override.expanduser().resolve(strict=True)]
    else:
        canonical = repo / 'research/heart_rate/validation/kinecttrace_pulsetrace_v2.py'
        candidates = [canonical] if canonical.is_file() else list(repo.rglob('kinecttrace_pulsetrace_v2.py'))
    if len(candidates) != 1:
        raise RuntimeError(f'Expected exactly one PulseTrace API module, found {len(candidates)}; use --pulse-api PATH')
    path = candidates[0]
    spec = importlib.util.spec_from_file_location('kinecttrace_pulsetrace_v2', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    fn = getattr(mod, 'detect_frequency_switches', None)
    if not callable(fn):
        raise RuntimeError(f'Existing PulseTrace API not callable: {path}')
    return fn, path


def finite(x):
    try:
        x = float(x)
        return x if math.isfinite(x) else None
    except (ValueError, TypeError):
        return None


def peak(row, region, rank=1):
    obs = (row.get('region_observations') or {}).get(region) or {}
    return next((v for v in ((obs.get('spectrum') or {}).get('peaks') or []) if v.get('rank') == rank), {})


def feature(row, region, key):
    return ((row.get('region_observations') or {}).get(region) or {}).get(key)


def median(xs):
    a = sorted(v for v in (finite(x) for x in xs) if v is not None)
    n = len(a)
    if not n:
        return None
    return a[n//2] if n % 2 else (a[n//2-1]+a[n//2])/2


def difference(a, b):
    return abs(float(a)-float(b)) if finite(a) is not None and finite(b) is not None else None


def write_csv(path, rows):
    if not rows:
        return
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with path.open('x', newline='', encoding='utf-8') as f:
        w=csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


def run(core, repo, source, out, api_override=None):
    if out.exists() or out == source or source in out.parents or out == core or core in out.parents:
        raise ValueError('Output must be a new location outside source and existing Core evidence')
    records = [r for _,r in read_jsonl(core/'core_window_evidence.jsonl')]
    if not records:
        raise ValueError('Core evidence is empty')
    provenance = json.loads((core/'source_provenance.json').read_text())
    lookup = {p['session']: p for p in provenance if p.get('optical_file')}
    by_session=defaultdict(list)
    for r in records:
        key=(r['session'],int(r['end_ns']))
        if any(int(v['end_ns']) == key[1] for v in by_session[key[0]]):
            raise ValueError(f'duplicate Core window {key}')
        by_session[r['session']].append(r)
    for rows in by_session.values():
        rows.sort(key=lambda x: int(x['end_ns']))
    fn, mod_path = load_pulse_api(repo, api_override)
    audited=[]; alignment=[]; api_evidence=[]; statuses=[]
    for session, rows in sorted(by_session.items()):
        p = lookup.get(session)
        if p is None:
            raise RuntimeError(f'Core source provenance missing: {session}')
        log = Path(p['optical_file']).resolve(strict=True)
        comp = Path(p['path'])/'comparison_candidates.jsonl'
        comp=comp.resolve(strict=True)
        if source not in log.parents or source not in comp.parents:
            raise ValueError(f'Unexpected source outside --source-root: {session}')
        if sha256(log) != p['optical_sha256'] or sha256(comp) != p['comparison_sha256']:
            raise ValueError(f'Core source SHA256 mismatch: {session}')
        review_path = Path(p['path'])/'kinecttrace_pulsetrace_v2/frequency_review.json'
        if review_path.is_file():
            review = json.loads(review_path.read_text())
            if review.get('source_kinect_sha256') != sha256(log) or review.get('source_comparison_sha256') != sha256(comp):
                raise ValueError(f'Preserved PulseTrace review SHA256 mismatch: {session}')
        # Actual existing PulseTrace API, no duplicate spectral or transition logic.
        api = fn(log,comp)
        if not isinstance(api,dict) or not isinstance(api.get('findings'),list):
            raise ValueError(f'Invalid PulseTrace API output: {session}')
        if api.get('source_kinect_sha256') != sha256(log) or api.get('source_comparison_sha256') != sha256(comp):
            raise ValueError(f'PulseTrace API evidence SHA256 mismatch: {session}')
        api_evidence.append({'session':session,'api_entrypoint':'kinecttrace_pulsetrace_v2.detect_frequency_switches',
                             'api_module':str(mod_path),'api_sha256':sha256(mod_path),
                             'source_optical_sha256':sha256(log),'source_comparison_sha256':sha256(comp),
                             'findings':api['findings'],'configuration':api.get('configuration'),
                             'reference_conditioned_transition_review':True})
        indexed={}
        for source_line, item in read_jsonl(comp):
            if item.get('event') == 'comparison_candidate':
                end=finite(item.get('kinect_window_end_monotonic_ns'))
                if end is not None:
                    indexed[source_line]=int(end)
        transitions=defaultdict(list)
        for finding in api['findings']:
            # Use preserved source-line attribution, not nearest-timestamp guessing.
            for side in ('before','after'):
                loc=(finding.get(side) or {}).get('source_line')
                try:
                    line=int(loc)
                except (TypeError, ValueError):
                    continue
                end=indexed.get(line)
                if end is not None:
                    transitions[end].append({'side':side,'region':finding.get('region'),
                                             'method':finding.get('method'),
                                             'delta_bpm':finding.get('delta_bpm'),
                                             'source_comparison_line':line})
        counts=Counter()
        for r in rows:
            ref=r.get('independent_reference_scoring') or {}
            err=finite(ref.get('absolute_error_bpm'))
            group = 'UNSCORED' if err is None else ('GOOD_LE_3_BPM' if err<=3 else 'BAD_GT_3_BPM')
            counts[group]+=1
            reg=r['region_observations']
            f=reg.get('forehead') or {}
            sp=f.get('spectrum') or {}
            fg=peak(r,'forehead'); cl=peak(r,'cheek_left'); cr=peak(r,'cheek_right')
            fg2=peak(r,'forehead',2)
            t = transitions.get(int(r['end_ns']),[])
            fields={'session':session,'end_ns':r['end_ns'],'group':group,
                'reference_bpm':ref.get('reference_bpm'), 'frozen_green_bpm':ref.get('frozen_green_bpm'),
                'absolute_error_bpm':err,'sample_count':f.get('sample_count'),
                'effective_density_hz':f.get('effective_density_hz'),
                'first_sample_s':f.get('sample_first_monotonic_s'), 'last_sample_s':f.get('sample_last_monotonic_s'),
                'unobserved_left_ms':f.get('window_left_unobserved_ms'),
                'unobserved_right_ms':f.get('window_right_unobserved_ms'),
                'max_interval_ms':(f.get('interval_ms') or {}).get('max'),
                'gaps_gt_100ms':f.get('intervals_over_100ms'),
                'gaps_gt_500ms':f.get('intervals_over_500ms'),
                'gaps_gt_1000ms':f.get('intervals_over_1000ms'),
                'forehead_green_std':f.get('green_std'), 'forehead_green_mean':f.get('green_mean'),
                'forehead_xy_path_px':f.get('xy_path_px'),
                'forehead_spectrum_status':sp.get('status'),
                'forehead_peak1_bpm':fg.get('bpm'),'forehead_peak1_power':fg.get('power'),
                'forehead_peak2_bpm':fg2.get('bpm'),'forehead_peak2_power':fg2.get('power'),
                'forehead_peak1_to_2_power_ratio':sp.get('peak_1_to_2_power_ratio'),
                'left_peak1_bpm':cl.get('bpm'),'left_peak1_power':cl.get('power'),
                'right_peak1_bpm':cr.get('bpm'),'right_peak1_power':cr.get('power'),
                'forehead_left_top_peak_delta_bpm':difference(fg.get('bpm'),cl.get('bpm')),
                'forehead_right_top_peak_delta_bpm':difference(fg.get('bpm'),cr.get('bpm')),
                'pulse_api_green_transitions_at_window':sum(x['region']=='forehead' and x['method']=='baseline_green' for x in t),
                'pulse_api_all_transitions_at_window':len(t),
                'frame_api_status':(r.get('instruments') or {}).get('FrameTrace',{}).get('status'),
                'lighting_api_status':(r.get('instruments') or {}).get('LightingTrace',{}).get('status'),
                'registered_xyz_status':(r.get('instruments') or {}).get('Geometry',{}).get('status')}
            audited.append(fields)
            for event in t:
                alignment.append({'session':session,'end_ns':r['end_ns'],**event,'score_group':group,
                                  'sample_count':f.get('sample_count'),
                                  'max_interval_ms':(f.get('interval_ms') or {}).get('max'),
                                  'peak1_bpm':fg.get('bpm')})
        statuses.append({'session':session,**counts,'pulse_api_transitions':len(api['findings']),
                         'mapped_transition_sides':sum(len(v) for v in transitions.values()),
                         'unmapped_transition_sides':2*len(api['findings'])-sum(len(v) for v in transitions.values())})
    summary=[]
    metrics=('sample_count','effective_density_hz','max_interval_ms','gaps_gt_500ms','forehead_green_std',
             'forehead_xy_path_px','forehead_peak1_power','forehead_peak1_to_2_power_ratio',
             'forehead_left_top_peak_delta_bpm','forehead_right_top_peak_delta_bpm')
    for session in list(sorted(by_session))+['ALL_SESSIONS_DESCRIPTIVE']:
        subset=[x for x in audited if x['session']==session or session=='ALL_SESSIONS_DESCRIPTIVE']
        for group in ('GOOD_LE_3_BPM','BAD_GT_3_BPM','UNSCORED'):
            data=[x for x in subset if x['group']==group]
            if not data: continue
            result={'session':session,'group':group,'windows':len(data),
                    'absolute_error_median_bpm':median(x['absolute_error_bpm'] for x in data)}
            for k in metrics:
                result[k+'_median']=median(x.get(k) for x in data)
            summary.append(result)
    out.mkdir(parents=True)
    write_csv(out/'window_good_bad_api.csv',audited)
    write_csv(out/'per_session_good_bad.csv',summary)
    write_csv(out/'pulse_api_transition_alignment.csv',alignment)
    (out/'pulse_api_evidence.json').write_text(json.dumps(api_evidence,indent=2,allow_nan=False)+'\n')
    (out/'examiner_coverage.json').write_text(json.dumps({'sessions':len(by_session),'windows':len(records),
        'groups':dict(Counter(x['group'] for x in audited)), 'session_status':statuses,
        'source_evidence_unchanged':True,'v7_unchanged':True,
        'spectra_source':'EXISTING_CORE_V2_DERIVED_SPECTRA_NOT_PULSETRACE_API',
        'transitions_source':'EXECUTED_PULSETRACE_V2_API_REFERENCE_CONDITIONED',
        'native_frame_lighting_geometry_api':'NOT_INVOKED',
        'time_alignment':'EXACT_CORE_WINDOW_END_NS_AND_COMPARISON_SOURCE_LINES',
        'no_new_thresholds':True,'error_threshold_bpm_for_descriptive_grouping':3,
        'limitations':['Overlapping 20s windows','Vibeat host-receipt timing not corrected',
                       'Core V2 spectra are independent diagnostics, not native PulseTrace spectra',
                       'Core ROI sample intervals are not native FrameTrace audits',
                       'PulseTrace transition criteria can use reference stability']},indent=2)+'\n')
    print('KINECTTRACE | EXISTING PULSETRACE API + PRESERVED CORE WINDOW FORENSICS')
    print('SESSIONS',len(by_session),'WINDOWS',len(records),'GROUPS',dict(Counter(x['group'] for x in audited)))
    print('PULSE API EXECUTED',str(mod_path))
    print('NATIVE FRAME/LIGHTING/XYZ APIs NOT EXECUTED; CORE SPECTRA ARE PRESERVED DIAGNOSTICS')
    print('REPORT',out)
    for item in summary:
        if item['session'] in ('joint_20261204T063718Z','ALL_SESSIONS_DESCRIPTIVE') and item['group']!='UNSCORED':
            print(item['session'],item['group'],'n=',item['windows'],
                  'samples_p50=',item['sample_count_median'],
                  'gap_max_p50_ms=',item['max_interval_ms_median'],
                  'peak_power_p50=',item['forehead_peak1_power_median'])


def _resolve_case(repo, requested_core, case):
    """Select preserved Core evidence; never silently choose among multiple cases."""
    if requested_core is not None:
        chosen = requested_core.expanduser().resolve(strict=True)
        if not (chosen / 'core_window_evidence.jsonl').is_file() or not (chosen / 'source_provenance.json').is_file():
            raise ValueError(f'Not a Core evidence directory: {chosen}')
        return chosen
    results = repo / 'results'
    candidates = sorted({p.parent.resolve() for p in results.rglob('core_window_evidence.jsonl')
                         if (p.parent / 'source_provenance.json').is_file()}) if results.is_dir() else []
    if case:
        candidates = [p for p in candidates if case in str(p.relative_to(repo))]
    if len(candidates) != 1:
        options = '\n'.join('  ' + str(p) for p in candidates[:30]) or '  (none)'
        raise ValueError(f'Expected exactly one Core case (found {len(candidates)}). '
                         f'Select with --case NAME or --core-dir PATH.\n{options}')
    return candidates[0]


def _source_root(core):
    """Derive evidence boundary from Core's recorded source paths, not guesses."""
    import os
    provenance = json.loads((core / 'source_provenance.json').read_text(encoding='utf-8'))
    paths = []
    for record in provenance:
        if record.get('optical_file'):
            paths.append(str(Path(record['optical_file']).expanduser().resolve(strict=True)))
            paths.append(str((Path(record['path']) / 'comparison_candidates.jsonl').expanduser().resolve(strict=True)))
    if not paths:
        raise ValueError('Core provenance has no optical/comparison source pairs')
    common = Path(os.path.commonpath(paths))
    if common.is_file():
        common = common.parent
    if common == Path(common.anchor):
        raise ValueError('Source paths span filesystem root; specify --source-root explicitly')
    return common


def main(argv=None):
    from datetime import datetime, timezone
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--case', help='Unique substring of the preserved Core case directory')
    ap.add_argument('--core-dir', type=Path, help='Existing Core evidence directory')
    ap.add_argument('--repo', type=Path, help='Research repository (defaults to current package repository)')
    ap.add_argument('--source-root', type=Path, help='Original evidence boundary (defaults to Core provenance)')
    ap.add_argument('--output', type=Path, help='New output directory; no overwrites')
    ap.add_argument('--pulse-api', type=Path, help='Exact existing PulseTrace v2 module, if ambiguous')
    a = ap.parse_args(argv)
    repo = (a.repo or Path(__file__).resolve().parent.parent).expanduser().resolve(strict=True)
    core = _resolve_case(repo, a.core_dir, a.case)
    source = a.source_root.expanduser().resolve(strict=True) if a.source_root else _source_root(core)
    output = (a.output or (repo / 'results' / 'kinecttrace_bpm_api' /
               ('examination_' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')))).expanduser().resolve()
    run(core, repo, source, output, a.pulse_api)


if __name__ == '__main__':
    main()
