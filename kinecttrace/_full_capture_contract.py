#!/usr/bin/env python3
"""Full KinectTrace acquisition evidence contract (read-only, entire session).

This is NOT a sensor driver and does not invent unsupported fields. The acquisition
bridge emits per-frame metadata; existing libfreenect2 tracing emits journals.
Never label the session PASS unless these outputs reconcile after capture.
"""
from __future__ import annotations
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
from ._archive_acceptance import verify_archive

FRAME_FIELDS = ('color_seq', 'depth_seq', 'ir_seq', 'color_timestamp',
                'depth_timestamp', 'ir_timestamp', 'color_arrival_us',
                'depth_arrival_us', 'ir_arrival_us', 'color_exposure',
                'color_gain', 'color_gamma', 'color_format',
                'capture_return_monotonic_ns', 'metadata_schema')
STREAMS = {'color_bgra': 1920 * 1080 * 4,
           'color_device': 1920 * 1080 * 4,
           'depth_native': 512 * 424 * 4,
           'ir_native': 512 * 424 * 4}
JOURNALS = ('usb_stream.jsonl', 'usb_commands.jsonl',
            'depth_assembly.jsonl', 'hardware_readbacks.jsonl')
PHASES = ('after_start', 'before_stop')


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as src:
        for piece in iter(lambda: src.read(4 * 1024 * 1024), b''):
            h.update(piece)
    return h.hexdigest()


def audit(session: Path, journal: Path, *, verify_bytes=True, archive_result=None):
    session = Path(session).resolve()
    journal = Path(journal).resolve()
    root = session / 'kinect' / 'rgb_evidence'
    reasons = []
    results = {'schema': 'kinecttrace.full_capture_contract.v1',
               'session': str(session), 'journal_directory': str(journal),
               'frame_count': 0, 'source_sequence_holes': {},
               'frame_metadata': {}, 'streams': {}, 'journals': {},
               'camera_readbacks': {}, 'runtime': {}, 'calibration': {},
               'attribution': {'usb_packet_to_frame': 'NOT_ESTABLISHED',
                               'rgb_to_depth_face_registration': 'NOT_ESTABLISHED'},
               'limits': ['Only fields actually exposed by the installed driver can be recorded.',
                          'A completed archive does not establish loss-free USB-to-frame delivery.'],
               'status': 'FAIL', 'failures': reasons}
    def fail(code):
        if code not in reasons: reasons.append(code)
    manifest_path = root / 'manifest.json'
    try:
        manifest = json.loads(manifest_path.read_text())
        if not isinstance(manifest, dict): raise ValueError('manifest not an object')
    except (OSError, ValueError) as exc:
        manifest = {}
        fail('MISSING_OR_INVALID_MANIFEST')
        results['manifest_error'] = str(exc)
    if manifest.get('status') != 'COMPLETE': fail('ARCHIVE_INCOMPLETE')
    for key in ('queue_overflow_frames', 'failed_writes', 'submit_failures'):
        if manifest.get(key, 0): fail('WRITER_' + key.upper())
    if not isinstance(manifest.get('frames'), int) or manifest['frames'] <= 0:
        fail('INVALID_FRAME_COUNT')
    cal = manifest.get('calibration')
    results['calibration']['camera_intrinsics_present'] = isinstance(cal, dict) and bool(cal)
    if not results['calibration']['camera_intrinsics_present']:
        fail('MISSING_CAMERA_INTRINSICS')
    index = root / 'frames.ndjson'
    missing, invalid = Counter(), Counter()
    previous = {}
    gap_count = Counter()
    actual = 0
    if not index.is_file():
        fail('MISSING_FRAMES_INDEX')
    else:
        try:
            sequence_gaps = []
            sequence_previous_rows = {}
            for lineno, raw in enumerate(index.open('r', encoding='utf8'), 1):
                if not raw.strip(): fail('EMPTY_FRAME_INDEX_LINE'); continue
                try: row = json.loads(raw)
                except ValueError: fail('FRAME_INDEX_INVALID_JSON'); continue
                if not isinstance(row, dict): fail('FRAME_INDEX_NOT_OBJECT'); continue
                actual += 1
                for field in FRAME_FIELDS:
                    if field not in row or row[field] is None:
                        missing[field] += 1
                        continue
                    value = row[field]
                    if field == 'metadata_schema':
                        if value != 'kinecttrace.frame_evidence.v1': invalid[field] += 1
                    elif field in ('color_exposure', 'color_gain', 'color_gamma'):
                        if (isinstance(value, bool) or not isinstance(value, (int, float))
                            or not math.isfinite(value) or value <= 0): invalid[field] += 1
                    elif isinstance(value, bool) or not isinstance(value, int) or value < 0:
                        invalid[field] += 1
                for field in ('color_seq', 'depth_seq', 'ir_seq'):
                    cur = row.get(field)
                    if type(cur) is not int: continue
                    if field in previous:
                        diff = cur - previous[field]
                        if diff <= 0:
                            invalid[field + '_not_increasing'] += 1
                        elif diff > 1:
                            gap_count[field] += diff - 1
                            old = sequence_previous_rows[field]
                            timestamp_field = field.removesuffix('_seq') + '_timestamp'
                            arrival_field = field.removesuffix('_seq') + '_arrival_us'
                            sequence_gaps.append({
                                'stream': field.removesuffix('_seq'),
                                'missing_first_sequence': previous[field] + 1,
                                'missing_last_sequence': cur - 1,
                                'missing_count': diff - 1,
                                'archive_index_before': old.get('index'),
                                'archive_index_after': row.get('index'),
                                'sequence_before': previous[field],
                                'sequence_after': cur,
                                'device_timestamp_before': old.get(timestamp_field),
                                'device_timestamp_after': row.get(timestamp_field),
                                'arrival_us_before': old.get(arrival_field),
                                'arrival_us_after': row.get(arrival_field),
                            })
                    previous[field] = cur
                    sequence_previous_rows[field] = row
                for field in ('capture_return_monotonic_ns', 'color_arrival_us',
                              'depth_arrival_us', 'ir_arrival_us'):
                    cur = row.get(field)
                    if not isinstance(cur, int): continue
                    key = 'time_' + field
                    if key in previous and cur < previous[key]:
                        invalid[field + '_regressed'] += 1
                    previous[key] = cur
        except (OSError, UnicodeError) as exc:
            fail('CANNOT_READ_FRAME_INDEX'); results['index_error'] = str(exc)
    results['frame_count'] = actual
    results['frame_metadata'] = {'checked': actual, 'missing': dict(missing),
                                 'invalid': dict(invalid)}
    results['source_sequence_holes'] = dict(gap_count)
    details = locals().get('sequence_gaps', [])
    results['source_sequence_gap_details'] = details
    results['source_sequence_gap_summary'] = {
        'missing_sequence_values_by_stream': dict(gap_count),
        'gap_intervals': len(details),
        'cause': 'UNDETERMINED',
        'attribution': 'Frame-index sequence jumps alone cannot localize loss to USB, parser, acquisition, or archive.',
        'note': 'Counts across streams must not be summed as independently lost frames.',
    }
    if missing: fail('PER_FRAME_CAMERA_METADATA_MISSING')
    if invalid: fail('PER_FRAME_CAMERA_METADATA_INVALID')
    if gap_count: fail('ACQUISITION_SEQUENCE_GAPS')
    if actual != manifest.get('frames'): fail('ARCHIVE_INDEX_COUNT_MISMATCH')
    if actual == 0: fail('NO_CAPTURED_FRAMES')
    if index.is_file() and verify_bytes:
        expected = manifest.get('index_sha256')
        observed = digest(index)
        results['frame_index_sha256'] = observed
        if expected != observed: fail('FRAME_INDEX_SHA256_MISMATCH')
    # Source stream hashes refer to uncompressed driver bytes, not .zst file bytes.
    # Reconcile the native length-prefixed Zstd records without modifying evidence.
    archive_checks, archive_ok = archive_result if archive_result is not None else verify_archive(root)
    for name in STREAMS:
        reported_name = manifest.get('stream_files', {}).get(
            name, name + ('.frames.zst' if manifest.get('storage_codec') == 'zstd-frame-v1' else '.frames'))
        reported = root / reported_name
        verdict = archive_checks.get(name, 'FAIL_UNAVAILABLE')
        results['streams'][name] = {
            'present': reported.is_file(),
            'storage_codec': manifest.get('storage_codec', 'raw-frame-v1'),
            'stored_bytes': reported.stat().st_size if reported.is_file() else 0,
            'source_bytes_expected': actual * STREAMS[name],
            'verification': verdict,
        }
        if not verdict.startswith('PASS'):
            fail('STREAM_VERIFY_FAILED_' + name.upper())
    for key in ('frame_manifest', 'frame_index', 'frame_metadata', 'calibration'):
        if not archive_checks.get(key, '').startswith('PASS'):
            fail('ARCHIVE_VERIFY_FAILED_' + key.upper())
    counts = {}
    readback_phases, runtime_phases = set(), set()
    setting_status = Counter()
    for name in JOURNALS:
        path = journal / name
        data = {'exists': path.is_file(), 'rows': 0, 'events': {}, 'invalid_rows': 0}
        counts_for_file = Counter()
        if not path.is_file():
            fail('MISSING_JOURNAL_' + name.upper())
        else:
            with path.open('r', encoding='utf8', errors='replace') as f:
                for line in f:
                    if not line.strip(): data['invalid_rows'] += 1; continue
                    try: item = json.loads(line)
                    except ValueError: data['invalid_rows'] += 1; continue
                    if not isinstance(item, dict): data['invalid_rows'] += 1; continue
                    data['rows'] += 1
                    event = str(item.get('event', 'UNLABELED'))
                    counts_for_file[event] += 1
                    if name == 'hardware_readbacks.jsonl':
                        phase = item.get('phase')
                        if event == 'camera_readback':
                            readback_phases.add(phase)
                            setting_status[(str(phase), str(item.get('setting')),
                                            str(item.get('status')))] += 1
                        if event == 'runtime_stream_statistics':
                            runtime_phases.add(phase)
            if data['rows'] == 0: fail('EMPTY_JOURNAL_' + name.upper())
            if data['invalid_rows']: fail('CORRUPT_JOURNAL_' + name.upper())
            if verify_bytes: data['sha256'] = digest(path)
        data['events'] = dict(counts_for_file)
        counts[name] = counts_for_file
        results['journals'][name] = data
    rb = counts.get('hardware_readbacks.jsonl', Counter())
    if not rb.get('camera_readback'): fail('CAMERA_READBACKS_NOT_CAPTURED')
    if not rb.get('runtime_stream_statistics'): fail('RUNTIME_STREAM_STATS_NOT_CAPTURED')
    # KINECTTRACE_NATIVE_STOP_BEFORE_READBACKS_V1
    # Legacy archives truthfully contain before_stop; new archives contain
    # after_stop, because actual device->stop() precedes the slow readbacks.
    shutdown_phase = ('after_stop' if ('after_stop' in readback_phases or
                                        'after_stop' in runtime_phases)
                      else 'before_stop')
    for phase in ('after_start', shutdown_phase):
        if phase not in readback_phases: fail('CAMERA_READBACK_PHASE_MISSING_' + phase.upper())
        if phase not in runtime_phases: fail('RUNTIME_STATS_PHASE_MISSING_' + phase.upper())
    results['camera_readbacks'] = {'phases': sorted(str(x) for x in readback_phases),
                                   'setting_status': [dict(phase=p, setting=s, status=st, count=n)
                                                      for (p, s, st), n in sorted(setting_status.items())]}
    results['runtime'] = {'phases': sorted(str(x) for x in runtime_phases),
                          'stream_snapshots': rb.get('runtime_stream_statistics', 0)}
    if not counts.get('depth_assembly.jsonl', Counter()): fail('DEPTH_ASSEMBLY_NOT_CAPTURED')
    if not counts.get('usb_stream.jsonl', Counter()): fail('USB_STREAM_NOT_CAPTURED')
    if not counts.get('usb_commands.jsonl', Counter()): fail('USB_COMMANDS_NOT_CAPTURED')
    p0 = journal / 'factory_p0.bin'
    results['calibration']['factory_p0_bytes'] = p0.stat().st_size if p0.is_file() else 0
    if not p0.is_file() or p0.stat().st_size < 1_000_000:
        fail('MISSING_OR_SHORT_FACTORY_P0')
    elif verify_bytes: results['calibration']['factory_p0_sha256'] = digest(p0)
    results['status'] = 'PASS' if not reasons else 'FAIL'
    return results


