"""Read-only source availability & integrity contracts for KinectTrace Core.

Coverage is NOT scientific validation. Missing files are unknown, not healthy.
Cameras are identified by actual source artifacts rather than derived plots.
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path

FRAME_BYTES_BGRA_1080P = 1920 * 1080 * 4


def _sha(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _source(path, *, hash_content=True):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'Unsafe source file: {path}')
    return {'path': str(path), 'bytes': path.stat().st_size,
            'sha256': _sha(path) if hash_content else None,
            'verification': 'FILE_HASHED' if hash_content else 'PRESENT_UNHASHED'}


def _first_jsonl(path):
    with path.open(encoding='utf8') as stream:
        for line in stream:
            if line.strip():
                item = json.loads(line)
                if not isinstance(item, dict):
                    raise ValueError('Frame index entry is not a JSON object')
                return item
    return None


def _raw_rgb_archive(run):
    folder = run / 'kinect' / 'rgb_evidence'
    names = ('manifest.json', 'frames.ndjson', 'color_bgra.frames')
    present = [folder / n for n in names if (folder / n).exists() or (folder / n).is_symlink()]
    if not present:
        return {'status': 'NOT_PRESERVED', 'sources': []}
    if len(present) != len(names):
        return {'status': 'PARTIAL_ARCHIVE', 'sources': [_source(p, hash_content=p.suffix != '.frames') for p in present]}
    manifest, index, raw = [folder / n for n in names]
    sources = [_source(manifest), _source(index), _source(raw, hash_content=False)]
    obj = json.loads(manifest.read_text())
    if not isinstance(obj, dict):
        raise ValueError('RGB archive manifest must be an object')
    entry = _first_jsonl(index)
    frames = obj.get('frames')
    unit = obj.get('bytes_per_frame')
    integrity = (obj.get('status') == 'COMPLETE' and obj.get('failed_writes') == 0
                 and isinstance(frames, int) and frames > 0 and unit == FRAME_BYTES_BGRA_1080P
                 and raw.stat().st_size == frames * unit and entry is not None
                 and entry.get('index') == 0 and entry.get('byte_offset') == 0
                 and entry.get('bytes') == unit and obj.get('index_sha256') == sources[1]['sha256'])
    # This is not a full RGB bytewise verification; the index is verified but frame hashes aren't rechecked.
    return {'status': 'INDEX_AND_SIZE_VERIFIED_RAW_BYTES_NOT_REHASHED' if integrity else 'ARCHIVE_VALIDATION_FAILED',
            'frames_declared': frames, 'sources': sources,
            'metadata_fields_first_frame': sorted(k for k in entry if k in
                 {'color_seq','depth_seq','capture_return_monotonic_ns','device_timestamp',
                  'exposure','gain','gamma','white_balance','exposure_ms'}) if entry else []}


def classify_session(session):
    """One session from core_corpus.examine_corpus; categorize without inference."""
    run = Path(session['path']).resolve(strict=True)
    rgb = _raw_rgb_archive(run)
    # Detect actual source files, not metadata pretending to contain pixels.
    raw_depth = sorted((run / 'frames' / 'depth').glob('*.depth')) if (run / 'frames' / 'depth').is_dir() else []
    raw_ir = sorted((run / 'frames' / 'ir').glob('*.ir')) if (run / 'frames' / 'ir').is_dir() else []
    # Alternate native recorder layout; presence alone is not integrity verification.
    if not raw_depth and (run / 'kinect' / 'frames' / 'depth').is_dir():
        raw_depth = sorted((run / 'kinect' / 'frames' / 'depth').glob('*.depth'))
    if not raw_ir and (run / 'kinect' / 'frames' / 'ir').is_dir():
        raw_ir = sorted((run / 'kinect' / 'frames' / 'ir').glob('*.ir'))
    for p in (raw_depth[:1] + raw_ir[:1]):
        if p.is_symlink():
            raise ValueError(f'Symlinked camera evidence: {p}')
    # True only for successful archive validation; partial/corrupt sources do not receive a full-camera category.
    rgb_ok = rgb['status'] == 'INDEX_AND_SIZE_VERIFIED_RAW_BYTES_NOT_REHASHED'
    paired = session.get('reference_status') == 'REFERENCE_VALID' and any(
        row.get('region') == 'forehead' and row.get('method') == 'baseline_green'
        and row.get('reference_valid_windows', 0) > 0 for row in session.get('method_results', []))
    camera_available = rgb_ok or bool(raw_depth) or bool(raw_ir)
    if paired and camera_available:
        category = 'CAMERA_AND_REFERENCE_EVIDENCE'
    elif paired:
        category = 'OPTICAL_AND_REFERENCE_ONLY'
    else:
        category = 'INCOMPLETE_FOR_REFERENCE_ACCURACY'
    metadata = {'capture_host_timestamps': 'PRESENT' if 'capture_return_monotonic_ns' in rgb.get('metadata_fields_first_frame',[]) else 'NOT_ESTABLISHED',
                'camera_color_sequences': 'PRESENT' if 'color_seq' in rgb.get('metadata_fields_first_frame',[]) else 'NOT_ESTABLISHED',
                'exposure': 'PRESENT' if 'exposure' in rgb.get('metadata_fields_first_frame',[]) or 'exposure_ms' in rgb.get('metadata_fields_first_frame',[]) else 'NOT_ESTABLISHED',
                'gain': 'PRESENT' if 'gain' in rgb.get('metadata_fields_first_frame',[]) else 'NOT_ESTABLISHED',
                'gamma': 'PRESENT' if 'gamma' in rgb.get('metadata_fields_first_frame',[]) else 'NOT_ESTABLISHED'}
    return {'category': category,
            'reference_valid': paired, 'optical_log_present': bool(session.get('kinect_logs')),
            'camera': {'rgb': rgb, 'depth': {'status': 'PRESENT_UNVERIFIED' if raw_depth else 'NOT_PRESERVED', 'files':len(raw_depth), 'example':str(raw_depth[0]) if raw_depth else None},
                       'ir': {'status':'PRESENT_UNVERIFIED' if raw_ir else 'NOT_PRESERVED', 'files':len(raw_ir), 'example':str(raw_ir[0]) if raw_ir else None},
                       'metadata':metadata},
            'analysis_limits': ['Category describes evidence availability, not pulse accuracy or physical cause.',
                 'Full RGB frame SHA256 is not recalculated in this inventory.',
                 'Missing device metadata cannot be inferred from host timestamps.']}
