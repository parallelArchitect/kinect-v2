"""Standalone, read-only USBTrace analysis of an explicitly selected Kinect v2 session.

This instrument does not acquire hardware, mutate sources, or infer packet loss
from command transactions. Missing sources are coverage failures, not zero events.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
import json
import re


class USBTraceError(ValueError):
    pass


def _source_file(root: Path, relative: str, *, required: bool = True):
    path = root / relative
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise USBTraceError(f'UNSAFE_SOURCE: {relative}')
    if not path.is_file():
        if required:
            raise USBTraceError(f'MISSING_SOURCE: {relative}')
        return None
    if not path.resolve().is_relative_to(root):
        raise USBTraceError(f'ESCAPING_SOURCE: {relative}')
    return path


def _read_jsonl(path: Path):
    out = []
    with path.open(encoding='utf-8') as handle:
        for index, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                raise USBTraceError(f'INVALID_JSONL: {path.name}:{index}: {exc.msg}') from exc
            if not isinstance(obj, dict):
                raise USBTraceError(f'NON_OBJECT_JSONL: {path.name}:{index}')
            out.append(obj)
    return out


def _hash_file(path: Path):
    h = sha256()
    with path.open('rb') as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b''):
            h.update(block)
    return {'sha256': h.hexdigest(), 'bytes': path.stat().st_size}


def _integer(value):
    return type(value) is int


def _verify_transfer(event, index, issues):
    prefix = f'TRANSFER_{index}'
    for key in ('command_id', 'sequence', 'endpoint', 'requested_bytes',
                'transferred_bytes', 'libusb_status', 'start_monotonic_ns', 'end_monotonic_ns'):
        if not _integer(event.get(key)):
            issues.append(f'{prefix}: INVALID_{key}')
            return
    n, transferred = event['requested_bytes'], event['transferred_bytes']
    if n < 0 or transferred < 0 or transferred > n:
        issues.append(f'{prefix}: INVALID_TRANSFER_SIZE')
    if event['end_monotonic_ns'] < event['start_monotonic_ns']:
        issues.append(f'{prefix}: NONMONOTONIC_TRANSFER_TIME')
    if event.get('stage') not in ('send', 'response_data', 'response_complete'):
        issues.append(f'{prefix}: INVALID_STAGE')
    payload = event.get('payload_hex')
    if not isinstance(payload, str):
        issues.append(f'{prefix}: MISSING_RAW_PAYLOAD')
    else:
        try:
            raw = bytes.fromhex(payload)
        except ValueError:
            issues.append(f'{prefix}: INVALID_PAYLOAD_HEX')
        else:
            # The send payload is the *submitted* command buffer, not the
            # number of bytes actually transferred by libusb. In particular,
            # a timed-out send can preserve all requested bytes while reporting
            # transferred_bytes=0. Receive-stage payloads are observed bytes.
            expected = n if event.get('stage') == 'send' else transferred
            if len(raw) != expected:
                issues.append(f'{prefix}: PAYLOAD_BYTE_COUNT_MISMATCH')


# Values are libusb_transfer_status enumerators, distinct from libusb error codes.
_LIBUSB_TRANSFER_STATUS = {
    0: 'LIBUSB_TRANSFER_COMPLETED', 1: 'LIBUSB_TRANSFER_ERROR',
    2: 'LIBUSB_TRANSFER_TIMED_OUT', 3: 'LIBUSB_TRANSFER_CANCELLED',
    4: 'LIBUSB_TRANSFER_STALL', 5: 'LIBUSB_TRANSFER_NO_DEVICE',
    6: 'LIBUSB_TRANSFER_OVERFLOW',
}
_LIBUSB_ERRORS = {
    0: 'LIBUSB_SUCCESS', -1: 'LIBUSB_ERROR_IO',
    -2: 'LIBUSB_ERROR_INVALID_PARAM', -3: 'LIBUSB_ERROR_ACCESS',
    -4: 'LIBUSB_ERROR_NO_DEVICE', -5: 'LIBUSB_ERROR_NOT_FOUND',
    -6: 'LIBUSB_ERROR_BUSY', -7: 'LIBUSB_ERROR_TIMEOUT',
    -8: 'LIBUSB_ERROR_OVERFLOW', -9: 'LIBUSB_ERROR_PIPE',
    -10: 'LIBUSB_ERROR_INTERRUPTED', -11: 'LIBUSB_ERROR_NO_MEM',
    -12: 'LIBUSB_ERROR_NOT_SUPPORTED', -99: 'LIBUSB_ERROR_OTHER',
}
_POOL_RE = re.compile(r'transfer pool sizes\s+rgb:\s*(\d+)\*\d+\s+ir:\s*(\d+)\*\d+\*\d+')


def _stream_forensics(root: Path, issues: list[str], hashes: dict):
    """Analyze real libusb callbacks against this session's logged pool sizes.

    Classification is descriptive, not proof of a particular cancel() caller.
    The full callback evidence remains in the immutable JSONL source.
    """
    source = _source_file(root, 'usb_stream.jsonl', required=False)
    if source is None:
        return {'status': 'NOT_ACQUIRED'}
    hashes['usb_stream.jsonl'] = _hash_file(source)
    pools = {}
    pool_lines = []
    for name in ('stdout.log', 'stderr.log'):
        logfile = _source_file(root, name, required=False)
        if logfile is None:
            continue
        hashes[name] = _hash_file(logfile)
        with logfile.open(encoding='utf-8', errors='replace') as handle:
            for lineno, line in enumerate(handle, 1):
                m = _POOL_RE.search(line)
                if m:
                    pair = {'0x83': int(m.group(1)), '0x84': int(m.group(2))}
                    pools[name + ':' + str(lineno)] = pair
                    pool_lines.append({'source': f'{name}:{lineno}', 'rgb_transfer_count': pair['0x83'],
                                       'ir_depth_transfer_count': pair['0x84'], 'original_line': line.rstrip('\n')})
    configured = pool_lines[-1] if pool_lines else None
    if pool_lines and any((p['rgb_transfer_count'], p['ir_depth_transfer_count']) !=
                          (configured['rgb_transfer_count'], configured['ir_depth_transfer_count'])
                          for p in pool_lines):
        issues.append('USB_STREAM: CONFLICTING_TRANSFER_POOL_CONFIGURATION')
        configured = None
    configured_pools = ({'0x83': configured['rgb_transfer_count'],
                         '0x84': configured['ir_depth_transfer_count']} if configured else {})
    marker = _source_file(root, 'recording/recording.complete', required=False)
    completed_recording = marker is not None
    if marker is not None:
        hashes['recording/recording.complete'] = _hash_file(marker)
    endpoint_records = defaultdict(list)
    failures = []
    status_counts = Counter()
    callback_count = 0
    iso_packet_statuses = Counter()
    iso_packet_total = 0
    iso_packet_failed = 0
    iso_packet_transfer_count = 0
    iso_packet_failure_records = []
    iso_coverage_missing = 0
    with source.open(encoding='utf-8') as f:
        for lineno, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except (ValueError, UnicodeDecodeError) as exc:
                issues.append(f'USB_STREAM:{lineno}: INVALID_JSON')
                continue
            if not isinstance(row, dict) or row.get('event') != 'usb_stream_transfer':
                issues.append(f'USB_STREAM:{lineno}: UNKNOWN_EVENT')
                continue
            endpoint = row.get('endpoint')
            timestamp = row.get('host_monotonic_us')
            if not (_integer(endpoint) and 0 <= endpoint <= 255 and
                    _integer(timestamp) and timestamp >= 0):
                issues.append(f'USB_STREAM:{lineno}: INVALID_ENDPOINT_OR_TIME')
                continue
            ep = f'0x{endpoint:02x}'
            action = row.get('action')
            if action == 'completion':
                status = row.get('transfer_status')
                requested = row.get('requested_bytes')
                actual = row.get('actual_bytes')
                if not (_integer(status) and status in _LIBUSB_TRANSFER_STATUS and
                        _integer(requested) and _integer(actual) and
                        0 <= actual <= requested):
                    issues.append(f'USB_STREAM:{lineno}: INVALID_COMPLETION')
                    continue
                callback_count += 1
                status_name = _LIBUSB_TRANSFER_STATUS[status]
                status_counts[status_name] += 1
                # libusb transfer COMPLETED does not imply its isochronous
                # packets completed. Inspect each descriptor independently.
                # The native trace serializes iso_packets for completed ISO
                # transfers, including zero-byte packets, without payloads.
                is_iso = row.get('transfer_type') == 1
                if is_iso and status == 0:
                    packets = row.get('iso_packets')
                    if not isinstance(packets, list) or not packets:
                        iso_coverage_missing += 1
                        issues.append(f'USB_STREAM:{lineno}: MISSING_ISO_PACKET_DESCRIPTORS')
                    else:
                        iso_packet_transfer_count += 1
                        packet_bytes = 0
                        for idx, packet in enumerate(packets):
                            if not isinstance(packet, dict):
                                issues.append(f'USB_STREAM:{lineno}: INVALID_ISO_PACKET_{idx}')
                                continue
                            ps = packet.get('status')
                            pr = packet.get('requested_bytes')
                            pa = packet.get('actual_bytes')
                            if (packet.get('index') != idx or not _integer(ps) or
                                    ps not in _LIBUSB_TRANSFER_STATUS or
                                    not _integer(pr) or not _integer(pa) or
                                    pr < 0 or not 0 <= pa <= pr):
                                issues.append(f'USB_STREAM:{lineno}: INVALID_ISO_PACKET_{idx}')
                                continue
                            iso_packet_total += 1
                            packet_bytes += pa
                            label = _LIBUSB_TRANSFER_STATUS[ps]
                            iso_packet_statuses[label] += 1
                            if ps != 0:
                                iso_packet_failed += 1
                                iso_packet_failure_records.append({
                                    'source': f'usb_stream.jsonl:{lineno}',
                                    'host_monotonic_us': timestamp,
                                    'endpoint': ep, 'packet_index': idx,
                                    'status': label, 'status_code': ps,
                                    'requested_bytes': pr, 'actual_bytes': pa,
                                })
                        # Some packet descriptors may be malformed; do not
                        # equate per-packet length with whole-transfer length.
                endpoint_records[ep].append({
                    'source': f'usb_stream.jsonl:{lineno}', 'host_monotonic_us': timestamp,
                    'status': status_name, 'requested_bytes': requested,
                    'actual_bytes': actual,
                })
            elif action in ('initial_submit_failed', 'resubmit_failed'):
                code = row.get('submit_result')
                failures.append({'source': f'usb_stream.jsonl:{lineno}', 'endpoint': ep,
                                 'host_monotonic_us': timestamp, 'action': action,
                                 'libusb_error_code': code,
                                 'libusb_error_name': _LIBUSB_ERRORS.get(code, f'UNKNOWN_LIBUSB_ERROR_{code}')})
            else:
                issues.append(f'USB_STREAM:{lineno}: UNKNOWN_ACTION')

    endpoints = {}
    total_cancellations = 0
    for ep, records in sorted(endpoint_records.items()):
        successful = [r for r in records if r['status'] == 'LIBUSB_TRANSFER_COMPLETED']
        cancelled = [r for r in records if r['status'] == 'LIBUSB_TRANSFER_CANCELLED']
        last_success = max((r['host_monotonic_us'] for r in successful), default=None)
        before = [r for r in cancelled if last_success is not None and r['host_monotonic_us'] < last_success]
        total_cancellations += len(cancelled)
        pool_size = configured_pools.get(ep)
        if before or (pool_size is not None and len(cancelled) > pool_size):
            classification = 'UNEXPECTED'
        elif cancelled and pool_size is not None and last_success is not None and completed_recording and not failures:
            classification = 'SHUTDOWN'
        else:
            classification = 'UNATTRIBUTED'
        endpoints[ep] = {
            'classification': classification,
            'attribution': ('SHUTDOWN_PATTERN_SUPPORTED_CANCEL_CALLS_NOT_TRACED' if classification == 'SHUTDOWN'
                            else 'CAUSE_NOT_ESTABLISHED'),
            'configured_pool_size': pool_size,
            'callback_count': len(records),
            'last_success_monotonic_us': last_success,
            'cancelled_count': len(cancelled),
            'cancelled_before_endpoint_last_success': len(before),
            'cancelled_after_or_at_endpoint_last_success': len(cancelled) - len(before) if last_success is not None else None,
            'cancellation_records': cancelled,
        }
    if not endpoint_records:
        issues.append('USB_STREAM: NO_VALID_COMPLETION_CALLBACKS')
    return {
        'status': 'EVIDENCE_VALIDATED' if not any(x.startswith('USB_STREAM:') for x in issues) else 'EVIDENCE_INCONSISTENT',
        'configured_transfer_pool_source': configured['source'] if configured else None,
        'configured_transfer_pool_log': configured['original_line'] if configured else None,
        'recording_complete': completed_recording,
        'completion_callback_count': callback_count,
        'completion_statuses_full_names': dict(sorted(status_counts.items())),
        'submission_failures': failures,
        'cancellation_count': total_cancellations,
        'isochronous_packets': {
            'status': ('NOT_ACQUIRED' if iso_packet_transfer_count == 0 and iso_coverage_missing == 0
                       else 'INCOMPLETE' if iso_coverage_missing or any(
                           x.startswith('USB_STREAM:') and 'ISO_PACKET' in x for x in issues)
                       else 'OBSERVED'),
            'completed_iso_transfers_with_descriptors': iso_packet_transfer_count,
            'missing_descriptor_transfers': iso_coverage_missing,
            'packet_count': iso_packet_total,
            'packet_statuses_full_names': dict(sorted(iso_packet_statuses.items())),
            'non_completed_packet_count': iso_packet_failed,
            'non_completed_packet_records': iso_packet_failure_records,
            'frame_loss_attribution': 'NOT_ESTABLISHED_NO_PACKET_TO_FRAME_JOIN',
        },
        'endpoints': endpoints,
        'limitations': [
            'SHUTDOWN means pool-size and endpoint timing pattern with finalized recording; individual libusb_cancel_transfer calls were not traced.',
            'USB transfer callbacks and ISO descriptors are host-side observations, not independent usbmon or physical bus evidence.',
            'Failed ISO packets are not automatically equivalent to incomplete depth frames; frame assembly must be reconciled separately.',
            'Session hashes are current-byte snapshots, not historical sealing evidence.',
        ],
    }


def examine_usb_session(session):
    """Return an independently usable USBTrace report, without writing files."""
    root = Path(session).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise USBTraceError('SESSION_NOT_DIRECTORY')
    commands_path = _source_file(root, 'usb_commands.jsonl')
    commands = _read_jsonl(commands_path)
    if not commands:
        raise USBTraceError('EMPTY_USB_COMMAND_TRACE')
    issues = []
    # Command sequence numbers can be reused by independent driver call paths.
    # A completed result closes a transaction; sequence alone is not an ID.
    transactions = []
    transfers = []
    results = []
    current = []
    for index, event in enumerate(commands):
        kind = event.get('event')
        if kind not in ('usb_command_transfer', 'usb_command_result'):
            issues.append(f'USB_EVENT_{index}: UNKNOWN_EVENT')
            continue
        if not _integer(event.get('sequence')) or not _integer(event.get('command_id')):
            issues.append(f'USB_EVENT_{index}: INVALID_COMMAND_ID_OR_SEQUENCE')
            continue
        if kind == 'usb_command_transfer':
            _verify_transfer(event, index, issues)
            transfers.append(event)
            if event.get('stage') == 'send' and current:
                issues.append(f'TRANSACTION_{len(transactions)}: PREVIOUS_TRANSACTION_UNCLOSED')
                transactions.append(current)
                current = []
            elif not current and event.get('stage') != 'send':
                issues.append(f'USB_EVENT_{index}: TRANSFER_BEFORE_SEND')
            current.append(event)
        else:
            results.append(event)
            if not current:
                issues.append(f'USB_EVENT_{index}: RESULT_WITHOUT_SEND')
            current.append(event)
            transactions.append(current)
            current = []
    if current:
        issues.append(f'TRANSACTION_{len(transactions)}: MISSING_FINAL_RESULT')
        transactions.append(current)

    for number, events in enumerate(transactions):
        prefix = f'TRANSACTION_{number}'
        sends = [e for e in events if e.get('stage') == 'send']
        final = [e for e in events if e.get('event') == 'usb_command_result']
        if len(sends) != 1 or len(final) != 1:
            issues.append(f'{prefix}: INCOMPLETE_OR_DUPLICATE_EVENTS')
            continue
        if events[0] is not sends[0] or events[-1] is not final[0]:
            issues.append(f'{prefix}: INVALID_EVENT_ORDER')
        if len({(e['sequence'], e['command_id']) for e in events}) != 1:
            issues.append(f'{prefix}: CONFLICTING_COMMAND_ID_OR_SEQUENCE')
        completion = [e for e in events if e.get('stage') == 'response_complete']
        result = final[0].get('result')
        if result == 'COMPLETE':
            if len(completion) != 1 or any(
                e.get('libusb_status') != 0
                for e in events if e.get('event') == 'usb_command_transfer'
            ):
                issues.append(f'{prefix}: INVALID_COMPLETE_CLAIM')
            if completion and events.index(completion[0]) != len(events) - 2:
                issues.append(f'{prefix}: COMPLETION_NOT_BEFORE_RESULT')
        elif result == 'RESPONSE_DATA_FAILED':
            # Preserve genuine response-stage failures.
            if not any(
                e.get('event') == 'usb_command_transfer'
                and e.get('stage') == 'response_data'
                and type(e.get('libusb_status')) is int
                and e['libusb_status'] != 0
                for e in events
            ):
                issues.append(
                    f'{prefix}: INVALID_RESPONSE_DATA_FAILED_CLAIM'
                )
        elif result not in ('FAILED', 'SEND_FAILED', 'RECEIVE_FAILED',
                            'RESPONSE_COMPLETE_FAILED', 'INVALID_RESPONSE'):
            # Unrecognized failure labels are retained in the report, not
            # silently treated as a successful or established failure class.
            issues.append(f'{prefix}: UNKNOWN_TRANSACTION_RESULT')
        transfer_events = [e for e in events if e['event'] == 'usb_command_transfer']
        previous_end = None
        for e in transfer_events:
            if previous_end is not None and e['start_monotonic_ns'] < previous_end:
                issues.append(f'{prefix}: OVERLAPPING_TRANSFER_TIMESTAMPS')
            previous_end = e['end_monotonic_ns']
        if _integer(final[0].get('monotonic_ns')) and previous_end is not None:
            if final[0]['monotonic_ns'] < previous_end:
                issues.append(f'{prefix}: RESULT_BEFORE_LAST_TRANSFER')
        else:
            issues.append(f'{prefix}: INVALID_RESULT_TIME')
    hashes = {'usb_commands.jsonl': _hash_file(commands_path)}
    readbacks_path = _source_file(root, 'hardware_readbacks.jsonl', required=False)
    readback_summary = {'status': 'NOT_ACQUIRED', 'count': 0}
    stats_summary = {'status': 'NOT_ACQUIRED'}
    if readbacks_path is not None:
        hashes['hardware_readbacks.jsonl'] = _hash_file(readbacks_path)
        rb = _read_jsonl(readbacks_path)
        readbacks = [e for e in rb if e.get('event') == 'camera_readback']
        stream_stats = [e for e in rb if e.get('event') == 'runtime_stream_statistics']
        device_stats = [e for e in rb if e.get('event') == 'runtime_device_statistics']
        for i, e in enumerate(readbacks):
            if e.get('status') == 'VALID_RESPONSE':
                if not _integer(e.get('value_bits')):
                    issues.append(f'READBACK_{i}: SUCCESS_MISSING_VALUE_BITS')
            elif e.get('status') == 'FAILED_OR_INVALID':
                if 'value_bits' in e:
                    issues.append(f'READBACK_{i}: FAILED_READ_HAS_VALUE')
            else:
                issues.append(f'READBACK_{i}: UNKNOWN_STATUS')
            if not (_integer(e.get('start_monotonic_ns')) and
                    _integer(e.get('end_monotonic_ns')) and
                    e['end_monotonic_ns'] >= e['start_monotonic_ns']):
                issues.append(f'READBACK_{i}: INVALID_TIME')
        readback_summary = {
            'status': 'OBSERVED', 'count': len(readbacks),
            'outcomes': dict(Counter(e.get('status', 'UNKNOWN') for e in readbacks)),
            'valid_zero_value_bits': sum(e.get('status') == 'VALID_RESPONSE' and
                                         e.get('value_bits') == 0 for e in readbacks),
            'settings': [dict(setting=e.get('setting'), command_id=e.get('command_id'),
                              status=e.get('status'), **({'value_bits': e['value_bits']}
                              if e.get('status') == 'VALID_RESPONSE' and 'value_bits' in e else {}))
                         for e in readbacks],
        }
        phases = defaultdict(dict)
        for e in stream_stats:
            phase, stream = e.get('phase'), e.get('stream')
            if stream not in ('color', 'ir', 'depth') or not isinstance(phase, str):
                issues.append('RUNTIME_STREAM_STATS: UNKNOWN_PHASE_OR_STREAM')
                continue
            if stream in phases[phase]:
                issues.append(f'RUNTIME_STREAM_STATS: DUPLICATE_{phase}_{stream}')
            phases[phase][stream] = e
        stats_summary = {
            'status': 'OBSERVED' if stream_stats or device_stats else 'NOT_ACQUIRED',
            'stream_snapshots': {phase: streams for phase, streams in phases.items()},
            'device_snapshots': device_stats,
        }
    stream_summary = _stream_forensics(root, issues, hashes)
    return {
        'schema': 'kinecttrace.usbtrace.hardware_session.v1',
        'instrument': 'USBTrace', 'source_policy': 'READ_ONLY',
        'session': root.name, 'source_directory': str(root),
        'status': 'EVIDENCE_VALIDATED' if not issues else 'EVIDENCE_INCONSISTENT',
        'usb_commands': {
            'event_count': len(commands), 'transfer_count': len(transfers),
            'transaction_count': len(results),
            'transaction_groups': len(transactions),
            'results': dict(Counter(e.get('result', 'UNKNOWN') for e in results)),
            'libusb_statuses': {str(k): n for k, n in Counter(
                e.get('libusb_status') for e in transfers).items()},
            'transfer_stages': dict(Counter(e.get('stage') for e in transfers)),
            'command_ids': {str(k): n for k, n in Counter(
                e.get('command_id') for e in results).items()},
        },
        'camera_readbacks': readback_summary,
        'usb_stream': stream_summary,
        'runtime_statistics': stats_summary,
        'source_files': hashes,
        'issues': issues,
        'limitations': [
            'Command/control transfers do not establish RGB/depth stream-transfer attribution.',
            'Successful transaction integrity is not independent verification of physical camera settings.',
            'Missing failed transactions cannot validate failure handling.',
            'No cross-session clock alignment or causality is inferred.',
        ],
    }
