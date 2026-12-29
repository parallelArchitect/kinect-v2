"""Read-only, provenance-gated reuse of an already accepted KinectTrace Core examiner report.

Initial SHA-256 verification is mandatory. Subsequent runs avoid full rehashing
by checking filesystem identity plus mtime/ctime/size; this is a *metadata*
cache, not a cryptographic re-verification. --deep-verify always rehashes.
The module never opens camera frames or recomputes instrument measurements.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile

SCHEMA = 'kinecttrace.preserved_examiner.cache.v1'

class PreservedEvidenceError(ValueError):
    pass


def _assert(ok, message):
    if not ok:
        raise PreservedEvidenceError(message)


def _digest(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def _stat(path):
    s = path.stat()
    return {key: getattr(s, key) for key in ('st_dev','st_ino','st_size','st_mtime_ns','st_ctime_ns')}


def _read(path):
    with path.open('r', encoding='utf8') as stream:
        return json.load(stream)


def _sources(report, report_path):
    _assert(report.get('schema') == 'kinecttrace.core_examiner.preserved_instrument_reconciliation.v1',
            'UNRECOGNIZED_CORE_REPORT_SCHEMA')
    _assert(report.get('status') == 'RECONCILED_DESCRIPTIVE_EXAMINATION', 'UNACCEPTED_CORE_REPORT')
    measurements = report.get('measurements', {})
    _assert(measurements.get('facial_xyz_region_frames') == measurements.get('native_frames', -1) * 3,
            'FACIAL_GEOMETRY_COUNT_CONTRADICTION')
    _assert(measurements.get('exact_rgb_roi_matches') == measurements.get('native_frames'),
            'EXACT_RGB_ROI_COVERAGE_INVALID')
    _assert(measurements.get('windows_with_3d') == measurements.get('pulse_method_windows'),
            'PULSE_GEOMETRY_WINDOW_COVERAGE_INVALID')
    _assert(measurements.get('exact_sequence_lighting_matches') == measurements.get('native_frames'),
            'LIGHTING_FRAME_COVERAGE_INVALID')
    _assert(report.get('scientific_interpretation', {}).get('causation') == 'NOT_ESTABLISHED',
            'CAUSAL_CLAIM_CONTRACT_INVALID')
    inputs = {str(report_path): {'sha256': _digest(report_path), 'bytes':report_path.stat().st_size}}
    for group in ('report_evidence', 'table_evidence'):
        refs = report.get(group)
        _assert(isinstance(refs, dict) and refs, f'MISSING_{group.upper()}')
        for name, entry in refs.items():
            _assert(isinstance(entry, dict) and isinstance(entry.get('sha256'),str) and
                    len(entry['sha256']) == 64 and isinstance(entry.get('path'),str),
                    f'INVALID_PROVENANCE_{group}_{name}')
            path=Path(entry['path']).expanduser().resolve(strict=True)
            _assert(path.is_file(),f'UNREADABLE_PROVENANCE_{name}')
            k = str(path)
            if k in inputs:
                _assert(inputs[k]['sha256'] == entry['sha256'], 'CONFLICTING_PROVENANCE_HASH')
            else:
                inputs[k] = {'sha256':entry['sha256'], 'bytes':entry['bytes']}
    _assert(len(inputs) >= 10, 'INSUFFICIENT_INSTRUMENT_PROVENANCE')
    return inputs


def _atomic_write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.kinecttrace-', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf8') as stream:
            json.dump(payload, stream, indent=2, sort_keys=True, allow_nan=False)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def examine_preserved(report_file, *, cache_dir, deep_verify=False):
    """One entry point for Governor-gated reuse. Does not invoke instruments.

    First run: verify SHA-256 of each referenced derived artifact.
    Reused run: check complete stat fingerprints; hashes remain attested from first run.
    Any source mutation FAILS CLOSED until the caller explicitly revalidates the
    original examiner and makes a new cache directory. No implicit recomputation.
    """
    report_path = Path(report_file).expanduser().resolve(strict=True)
    cache = Path(cache_dir).expanduser().resolve()
    _assert(report_path.is_file(), 'REPORT_NOT_A_FILE')
    _assert(not cache.is_relative_to(report_path.parent), 'CACHE_INSIDE_SOURCE_REPORT_DIR')
    _assert(not report_path.is_relative_to(cache), 'SOURCE_INSIDE_CACHE_DIR')
    report = _read(report_path)
    expected = _sources(report, report_path)
    cache_file = cache / 'attestation.json'
    records = {}
    for name, item in expected.items():
        p=Path(name)
        _assert(p.is_file(), f'MISSING_SOURCE {name}')
        initial = _stat(p)
        _assert(initial['st_size'] == item['bytes'], f'SOURCE_SIZE_MISMATCH {name}')
        records[name] = {'sha256':item['sha256'], 'stat':initial}
    if cache_file.is_file():
        existing=_read(cache_file)
        _assert(existing.get('schema') == SCHEMA and existing.get('session') == report.get('session'),
                'CACHE_IDENTITY_MISMATCH')
        _assert(existing.get('sources') == records, 'CACHE_STALE_SOURCE_CHANGED_REVALIDATE')
        mode = 'CACHE_HIT_METADATA_GUARDED'
    else:
        _assert(not cache_file.exists(), 'INVALID_CACHE_OBJECT')
        mode = 'FIRST_PASS_SHA256_VERIFIED'
    if mode == 'FIRST_PASS_SHA256_VERIFIED' or deep_verify:
        for name,item in expected.items():
            path=Path(name)
            before=_stat(path)
            _assert(_digest(path) == item['sha256'], f'SOURCE_SHA256_MISMATCH {name}')
            _assert(before == _stat(path), f'SOURCE_CHANGED_DURING_VERIFY {name}')
        mode = 'DEEP_SHA256_VERIFIED' if deep_verify else mode
        if not cache_file.exists():
            _atomic_write(cache_file, {
                'schema':SCHEMA,'session':report['session'], 'sources':records,
                'trust_scope':'DERIVED_REPORTS_AND_TABLES_NOT_ALL_ORIGINAL_CAMERA_BYTES',
                'verification':'INITIAL_CONTENT_SHA256_FOLLOWED_BY_METADATA_CACHE',
            })
    # Existing Governor is the source of policy decisions for this report type.
    from .governor import govern_preserved_examiner
    decision=govern_preserved_examiner(report)
    _assert(decision['status'] == 'PASS', 'GOVERNOR_REJECTED_REPORT')
    return {
        'status': 'PASS', 'session':report['session'], 'cache':mode,
        'governor':decision,'instrument_execution_count':0,
        'source_frames_decoded':0,'pulse_estimators_executed':0,
        'derived_artifacts_attested':len(records),
        'measurements':report['measurements'],
        'source_integrity':report['evidence_integrity_status'],
        'scientific_interpretation':report['scientific_interpretation'],
        'full_report':str(report_path),
        'limit':'Metadata-cache hit is not a fresh bytewise SHA-256 check. Use deep_verify for that.',
    }
