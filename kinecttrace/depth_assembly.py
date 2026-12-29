"""Read-only FrameTrace depth assembly provenance for KinectTrace native sessions.

A parser sequence-transition journal describes parser observations. It does not
contain USB packet IDs and cannot independently prove packet-to-frame causation.
"""
from __future__ import annotations

from collections import Counter
from hashlib import sha256
from pathlib import Path
import json

SCHEMA = 'kinecttrace_depth_assembly_v1'
ALL_SUBFRAMES = (1 << 10) - 1


class DepthAssemblyError(ValueError):
    pass


def _checked_file(root: Path, relative: str):
    candidate = root / relative
    if candidate.is_symlink() or (candidate.exists() and not candidate.is_file()):
        raise DepthAssemblyError(f'UNSAFE_ASSEMBLY_SOURCE: {relative}')
    if not candidate.exists():
        return None
    if not candidate.resolve().is_relative_to(root):
        raise DepthAssemblyError(f'ESCAPING_ASSEMBLY_SOURCE: {relative}')
    return candidate


def _hash(path):
    h = sha256()
    with path.open('rb') as file:
        for buf in iter(lambda: file.read(1 << 20), b''):
            h.update(buf)
    return {'sha256': h.hexdigest(), 'bytes': path.stat().st_size}


def examine_depth_assembly(session):
    """Independent FrameTrace instrument: inspect existing optional assembly JSONL."""
    root = Path(session).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise DepthAssemblyError('SESSION_NOT_DIRECTORY')
    path = _checked_file(root, 'depth_assembly.jsonl')
    base = {'schema': 'kinecttrace.frametrace.depth_assembly.v1',
            'instrument': 'FrameTrace.DepthAssembly', 'source_policy': 'READ_ONLY',
            'source': 'depth_assembly.jsonl', 'source_integrity': None,
            'events': [], 'issues': [], 'limitations': [
                'Parser transition records are not USB packet-to-frame joins.',
                'The journal records finalized sequence transitions; the final open sequence may not appear.',
                'Host arrival timestamps are observed by the depth parser, not exposure timestamps.',
            ]}
    if path is None:
        return {**base, 'status': 'NOT_ACQUIRED', 'event_count': None,
                'summary': {'complete_forwarded': None, 'not_forwarded': None,
                            'incomplete_subframes': None}}
    events = []
    issues = []
    previous_next = None
    with path.open(encoding='utf-8') as handle:
        for lineno, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except (ValueError, UnicodeDecodeError) as err:
                issues.append(f'ASSEMBLY_LINE_{lineno}: INVALID_JSON: {err}')
                continue
            if not isinstance(item, dict) or item.get('schema') != SCHEMA or item.get('event') != 'sequence_transition':
                issues.append(f'ASSEMBLY_LINE_{lineno}: UNKNOWN_SCHEMA_OR_EVENT')
                continue
            uints = ('depth_sequence', 'next_depth_sequence', 'subsequence_mask',
                     'copied_subsequence_mask', 'device_timestamp')
            clocks = ('first_arrival_monotonic_us', 'last_arrival_monotonic_us',
                      'detection_monotonic_us')
            if any(type(item.get(k)) is not int or not 0 <= item[k] <= 0xffffffff for k in uints) or any(
                type(item.get(k)) is not int or item[k] < 0 for k in clocks
            ) or any(type(item.get(k)) is not bool for k in ('processor_ready','forwarded')):
                issues.append(f'ASSEMBLY_LINE_{lineno}: INVALID_FIELDS')
                continue
            if item['subsequence_mask'] & ~ALL_SUBFRAMES or item['copied_subsequence_mask'] & ~ALL_SUBFRAMES:
                issues.append(f'ASSEMBLY_LINE_{lineno}: INVALID_SUBFRAME_MASK')
            if item['copied_subsequence_mask'] & ~item['subsequence_mask']:
                issues.append(f'ASSEMBLY_LINE_{lineno}: COPIED_MASK_NOT_OBSERVED')
            if item['first_arrival_monotonic_us'] > item['detection_monotonic_us'] or (
                    item['last_arrival_monotonic_us'] > item['detection_monotonic_us']):
                issues.append(f'ASSEMBLY_LINE_{lineno}: ARRIVAL_AFTER_DETECTION')
            complete = (item['subsequence_mask'] == ALL_SUBFRAMES and
                        item['copied_subsequence_mask'] == ALL_SUBFRAMES)
            if item['forwarded'] and (not complete or not item['processor_ready']):
                issues.append(f'ASSEMBLY_LINE_{lineno}: INVALID_FORWARD_CLAIM')
            if previous_next is not None and item['depth_sequence'] != previous_next:
                issues.append(f'ASSEMBLY_LINE_{lineno}: NONCONTIGUOUS_TRANSITION')
            if item['depth_sequence'] == item['next_depth_sequence']:
                issues.append(f'ASSEMBLY_LINE_{lineno}: DUPLICATE_TRANSITION')
            previous_next = item['next_depth_sequence']
            events.append({'source': f'depth_assembly.jsonl:{lineno}',
                           'depth_sequence': item['depth_sequence'],
                           'next_depth_sequence': item['next_depth_sequence'],
                           'subsequence_mask': item['subsequence_mask'],
                           'copied_subsequence_mask': item['copied_subsequence_mask'],
                           'missing_subframes': [i for i in range(10) if not item['subsequence_mask'] & (1 << i)],
                           'not_copied_subframes': [i for i in range(10) if not item['copied_subsequence_mask'] & (1 << i)],
                           'device_timestamp': item['device_timestamp'],
                           'first_arrival_monotonic_us': item['first_arrival_monotonic_us'],
                           'last_arrival_monotonic_us': item['last_arrival_monotonic_us'],
                           'detection_monotonic_us': item['detection_monotonic_us'],
                           'complete': complete, 'processor_ready': item['processor_ready'],
                           'forwarded': item['forwarded']})
    counts = Counter()
    for event in events:
        counts['complete_forwarded' if event['forwarded'] else 'not_forwarded'] += 1
        if not event['complete']:
            counts['incomplete_subframes'] += 1
    return {**base, 'status': 'EVIDENCE_VALIDATED' if not issues and events else 'EVIDENCE_INCONSISTENT',
            'event_count': len(events), 'events': events,
            'source_integrity': _hash(path), 'issues': issues,
            'summary': {'complete_forwarded': counts['complete_forwarded'],
                        'not_forwarded': counts['not_forwarded'],
                        'incomplete_subframes': counts['incomplete_subframes']}}


def reconcile_depth_assembly(assembly_report, usb_report, journal_depth_rows):
    """Reconcile parser, writer journal and USB evidence without claiming causation."""
    previous = None
    gaps = []
    recorded = set()
    for row in journal_depth_rows:
        seq = row.get('sequence')
        if type(seq) is not int or not 0 <= seq <= 0xffffffff:
            continue
        recorded.add(seq)
        if previous is not None:
            diff = (seq - previous) & 0xffffffff
            if 1 < diff < 0x80000000:
                gaps.append({'previous_sequence': previous, 'next_sequence': seq,
                             'missing_count': diff - 1})
        previous = seq
    iso = ((usb_report.get('usb_stream') or {}).get('isochronous_packets') or {})
    failures = iso.get('non_completed_packet_records') or []
    packet_status = iso.get('status', 'NOT_ACQUIRED')
    result = {'schema': 'kinecttrace.core.depth_assembly_reconciliation.v1',
              'status': 'NOT_ESTABLISHED',
              'packet_to_frame_attribution': 'NOT_ESTABLISHED_NO_USB_PACKET_IDENTIFIER',
              'assembly_coverage': assembly_report['status'],
              'journal_sequence_gaps': gaps,
              'journal_missing_sequence_count': sum(g['missing_count'] for g in gaps),
              'parser_events': assembly_report['event_count'],
              'parser_not_forwarded': assembly_report['summary']['not_forwarded'],
              'usb_iso_status': packet_status,
              'usb_failed_iso_packets': len(failures) if packet_status == 'OBSERVED' else None,
              'parser_to_journal_observations': [], 'usb_temporal_observations': [],
              'limitations': ['No USB packet identifier reaches the current parser callback.',
                              'Temporal overlap or matching counts do not establish packet-to-frame causation.',
                              'A forwarded parser frame need not be present in the persisted journal.',
                              'A missing parser journal does not prove zero parser events.']}
    if assembly_report['status'] != 'EVIDENCE_VALIDATED':
        result['status'] = ('NOT_ACQUIRED_ASSEMBLY_JOURNAL' if assembly_report['status'] == 'NOT_ACQUIRED'
                            else 'INVALID_ASSEMBLY_EVIDENCE')
        return result
    # This comparison is independent of USB clock alignment. Both use the recorded depth sequence IDs.
    for event in assembly_report['events']:
        result['parser_to_journal_observations'].append({
            'source': event['source'], 'sequence': event['depth_sequence'],
            'parser_forwarded': event['forwarded'], 'journal_recorded': event['depth_sequence'] in recorded,
            'comparison': ('PARSER_FORWARDED_JOURNAL_PRESENT' if event['forwarded'] and event['depth_sequence'] in recorded
                           else 'PARSER_FORWARDED_JOURNAL_ABSENT' if event['forwarded']
                           else 'PARSER_NOT_FORWARDED_JOURNAL_PRESENT' if event['depth_sequence'] in recorded
                           else 'PARSER_NOT_FORWARDED_JOURNAL_ABSENT')})
    # Shared monotonic clock is a driver contract; these are interval associations ONLY.
    if packet_status == 'OBSERVED':
        for failure in failures:
            timestamp = failure.get('host_monotonic_us')
            if type(timestamp) is not int or failure.get('endpoint') != '0x84':
                continue
            overlaps = [e for e in assembly_report['events'] if
                        e['first_arrival_monotonic_us'] <= timestamp <= e['detection_monotonic_us']]
            result['usb_temporal_observations'].append({
                'source': failure.get('source'), 'packet_index': failure.get('packet_index'),
                'host_monotonic_us': timestamp,
                'parser_transition_sources': [e['source'] for e in overlaps],
                'association': ('HOST_TIME_INTERVAL_OVERLAP_ONLY_NO_PACKET_JOIN' if overlaps
                                else 'NO_PARSER_INTERVAL_OVERLAP')})
    result['status'] = 'PARSER_SEQUENCE_RECONCILED_NO_USB_PACKET_JOIN'
    return result
