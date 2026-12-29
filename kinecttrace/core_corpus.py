"""KinectTrace Core: governed, read-only corpus-wide pulse evidence examination.

All discovered recordings, not a hand-picked pair. Evidence coverage is explicit.
Unreferenced runs are never counted as accurate. No trained model or invented cause.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from hashlib import sha256
from html import escape
from pathlib import Path
import json
import math
import os
import statistics
import tempfile

SCHEMA = 'kinecttrace.core_pulse_corpus.v1'
MAX_JSONL_MB = 1500

class CorpusError(ValueError):
    pass


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def digest(path):
    h = sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def rows(path):
    if path.stat().st_size > MAX_JSONL_MB * 1024**2:
        raise CorpusError(f'Input exceeds safe JSONL limit: {path}')
    with path.open('r', encoding='utf8') as stream:
        for lineno, line in enumerate(stream, 1):
            if line.strip():
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise CorpusError(f'Malformed evidence {path}:{lineno}') from exc
                if not isinstance(obj, dict):
                    raise CorpusError(f'Expected JSON object {path}:{lineno}')
                yield lineno, obj


def discover(root):
    """Find sessions across a research results tree; never scan massive RGB binaries."""
    root = root.expanduser().resolve(strict=True)
    if not root.is_dir():
        raise CorpusError('Not a directory')
    found = {}
    skipped_dirs = {'rgb_evidence', '.git', '.venv', 'node_modules', '__pycache__',
                    'frames', 'depth', 'color', 'pointclouds', 'ply', 'meshes'}
    for here, dirs, files in os.walk(root):
        dirs[:] = [n for n in dirs if n not in skipped_dirs and not n.startswith('.')]
        path = Path(here)
        # Each joint recording root has comparison_candidates.jsonl and kinect/heart_rgb_*.jsonl.
        if 'comparison_candidates.jsonl' in files:
            found.setdefault(path, {})['comparison'] = path / 'comparison_candidates.jsonl'
        if 'manifest.json' in files and path.name.startswith('joint_'):
            found.setdefault(path, {})['manifest'] = path / 'manifest.json'
        for name in files:
            if name.startswith('heart_rgb_') and name.endswith('.jsonl'):
                session = path.parent if path.name == 'kinect' else path
                found.setdefault(session, {}).setdefault('kinect_logs', []).append(path / name)
    for root_dir, entries in found.items():
        if not entries.get('kinect_logs') and not entries.get('comparison'):
            continue
        yield root_dir, entries


def summarize_candidate(path):
    """Reference-scored estimates; never use nearest single packet as error truth."""
    methods = defaultdict(list)
    totals = Counter()
    window_details = []
    for line, row in rows(path):
        if row.get('event') != 'comparison_candidate':
            continue
        region = str(row.get('kinect_region') or 'unknown')
        method = str(row.get('method') or 'unknown')
        key = (region, method)
        totals[key] += 1
        est = row.get('kinect_bpm_candidate')
        ref = row.get('vibeat_window_mean_bpm')
        ref_n = row.get('vibeat_window_samples')
        if not (finite(est) and finite(ref) and est > 0 and ref > 0):
            continue
        if finite(ref_n) and ref_n <= 0:
            raise CorpusError(f'Contradictory reference count {path}:{line}')
        signed = float(est) - float(ref)
        published = row.get('bpm_difference_vs_window_mean')
        if finite(published) and abs(signed - float(published)) > 0.015:
            raise CorpusError(f'Reference arithmetic contradiction {path}:{line}')
        item = {
            'line': line, 'region': region, 'method': method,
            'estimated_bpm': round(float(est), 5),
            'reference_bpm': round(float(ref), 5),
            'signed_error_bpm': round(signed, 5),
            'absolute_error_bpm': round(abs(signed), 5),
            'reference_samples': int(ref_n) if finite(ref_n) else None,
            'window_end_monotonic_ns': row.get('kinect_window_end_monotonic_ns'),
            'window_seconds': row.get('kinect_window_s'),
            'reference_status': row.get('window_reference_status'),
            'source': str(path),
        }
        methods[key].append(item)
        if key == ('forehead', 'baseline_green'):
            window_details.append(item)
    summaries = []
    for key in sorted(totals):
        paired = methods[key]
        errors = [r['absolute_error_bpm'] for r in paired]
        signed = [r['signed_error_bpm'] for r in paired]
        summaries.append({
            'region': key[0], 'method': key[1], 'total_windows': totals[key],
            'reference_valid_windows': len(paired),
            'reference_coverage_fraction': round(len(paired)/totals[key], 5),
            'window_mae_bpm': round(statistics.mean(errors), 5) if errors else None,
            'window_median_abs_error_bpm': round(statistics.median(errors), 5) if errors else None,
            'window_max_abs_error_bpm': round(max(errors), 5) if errors else None,
            'mean_signed_error_bpm': round(statistics.mean(signed), 5) if signed else None,
        })
    return summaries, window_details


def count_kinect(path):
    counts = Counter()
    starts = []
    for _, obj in rows(path):
        kind = obj.get('event', '(missing)')
        counts[str(kind)] += 1
        if kind == 'session_start':
            starts.append(obj.get('monotonic_s'))
    return {'events': dict(sorted(counts.items())), 'session_start_count': len(starts),
            'session_end_count': counts['session_end']}


def optional_report(run, repo, sources):
    """Link previously executed instruments by exact recording AND source hashes."""
    result_dir = repo / 'results/kinecttrace_pulse_sdk_20261125'
    for p in sorted(result_dir.glob('*/sdk_report.json')) if result_dir.is_dir() else []:
        try:
            obj = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        if obj.get('recording') != run.name or obj.get('status') != 'COMPLETE':
            continue
        rec = obj.get('pulse_recording') or {}
        hashes = rec.get('source_sha256') or {}
        for kind, key in (('kinect_jsonl', 'kinect'), ('reference_comparison', 'comparison')):
            files = [s for s in sources if s['type'] == kind]
            if len(files) == 1 and hashes.get(key) != files[0]['sha256']:
                raise CorpusError(f'Previously linked SDK report source hash differs: {run.name} {key}')
        transitions = (rec.get('pulse_trace_spectral_review') or {}).get('forehead_green_findings') or []
        if not isinstance(transitions, list):
            raise CorpusError('Invalid historical spectral transition records')
        # The report is a previously validated instrument output, not a new pixel reanalysis.
        return {'path': str(p), 'sha256': digest(p),
                'integrated_source_hashes': hashes,
                'historical_rgb_integrity': (rec.get('evidence') or {}).get('full_rgb_bytewise_sha256'),
                'window_metrics_status': 'PREVIOUSLY_MEASURED_SOURCE_HASHES_RECHECKED',
                'green_frequency_transition_count': len(transitions),
                'green_frequency_transitions': [
                    {'delta_bpm': e.get('delta_bpm'), 'reference_stable': e.get('reference_stable_across_transition'),
                     'rgb_xy_delta_px':e.get('rgb_xy_delta_px'),
                     'before_bpm':(e.get('before') or {}).get('kinect_bpm'),
                     'after_bpm':(e.get('after') or {}).get('kinect_bpm'),
                     'reference_before_bpm':(e.get('before') or {}).get('reference_bpm'),
                     'reference_after_bpm':(e.get('after') or {}).get('reference_bpm')}
                    for e in transitions]}
    return {'window_metrics_status': 'NOT_AVAILABLE_OR_NOT_LINKED'}


def linked_audits(run, repo, sources):
    """Bind earlier independent spectral/scene instruments only to matching hashes."""
    src = {('kinect' if x['type'] == 'kinect_jsonl' else 'comparison'): x['sha256']
           for x in sources if x['type'] in ('kinect_jsonl','reference_comparison')}
    paths = [
        ('spectral_replay',repo/'results/kinecttrace_governor/nov25_spectral_source_audit.json'),
        ('rgb_scene_control',repo/'results/kinecttrace_governor/nov25_interference_source_exam.json')]
    linked = {}
    for label, path in paths:
        if not path.is_file(): continue
        try:
            report = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        for result in report.get('runs', []):
            if result.get('recording') != run.name: continue
            hashes = result.get('source_sha256') or {}
            if any(hashes.get(k) != val for k,val in src.items()):
                raise CorpusError(f'{label} source hash mismatch for {run.name}')
            item = {'path': str(path), 'sha256': digest(path),
                    'source_hashes_rechecked': True, 'summary':result.get('summary') or {}}
            if label == 'spectral_replay':
                item['status'] = result.get('status')
                item['severe_error_windows_ge20bpm'] = result.get('severe_error_windows_ge20bpm')
                item['severe_error_without_archive_omissions'] = len(result.get('severe_error_without_archive_omissions') or [])
                item['replay_mismatch_windows'] = result.get('replay_mismatch_windows')
            linked[label] = item
    return linked


def examine_corpus(repo, scan_root=None):
    repo = Path(repo).expanduser().resolve(strict=True)
    root = Path(scan_root).expanduser().resolve(strict=True) if scan_root else repo / 'results'
    if not root.is_dir() or not root.is_relative_to(repo):
        raise CorpusError('Scan root must be an existing directory inside repository')
    sessions = []
    discoveries = sorted(discover(root), key=lambda x: str(x[0]))
    for run, evidence in discoveries:
        if run.is_symlink() or not run.is_relative_to(repo):
            raise CorpusError('Unsafe session path')
        item = {'name': run.name, 'path': str(run), 'reference_status': 'NOT_AVAILABLE',
                'method_results': [], 'forehead_green_windows': [],
                'source_files': [], 'instrument_coverage': {}, 'warnings': []}
        for log in sorted(evidence.get('kinect_logs', [])):
            if log.is_symlink(): raise CorpusError(f'Symlink input {log}')
            info = count_kinect(log)
            item['source_files'].append({'type': 'kinect_jsonl', 'path': str(log), 'sha256': digest(log)})
            item.setdefault('kinect_logs', []).append({'path': str(log), **info})
        comp = evidence.get('comparison')
        if comp:
            if comp.is_symlink(): raise CorpusError(f'Symlink input {comp}')
            item['source_files'].append({'type': 'reference_comparison', 'path': str(comp), 'sha256': digest(comp)})
            item['method_results'], item['forehead_green_windows'] = summarize_candidate(comp)
            item['reference_status'] = ('REFERENCE_VALID' if any(r['reference_valid_windows'] for r in item['method_results'])
                                        else 'NO_VALID_PAIRED_WINDOWS')
        item['instrument_coverage']['PulseTrace'] = ('MEASURED' if item['method_results'] else 'NO_COMPARISON_DATA')
        item['instrument_coverage']['Vibeat'] = item['reference_status']
        item['instrument_coverage']['FrameTrace'] = ('HAS_NATIVE_RGB_ARCHIVE' if (run / 'kinect/rgb_evidence/frames.ndjson').is_file()
                                                      else 'NO_ARCHIVED_RGB_INDEX')
        item['instrument_coverage']['LightingTrace'] = 'NOT_RUN_IN_THIS_CORPUS_PASS'
        item['instrument_coverage']['USBTrace'] = 'NOT_OBSERVED_FOR_THIS_SESSION'
        item['instrument_coverage']['GPUTrace'] = 'NOT_OBSERVED_FOR_THIS_SESSION'
        # Link historical full-pixel evidence without misrepresenting it as re-executed.
        item['existing_sdk'] = optional_report(run, repo, item['source_files'])
        item['linked_investigations'] = linked_audits(run, repo, item['source_files'])
        for instrument in ('spectral_replay','rgb_scene_control'):
            item['instrument_coverage'][instrument] = ('EXISTING_RESULT_SOURCE_VERIFIED' if instrument in item['linked_investigations']
                                                        else 'NOT_AVAILABLE_FOR_SESSION')
        if not item['method_results']:
            item['warnings'].append('No usable comparison windows: never classify pulse accuracy from this run')
        if item.get('kinect_logs') and not any(r['session_end_count'] == 1 for r in item['kinect_logs']):
            item['warnings'].append('No unique Kinect session_end in stored log(s)')
        from .evidence_coverage import classify_session
        item['evidence_coverage'] = classify_session(item)
        sessions.append(item)
    coverage_counts = dict(sorted(Counter(x['evidence_coverage']['category'] for x in sessions).items()))
    ranked = []
    for session in sessions:
        green = next((x for x in session['method_results'] if x['region'] == 'forehead'
                      and x['method'] == 'baseline_green' and x['window_mae_bpm'] is not None), None)
        if green:
            ranked.append({'name':session['name'], 'path':session['path'], 'mae_bpm':green['window_mae_bpm'],
                           'reference_valid_windows':green['reference_valid_windows'],
                           'total_windows':green['total_windows'],
                           'median_error_bpm':green['window_median_abs_error_bpm'],
                           'max_error_bpm':green['window_max_abs_error_bpm'],
                           'reference_coverage_fraction':green['reference_coverage_fraction']})
    ranked.sort(key=lambda v:(v['mae_bpm'],v['name']))
    conclusions = []
    if ranked:
        conclusions.append({'classification':'OBSERVED', 'code':'PULSE_ACCURACY_RANKING',
                            'finding':f'{len(ranked)} sessions have reference-valid forehead GREEN windows; ordered by observed window MAE.',
                            'limit':'Repeated overlapping windows are not independent; Vibeat host receipt timing is not latency-corrected.'})
    if len(ranked) >= 2:
        low, high = ranked[0], ranked[-1]
        conclusions.append({'classification':'DERIVED','code':'WORST_BEST_REFERENCE_ERROR',
            'finding':f"Highest measured error {high['name']} {high['mae_bpm']:.3f} BPM; lowest {low['name']} {low['mae_bpm']:.3f} BPM; difference {high['mae_bpm']-low['mae_bpm']:.3f} BPM.",
            'evidence_recordings':[high['path'],low['path']],
            'limit':'Descriptive inter-session comparison; does not establish cause or generalizable accuracy.'})
    for session in sessions:
        replay = session['linked_investigations'].get('spectral_replay')
        scene = session['linked_investigations'].get('rgb_scene_control')
        if replay and replay.get('status') == 'REPLAY_AGREES_WITH_PUBLISHED_FREQUENCY_SELECTION':
            conclusions.append({'classification':'DERIVED','code':'SPECTRAL_REPLAY_SOURCE_LINKED',
                'finding':f"{session['name']}: independently replayed forehead optical peaks match published V7; "
                          f"{replay.get('severe_error_windows_ge20bpm')} severe-error windows at the previous instrument's 20 BPM threshold.",
                'evidence_recordings':[session['path']],
                'limit':'Strongest recorded spectral peak is not proof of physiological frequency or physical interference mechanism.'})
        if scene:
            summ=scene.get('summary') or {}
            conclusions.append({'classification':'OBSERVED','code':'SCENE_CONTROL_SOURCE_LINKED',
                'finding':f"{session['name']}: earlier source-controlled RGB examination recorded "
                          f"{summ.get('severe_raw_forehead_reproduced_false_peak')} raw-forehead false-peak reproductions, "
                          f"{summ.get('severe_with_two_or_more_scene_controls_matching_false_frequency')} windows with 2+ scene controls matching.",
                'evidence_recordings':[session['path']],
                'limit':'Fixed scene controls do not prove global lighting absence or local physiological signal origin.'})
    from .corpus_forensics import examine_all
    optical_cross_corpus = examine_all(sessions)
    unknown = len(sessions)-len(ranked)
    if unknown:
        conclusions.append({'classification':'UNDETERMINED','code':'REFERENCE_COVERAGE',
            'finding':f'{unknown} discovered sessions lack valid forehead GREEN reference comparisons and cannot be scored.',
            'limit':'Unreferenced does not mean inaccurate or accurate.'})
    conclusions.append({'classification':'UNDETERMINED','code':'PHYSICAL_CAUSE',
        'finding':'Cross-session outcome differences are measured; the physical origin of any competing forehead frequency is not assigned by reference-only ranking.',
        'limit':'No inference from glasses, lighting, USB, GPU or ROI movement without matched independent evidence.'})
    return {'schema':SCHEMA,'status':'CORPUS_MEASUREMENTS_RECONCILED','generated_utc':datetime.now(timezone.utc).isoformat(),
            'scan_root':str(root),'recordings_discovered':len(sessions),'reference_scored':len(ranked),
            'unscored':unknown,'ranking_by_forehead_green_window_mae':ranked,'findings':conclusions,
            'sessions':sessions,'evidence_coverage_counts':coverage_counts,'optical_cross_corpus':optical_cross_corpus,'evidence_policy':'READ_ONLY',
            'limits':['Window overlap makes window-level errors dependent.',
                      'No threshold-based good/bad labels: comparison is continuous and reference-grounded.',
                      'Absent USB/GPU traces are not inferred as healthy or faulty.',
                      'Source logs and comparison files hashed; RGB frame bytes not rehashed by corpus inventory.']}


def report_txt(data):
    lines = ['KINECTTRACE CORE | ALL PRESERVED PULSE EVIDENCE','='*68,
             f"Discovered: {data['recordings_discovered']}  Reference-scored GREEN: {data['reference_scored']}  Not scoreable: {data['unscored']}",'',
             'REFERENCE-VALID FOREHEAD GREEN | BEST TO WORST (WINDOW MAE)', '-'*68]
    for row in data['ranking_by_forehead_green_window_mae']:
        lines.append(f"{row['name']:<36} MAE {row['mae_bpm']:>8.3f} BPM  median {row['median_error_bpm']:>8.3f}  windows {row['reference_valid_windows']}/{row['total_windows']}")
    lines += ['', 'SOURCE EVIDENCE COVERAGE (NOT A QUALITY SCORE)', '-'*68]
    for category, count in sorted(data.get('evidence_coverage_counts',{}).items()):
        lines.append(f'  {category}: {count}')
    for item in data['sessions']:
        cover = item.get('evidence_coverage') or {}
        cam = cover.get('camera') or {}
        lines.append(f"  {item['name']}: {cover.get('category','UNKNOWN')} | RGB {cam.get('rgb',{}).get('status','UNKNOWN')} | DEPTH {cam.get('depth',{}).get('status','UNKNOWN')} | IR {cam.get('ir',{}).get('status','UNKNOWN')} | exposure {cam.get('metadata',{}).get('exposure','UNKNOWN')}")
    cross=data.get('optical_cross_corpus') or {}
    lines += ['', 'CROSS-CORPUS OPTICAL FORENSICS','-'*68,
             f"Aligned scored sessions: {cross.get('feature_aligned_sessions',0)} / {cross.get('scored_sessions',0)}"]
    for k,v in (cross.get('correlations') or {}).items():
        lines.append(f"  {k}: across-session Spearman rho={v.get('spearman_across_sessions')} ({v.get('sessions')} sessions)")
    for s in cross.get('unassessable_scored_sessions',[]):lines.append('  UNASSESSABLE '+s)
    lines += ['', 'FORENSIC FINDINGS','-'*68]
    for item in data['findings']:
        lines.append(f"[{item['classification']}] {item['code']}: {item['finding']}")
        lines.append('  LIMIT: '+item['limit'])
    lines += ['', 'ALL DISCOVERED RECORDINGS','-'*68]
    for item in data['sessions']:
        lines.append(f"{item['name']} | {item['reference_status']} | methods {len(item['method_results'])} | files {len(item['source_files'])}")
        for m in item['method_results']:
            if m['window_mae_bpm'] is not None:
                lines.append(f"  {m['region']}/{m['method']}: {m['window_mae_bpm']:.3f} BPM MAE ({m['reference_valid_windows']}/{m['total_windows']})")
        for name, linked in item['linked_investigations'].items():
            lines.append(f"  SOURCE-LINKED {name}: {linked.get('status','MEASURED')} {linked.get('summary',{})}")
        for issue in item['warnings']:
            lines.append('  COVERAGE: '+issue)
    lines += ['', 'VERIFICATION: Source JSONL SHA-256 recorded; arithmetic independently recomputed.',
              'NO CAUSAL ATTRIBUTION CLAIMED. NO SOURCE EVIDENCE MODIFIED.']
    return '\n'.join(lines)+'\n'


def report_html(data):
    body = report_txt(data)
    esc = escape(body)
    return ('<!doctype html><html lang="en"><meta charset="utf-8"><title>KinectTrace | Pulse Corpus Forensics</title>'
            '<style>body{margin:3em auto;max-width:1050px;background:#101b29;color:#e3edf7;font:16px system-ui}'
            'h1{color:#63c7ef}pre{white-space:pre-wrap;line-height:1.45;background:#19283c;padding:2em;border-radius:12px}'
            'code{color:#9de1be}</style><h1>KinectTrace Core — Forensic Pulse Corpus</h1><pre>'+esc+'</pre></html>\n')


def publish(data, output):
    output = Path(output).expanduser().resolve()
    if output.suffix != '.json':
        raise CorpusError('Output must end in .json')
    paths = [output, output.with_suffix('.txt'), output.with_suffix('.html')]
    if any(p.exists() for p in paths):
        raise CorpusError('Refusing to overwrite an existing examiner report')
    if any(output.is_relative_to(Path(s['path'])) for s in data['sessions']):
        raise CorpusError('Reports cannot be written into original source recordings')
    output.parent.mkdir(parents=True, exist_ok=True)
    contents = [json.dumps(data, indent=2, ensure_ascii=False)+'\n', report_txt(data), report_html(data)]
    created=[]
    try:
        for p, value in zip(paths, contents):
            with p.open('x', encoding='utf8') as f:
                f.write(value)
            created.append(p)
    except Exception:
        for p in created:p.unlink(missing_ok=True)
        raise
    return paths


def run(repo, output, scan_root=None):
    data = examine_corpus(repo, scan_root=scan_root)
    if not data['recordings_discovered']:
        raise CorpusError('No pulse recordings discovered; no empty report published')
    files=publish(data, output)
    return data,files
