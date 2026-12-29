#!/usr/bin/env python3
"""Read-only KinectTrace archive/FrameTrace/USBTrace reconciliation.

Uses the installed KinectTrace forensic instruments and existing frame evidence.
Does not decode RGB/depth/IR, modify acquisition, or overwrite source evidence.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path


def intervals(rows, field):
    found = []
    for before, after in zip(rows, rows[1:]):
        a, b = before.get(field), after.get(field)
        if type(a) is not int or type(b) is not int:
            raise ValueError(f"Missing integer {field} in archive index")
        if b <= a:
            raise ValueError(f"Non-increasing {field}: {a} -> {b}")
        if b > a + 1:
            found.append({
                "stream": field, "first": a + 1, "last": b - 1, "count": b - a - 1,
                "index_before": before['index'], "index_after": after['index'],
                "device_timestamp_before": before.get(field.replace('_seq', '_timestamp')),
                "device_timestamp_after": after.get(field.replace('_seq', '_timestamp')),
            })
    return found


def reconcile(case: Path) -> dict:
    from .depth_assembly import examine_depth_assembly
    from .usbtrace import examine_usb_session

    case = case.expanduser().resolve(strict=True)
    sources = list(case.glob('joint_*/kinect/rgb_evidence/frames.ndjson'))
    if len(sources) != 1:
        raise ValueError(f"Expected exactly one frame index, found {len(sources)}")
    journal = case / 'journals'
    if not journal.is_dir():
        raise ValueError('Missing forensic journals')
    rows = [json.loads(s) for s in sources[0].read_text().splitlines() if s.strip()]
    if not rows:
        raise ValueError('Empty frame index')
    for i, row in enumerate(rows):
        if row.get('index') != i:
            raise ValueError(f'Archive index discontinuity at row {i}')

    frame = examine_depth_assembly(journal)
    usb = examine_usb_session(journal)
    iso = (usb.get('usb_stream') or {}).get('isochronous_packets') or {}
    if frame.get('status') != 'EVIDENCE_VALIDATED':
        raise ValueError(f"FrameTrace status: {frame.get('status')}, expected EVIDENCE_VALIDATED")
    if iso.get('status') != 'OBSERVED':
        raise ValueError(f"USB packet evidence unavailable: {iso.get('status')}")
    events = {}
    for e in frame.get('events') or []:
        seq = e.get('depth_sequence')
        if type(seq) is int:
            if seq in events:
                raise ValueError(f'Duplicate FrameTrace sequence {seq}')
            events[seq] = e
    gaps = [g for key in ('color_seq', 'depth_seq', 'ir_seq') for g in intervals(rows, key)]
    gaps.sort(key=lambda x: (x['index_before'], x['stream']))
    status_counts = Counter()
    for g in gaps:
        if g['stream'] != 'depth_seq':
            continue
        present = [s for s in range(g['first'], g['last'] + 1) if s in events]
        unknown = g['count'] - len(present)
        forward = sum(events[s].get('forwarded') is True for s in present)
        not_forward = sum(events[s].get('forwarded') is False for s in present)
        unreported = len(present) - forward - not_forward
        g['parser_observed'] = len(present)
        g['parser_not_observed'] = unknown
        g['parser_observed_sequences'] = present
        # KT_DEPTH_EVENT_DETAILS_V1: use already indexed FrameTrace evidence.
        g['parser_event_details'] = [
            {'sequence': seq,
             'processor_ready': events[seq].get('processor_ready'),
             'forwarded': events[seq].get('forwarded'),
             'complete': events[seq].get('complete'),
             'arrival_monotonic_us': events[seq].get('first_arrival_monotonic_us'),
             'detection_monotonic_us': events[seq].get('detection_monotonic_us'),
             'source': events[seq].get('source')}
            for seq in present]
        g['parser_forwarded'] = forward
        g['parser_not_forwarded'] = not_forward
        g['parser_forward_status_unavailable'] = unreported
        status_counts.update(parser_observed=len(present), parser_not_observed=unknown,
                             parser_forwarded=forward, parser_not_forwarded=not_forward,
                             parser_forward_status_unavailable=unreported)
    noncompleted = iso.get('non_completed_packet_records') or []
    report = {
        'schema': 'kinecttrace.forensic_reconciliation.v1',
        'source_case': str(case),
        'source_archive_index': str(sources[0]),
        'source_journals': str(journal),
        'original_evidence': 'READ_ONLY',
        'archive_frames': len(rows),
        'instrument_status': {
            'FrameTrace': frame.get('status'),
            'USBTrace': usb.get('status'),
            'USBTrace_packet_evidence': iso.get('status')},
        'missing_sequences': {k: sum(g['count'] for g in gaps if g['stream'] == k)
                              for k in ('color_seq', 'depth_seq', 'ir_seq')},
        'depth_parser_reconciliation': dict(status_counts),
        'non_completed_iso_packet_records': len(noncompleted),
        'non_completed_endpoint_0x84': sum(p.get('endpoint') == '0x84' for p in noncompleted),
        'gaps': gaps,
        'attribution': 'UNDETERMINED_NO_PROVEN_PACKET_TO_FRAME_CAUSAL_JOIN',
        'limitations': [
            'Parser-not-observed means absent from preserved FrameTrace events, not proof the sensor did not emit a frame.',
            'USB zero non-completed records does not prove loss-free USB delivery.',
            'Counts across RGB/depth/IR are correlated and must not be added as independent losses.',
            'The report does not change full-capture acceptance or certify missing samples.',
        ]
    }
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('case', type=Path, help='Preserved case_... directory')
    ap.add_argument('--output', type=Path, help='Separate derived JSON report (must not exist)')
    ap.add_argument('--details', action='store_true', help='Show per-event native timing and forwarding evidence')
    args = ap.parse_args(argv)
    report = reconcile(args.case)
    # KINECTTRACE_EXAMINER_TABLE_V1: presentation only; forensic data unchanged.
    missing = report['missing_sequences']
    gaps = report['gaps']
    stats = report['depth_parser_reconciliation']
    width = 75
    print('KINECTTRACE  /  FORENSIC RECONCILIATION')
    print('─' * width)
    bad = sum(missing.values())
    print(f"CASE      {Path(report.get('source_case', args.case)).name}")
    print(f"RESULT    {'FAIL · SEQUENCE GAPS' if bad else 'PASS · NO INTERNAL SEQUENCE GAPS'}")
    print(f"ARCHIVED  {report['archive_frames']:,} synchronized frame bundles")
    print(f"MISSING   RGB {missing['color_seq']}  ·  Depth {missing['depth_seq']}  ·  IR {missing['ir_seq']}")
    print()
    print('MISSING FRAME DETAILS')
    if not gaps:
        print('  No internal sequence gaps detected.')
    else:
        print(f"{'STREAM':<12} {'SEQUENCE':<15} {'ARCHIVE INDEX':<17} {'PARSER EVIDENCE'}")
        print('─' * width)
        indexed = {}
        for gap in gaps:
            key = (gap['first'], gap['last'], gap['index_before'], gap['index_after'])
            indexed.setdefault(key, []).append(gap)
        names = {'color_seq': 'RGB', 'depth_seq': 'Depth', 'ir_seq': 'IR'}
        for key, group in indexed.items():
            first, last, before, after = key
            stream = '+'.join(names.get(g['stream'], g['stream']) for g in group)
            seq = str(first) if first == last else f'{first}–{last}'
            archive = f'{before} → {after}'
            depth = next((g for g in group if g['stream'] == 'depth_seq'), None)
            if depth is None:
                evidence = 'NOT EVALUATED FOR THIS STREAM'
            elif depth.get('parser_forwarded', 0) == depth['count']:
                evidence = 'FORWARDED · NOT ARCHIVED'
            else:
                evidence = (f"forwarded {depth.get('parser_forwarded', 0)}/"
                            f"{depth['count']} · not forwarded "
                            f"{depth.get('parser_not_forwarded', 0)} · unseen "
                            f"{depth.get('parser_not_observed', 0)}")
            print(f'{stream:<12} {seq:<15} {archive:<17} {evidence}')
    print('─' * width)
    print('FRAMETRACE ', f"{stats.get('parser_forwarded', 0)} forwarded but missing from archive")
    print('           ', f"{stats.get('parser_not_forwarded', 0)} not forwarded · "
          f"{stats.get('parser_not_observed', 0)} absent from parser evidence")
    print('USBTRACE    ', f"{report['non_completed_iso_packet_records']} reported noncompleted packets")
    print('ATTRIBUTION ', 'UNDETERMINED · no packet-to-frame causal join')
    print('EVIDENCE    ', 'READ-ONLY · original recording preserved')
    # KT_EXAMINER_DETAILS_V1: render reconciled native event fields.
    if args.details:
        details = [e for gap in report['gaps'] if gap['stream'] == 'depth_seq'
                   for e in gap.get('parser_event_details', [])]
        print()
        print('FRAME TIMING / host monotonic µs')
        if not details:
            print('  No depth gap events with parser evidence.')
        else:
            print(f"{'SEQ':>7}  {'READY':<7} {'FWD':<7} {'ARRIVAL µs':>17} {'DETECTED µs':>17}")
            print('─' * 65)
            def state(value):
                return 'YES' if value is True else 'NO' if value is False else 'UNKNOWN'
            for event in details:
                a = event.get('arrival_monotonic_us')
                d = event.get('detection_monotonic_us')
                arrival = str(a) if type(a) is int else 'N/A'
                detected = str(d) if type(d) is int else 'N/A'
                print(f"{event['sequence']:>7}  {state(event['processor_ready']):<7} "
                      f"{state(event['forwarded']):<7} {arrival:>17} {detected:>17}")
    if args.output:
        target = args.output.expanduser().resolve()
        source = Path(report['source_case'])
        if target.is_relative_to(source):
            ap.error('Derived report must be outside the preserved case')
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('x', encoding='utf-8') as file:
            json.dump(report, file, indent=2)
            file.write('\n')
        print('DERIVED REPORT        :', target)
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
