"""KinectTrace Core integration for an explicitly selected native hardware session.

USBTrace remains independently reusable. Core verifies journal/payload/calibration
integrity and reconciles only semantically comparable observations. No capture.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
import json
import os

from .usbtrace import USBTraceError, examine_usb_session, _hash_file, _read_jsonl, _source_file
from .depth_assembly import examine_depth_assembly, reconcile_depth_assembly


class HardwareCoreError(ValueError):
    pass


def _frame_path(base: Path, relative, issues):
    if not isinstance(relative, str):
        issues.append('INVALID_FRAME_PATH')
        return None
    rel = Path(relative)
    if rel.is_absolute() or '..' in rel.parts or not rel.parts:
        issues.append(f'UNSAFE_FRAME_PATH: {relative}')
        return None
    p = base.joinpath(rel)
    if p.is_symlink() or not p.is_file() or not p.resolve().is_relative_to(base):
        issues.append(f'MISSING_OR_UNSAFE_FRAME_PAYLOAD: {relative}')
        return None
    return p



def _reconcile_iso_to_depth_journal(usb, depth_frames):
    """Conservative packet/journal comparison. Never infer a missing frame from time alone.

    Frame arrival offsets and transfer callback times use different origins.
    Align only if TWO distinct runtime samples match journal sequence AND
    device timestamp, and independently imply exactly the same host origin.
    No parser assembly log or transfer-to-frame IDs are present in this schema.
    """
    iso = (usb.get('usb_stream') or {}).get('isochronous_packets') or {}
    failures = iso.get('non_completed_packet_records') or []
    result = {
        'status': 'NOT_ESTABLISHED_NO_PACKET_TO_FRAME_ASSEMBLY_EVIDENCE',
        'packet_errors_observed': len(failures) if iso.get('status') == 'OBSERVED' else None,
        'journal_depth_frames': len(depth_frames),
        'journal_internal_missing_sequences': None,
        'clock_alignment': 'NOT_ESTABLISHED',
        'alignment_anchors': [],
        'packet_observations': [],
        'limitations': [
            'USB callback time is not a depth packet assembly identifier.',
            'A depth frame absent from the journal cannot be assigned from the next recorded frame alone.',
            'Packet errors cannot be equated with incomplete or missing frames without parser assembly evidence.',
        ],
    }
    prev = None
    gaps = []
    for row in depth_frames:
        seq = row.get('sequence')
        if type(seq) is int and prev is not None:
            advance = (seq - prev) & 0xffffffff
            if 1 < advance < 0x80000000:
                gaps.append({'previous_sequence':prev,'next_sequence':seq,'missing_count':advance-1})
        prev = seq
    result['journal_internal_missing_sequences'] = sum(g['missing_count'] for g in gaps)
    result['journal_sequence_gaps'] = gaps
    if iso.get('status') != 'OBSERVED':
        result['status'] = 'NOT_ESTABLISHED_NO_ISO_PACKET_EVIDENCE'
        return result
    if not failures:
        result['status'] = 'NO_FAILED_ISO_PACKETS_OBSERVED'
        return result
    snapshots = (usb.get('runtime_statistics') or {}).get('stream_snapshots') or {}
    rows_by_key = {}
    for row in depth_frames:
        seq, dev, offset = row.get('sequence'), row.get('device_timestamp'), row.get('arrival_offset_us')
        if all(type(x) is int for x in (seq,dev,offset)) and offset >= 0:
            rows_by_key.setdefault((seq,dev), []).append(offset)
    origins = []
    anchors = []
    for phase in ('after_start','before_stop'):
        snapshot = (snapshots.get(phase) or {}).get('depth') or {}
        seq, dev, absolute = (snapshot.get('last_sequence'), snapshot.get('last_device_timestamp'),
                               snapshot.get('last_arrival_timestamp_us'))
        if not all(type(x) is int for x in (seq,dev,absolute)):
            continue
        offsets = rows_by_key.get((seq,dev), [])
        if len(offsets) == 1:
            origin = absolute - offsets[0]
            origins.append(origin)
            anchors.append({'phase':phase, 'sequence':seq, 'device_timestamp':dev,
                            'journal_arrival_offset_us':offsets[0],
                            'runtime_arrival_monotonic_us':absolute, 'derived_host_origin_us':origin})
    result['alignment_anchors'] = anchors
    if len(anchors) < 2 or len({a['sequence'] for a in anchors}) < 2 or len(set(origins)) != 1:
        result['clock_alignment'] = 'NOT_ESTABLISHED_INSUFFICIENT_OR_CONFLICTING_ANCHORS'
        result['packet_observations'] = [{**e, 'association':'NOT_ESTABLISHED_CLOCK_ALIGNMENT'} for e in failures]
        return result
    origin = origins[0]
    result['clock_alignment'] = 'EXACT_TWO_INDEPENDENT_RUNTIME_JOURNAL_ANCHORS'
    result['derived_host_origin_us'] = origin
    ordered = sorted((row['arrival_offset_us'], row['sequence']) for row in depth_frames
                     if type(row.get('arrival_offset_us')) is int and type(row.get('sequence')) is int)
    import bisect
    arrivals = [r[0] for r in ordered]
    for record in failures:
        time = record.get('host_monotonic_us')
        if type(time) is not int:
            result['packet_observations'].append({**record,'association':'NOT_ESTABLISHED_INVALID_TIMESTAMP'})
            continue
        offset = time - origin
        i = bisect.bisect_left(arrivals, offset)
        previous = ordered[i-1] if i else None
        following = ordered[i] if i < len(ordered) else None
        obs = {**record, 'estimated_journal_offset_us': offset,
               'previous_depth_frame': {'sequence':previous[1], 'arrival_offset_us':previous[0]} if previous else None,
               'next_depth_frame': {'sequence':following[1], 'arrival_offset_us':following[0]} if following else None,
               'association':'TEMPORAL_BRACKET_ONLY_NO_ASSEMBLY_JOIN' if previous and following
                             else 'OUTSIDE_RECORDED_DEPTH_FRAME_BOUNDS'}
        if previous and following:
            adv = (following[1]-previous[1]) & 0xffffffff
            obs['depth_sequence_ids_missing_in_bracket'] = adv-1 if 1 <= adv < 0x80000000 else None
        result['packet_observations'].append(obs)
    result['status'] = 'TEMPORAL_ASSOCIATION_ONLY_NO_ASSEMBLY_JOIN'
    return result


def examine_hardware_session(session):
    """Read, validate and reconcile one explicit hardware evidence bundle in memory."""
    root = Path(session).expanduser().resolve(strict=True)
    usb = examine_usb_session(root)
    rec = root / 'recording'
    if rec.is_symlink() or not rec.is_dir():
        raise HardwareCoreError('MISSING_OR_UNSAFE_RECORDING')
    rec = rec.resolve()
    journal = _source_file(root, 'recording/frames.ndjson')
    manifest_file = _source_file(root, 'recording/manifest.json')
    marker = _source_file(root, 'recording/recording.complete', required=False)
    try:
        manifest = json.loads(manifest_file.read_text(encoding='utf-8'))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise HardwareCoreError('INVALID_MANIFEST') from exc
    if not isinstance(manifest, dict):
        raise HardwareCoreError('INVALID_MANIFEST_OBJECT')
    rows = _read_jsonl(journal)
    issues = list(usb['issues'])
    calibration = manifest.get('calibration', {})
    p0_rel = calibration.get('p0') if isinstance(calibration, dict) else None
    p0 = _frame_path(rec, p0_rel, issues)
    if p0 is None:
        issues.append('MISSING_FACTORY_P0')
    streams = defaultdict(list)
    file_hashes = {
        'recording/frames.ndjson': _hash_file(journal),
        'recording/manifest.json': _hash_file(manifest_file),
    }
    if marker is not None:
        file_hashes['recording/recording.complete'] = _hash_file(marker)
    else:
        issues.append('MISSING_RECORDING_COMPLETE')
    if p0:
        file_hashes['recording/' + str(p0.relative_to(rec))] = _hash_file(p0)
    for i, row in enumerate(rows):
        stream = row.get('stream')
        if stream not in ('color', 'depth', 'ir'):
            issues.append(f'FRAME_{i}: INVALID_STREAM')
            continue
        streams[stream].append(row)
        relative = row.get('path')
        payload = _frame_path(rec, relative, issues)
        if payload is not None:
            expected = row.get('byte_count')
            if type(expected) is not int or expected != payload.stat().st_size:
                issues.append(f'FRAME_{i}: BYTE_COUNT_MISMATCH')
            file_hashes['recording/' + str(payload.relative_to(rec))] = _hash_file(payload)
    sequence = {}
    for name, frames in streams.items():
        prev = None
        prev_arrival = None
        prev_device = None
        gaps = []
        timestamp_issues = []
        timestamp_samples = 0
        last_device = None
        last_arrival_offset = None
        for frame_idx, row in enumerate(frames):
            arrival = row.get('arrival_offset_us')
            device = row.get('device_timestamp')
            # Journal arrival offsets are relative to the recorder's origin;
            # driver last_arrival_timestamp_us is absolute host monotonic.
            # Compare ordering only, never absolute values across origins.
            if type(arrival) is int and arrival >= 0:
                if prev_arrival is not None and arrival < prev_arrival:
                    timestamp_issues.append(f'{name}: ARRIVAL_OFFSET_REGRESSION_AT_{frame_idx}')
                prev_arrival = arrival
                last_arrival_offset = arrival
                timestamp_samples += 1
            else:
                timestamp_issues.append(f'{name}: INVALID_ARRIVAL_OFFSET_AT_{frame_idx}')
            if type(device) is int and 0 <= device <= 0xffffffff:
                if prev_device is not None:
                    delta = (device - prev_device) & 0xffffffff
                    if delta >= 0x80000000:
                        timestamp_issues.append(f'{name}: DEVICE_TIMESTAMP_REGRESSION_AT_{frame_idx}')
                prev_device = device
                last_device = device
            else:
                timestamp_issues.append(f'{name}: INVALID_DEVICE_TIMESTAMP_AT_{frame_idx}')
            s = row.get('sequence')
            if type(s) is not int or s < 0 or s > 0xffffffff:
                issues.append(f'{name}: INVALID_SEQUENCE')
                continue
            if prev is not None:
                advance = (s - prev) & 0xffffffff
                if advance == 0 or advance >= 0x80000000:
                    issues.append(f'{name}: DUPLICATE_OR_REGRESSION')
                elif advance > 1:
                    gaps.append({'previous_sequence': prev, 'next_sequence': s,
                                 'skipped_sequence_ids': advance - 1})
            prev = s
        issues.extend(timestamp_issues)
        sequence[name] = {
            'records': len(frames), 'gaps': gaps,
            'internal_skipped_sequence_ids': sum(g['skipped_sequence_ids'] for g in gaps),
            'journal_timestamp_evidence': {
                'arrival_offset_samples': timestamp_samples,
                'last_arrival_offset_us': last_arrival_offset,
                'last_device_timestamp': last_device,
                'validation': 'MONOTONIC_WITH_WRAP32' if not timestamp_issues else 'INCONSISTENT',
            },
        }

    runtime_reconciliation = {}
    snapshots = usb['runtime_statistics'].get('stream_snapshots', {})
    before_stop = snapshots.get('before_stop', {})
    for name in ('color', 'ir', 'depth'):
        stat = before_stop.get(name)
        if stat is None:
            runtime_reconciliation[name] = {'status': 'NOT_ESTABLISHED_NO_BEFORE_STOP_STATISTICS'}
            continue
        decoded = stat.get('decoded_frames')
        gaps = stat.get('sequence_gaps')
        if type(decoded) is not int or type(gaps) is not int or decoded < 0 or gaps < 0:
            issues.append(f'{name}: INVALID_RUNTIME_STATISTICS')
            runtime_reconciliation[name] = {'status': 'INVALID_STATISTICS'}
            continue
        observed = sequence.get(name, {'records': 0, 'internal_skipped_sequence_ids': 0})
        count = observed['records']
        journal_gap = observed['internal_skipped_sequence_ids']
        driver_last_device = stat.get('last_device_timestamp')
        driver_last_arrival = stat.get('last_arrival_timestamp_us')
        if (type(driver_last_device) is not int or not 0 <= driver_last_device <= 0xffffffff or
                type(driver_last_arrival) is not int or driver_last_arrival < 0):
            issues.append(f'{name}: INVALID_RUNTIME_CLOCK_FIELDS')
            runtime_reconciliation[name] = {'status': 'INVALID_STATISTICS'}
            continue
        journal_time = observed.get('journal_timestamp_evidence', {})
        recorded_last_device = journal_time.get('last_device_timestamp')
        # The last decoded frame need not be the last persisted frame. Record
        # modular offset only; do not assert equality or infer dropped packets.
        device_delta = ((driver_last_device - recorded_last_device) & 0xffffffff
                        if recorded_last_device is not None else None)
        # These counters reflect different populations. Comparison is diagnostic,
        # never a proof of causal USB packet loss or a forced equality contract.
        runtime_reconciliation[name] = {
            'status': 'COUNTS_COMPARED_NOT_ATTRIBUTED',
            'driver_decoded_frames': decoded,
            'journal_recorded_frames': count,
            'decoded_minus_recorded': decoded - count,
            'driver_sequence_gaps': gaps,
            'journal_internal_skipped_sequence_ids': journal_gap,
            'gap_count_difference': gaps - journal_gap,
            'timestamp_comparison': {
                'status': 'CLOCK_DOMAINS_NOT_DIRECTLY_COMPARABLE',
                'driver_last_device_timestamp': driver_last_device,
                'journal_last_device_timestamp': recorded_last_device,
                'driver_minus_journal_device_ticks_mod32': device_delta,
                'driver_last_arrival_timestamp_us_absolute': driver_last_arrival,
                'journal_last_arrival_offset_us_relative': journal_time.get('last_arrival_offset_us'),
                'clock_alignment': 'NOT_ESTABLISHED_NO_CAPTURE_MONOTONIC_ORIGIN',
            },
            'count_semantics': 'driver decoded vs writer persisted (not equivalent populations)',
            'gap_semantics': 'driver decoded stream vs journal internal sequences (boundary differences possible)',
        }
    packet_depth = _reconcile_iso_to_depth_journal(usb, streams.get('depth', []))
    # Existing USBTrace and legacy temporal reconciliation remain unchanged.
    # Optional FrameTrace parser provenance is independently usable.
    assembly = examine_depth_assembly(root)
    assembly_reconciliation = reconcile_depth_assembly(assembly, usb, streams.get('depth', []))
    if assembly['source_integrity'] is not None:
        file_hashes['depth_assembly.jsonl'] = assembly['source_integrity']
    if assembly['status'] == 'EVIDENCE_INCONSISTENT':
        issues.extend(assembly['issues'] or ['DEPTH_ASSEMBLY: INVALID_OR_EMPTY_JOURNAL'])
    status = 'EVIDENCE_VALIDATED_LIMITED_ATTRIBUTION' if not issues else 'EVIDENCE_INCONSISTENT'
    return {
        'schema': 'kinecttrace.core.native_hardware.v1',
        'status': status, 'session': root.name,
        'source_policy': 'READ_ONLY',
        'device_identity': manifest.get('device'),
        'frame_evidence': {
            'counts': {k: len(v) for k,v in streams.items()},
            'sequence': sequence,
            'completion_marker_present': marker is not None,
            'factory_p0_bytes': p0.stat().st_size if p0 else None,
            'clock_declarations': manifest.get('clocks', 'NOT_RECORDED'),
        },
        'runtime_frame_reconciliation': runtime_reconciliation,
        'iso_depth_reconciliation': packet_depth,
        'depth_assembly_reconciliation': assembly_reconciliation,
        'instrument_reports': {'USBTrace': usb, 'FrameTrace.DepthAssembly': assembly},
        'integrity': {'status': 'CURRENT_SHA256_SNAPSHOT_ONLY',
                      'files_hashed': len(file_hashes) + len(usb['source_files']),
                      'files': {**usb['source_files'], **file_hashes},
                      'historical_hash_comparison': 'NOT_ESTABLISHED'},
        'issues': issues,
        'forensic_limits': [
            'No implicit match between native hardware evidence and separate PulseTrace recordings.',
            'USB command transactions are not USB RGB/depth stream-transfer evidence.',
            'SHA-256 snapshot proves current bytes, not historical immutability.',
            'Unavailable IR journal evidence is not a zero-IR-hardware observation.',
            'Reported counters do not establish a physical cause of loss.',
        ],
    }


def publish_hardware_session(session, *, output):
    """Write one new derived report outside the immutable evidence tree."""
    root = Path(session).expanduser().resolve(strict=True)
    dest = Path(output).expanduser().resolve()
    if dest.suffix != '.json' or dest.is_relative_to(root):
        raise HardwareCoreError('UNSAFE_REPORT_DESTINATION')
    if dest.exists():
        raise HardwareCoreError('REFUSING_TO_OVERWRITE_REPORT')
    report = examine_hardware_session(root)
    if report['status'] == 'EVIDENCE_INCONSISTENT':
        raise HardwareCoreError('BLOCK_PUBLICATION_INVALID_EVIDENCE: ' + str(report['issues'][:5]))
    data = (json.dumps(report, indent=2, sort_keys=True) + '\n').encode('utf-8')
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open('xb') as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    return {'status': report['status'], 'report': str(dest),
            'files_hashed': report['integrity']['files_hashed']}


# KINECTTRACE_V7_HARDWARECORE_ADAPTER_V1
# Explicit native V7 compatibility; legacy HardwareCore remains unmodified in behavior.
_kt_v7_legacy_examine_hardware_session = examine_hardware_session

def examine_hardware_session(session):
    from .v7_hardware_adapter import is_v7_recording, examine_v7_hardware_session
    if is_v7_recording(session):
        from .v7_hardware_adapter import _case_root, _json
        case = _case_root(session)
        if (_json(case / 'kinecttrace_acceptance.json').get('status') == 'PASS'
                and _json(case / 'kinecttrace_full_capture_contract.json').get('status') == 'PASS'):
            return examine_v7_hardware_session(session)
    # KINECTTRACE_STANDALONE_FAILED_CASE_V1
    from .standalone_failed_case import is_standalone_case, examine_standalone_case
    if is_standalone_case(session):
        return examine_standalone_case(session)
    return _kt_v7_legacy_examine_hardware_session(session)
