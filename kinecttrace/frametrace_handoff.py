"""KinectTrace FrameTrace optional handoff instrument, evidence-first and read-only.

Uses the *installed* FrameTrace DepthAssembly instrument for parser evidence.
When a new sequence-linked callback trace is absent, explicitly returns
NOT_ACQUIRED and does not attribute historical listener replacements.

This research candidate is NOT automatically registered as a public SDK API:
production publication must go through the installed Governor's contract gate.
"""
from __future__ import annotations
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

SCHEMA = "kinecttrace.frametrace.handoff_reconciliation.v1"
TRACE_SCHEMA = "kinecttrace.handoff.v1"
STAGES = (
    "callback_accepted", "callback_rejected", "pending_replaced",
    "wait_delivered", "frame_released", "writer_submit", "writer_submit_rejected"
)


class HandoffEvidenceError(ValueError):
    pass


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise HandoffEvidenceError(message)


def _load_trace(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    _require(path.is_file() and not path.is_symlink(), "HANDOFF_TRACE_NOT_REGULAR_FILE")
    with path.open(encoding='utf-8') as f:
        rows = [json.loads(line) for line in f if line.strip()]
    _require(bool(rows) and isinstance(rows[0], dict), "INVALID_HANDOFF_TRACE")
    h = rows[0]
    _require(h.get('schema') == TRACE_SCHEMA, "HANDOFF_SCHEMA_MISMATCH")
    _require(h.get('trace_complete') is True and h.get('overflow_events') == 0,
             "HANDOFF_EVIDENCE_OVERFLOW_OR_INCOMPLETE")
    _require(type(h.get('recorded_events')) is int and h['recorded_events'] == len(rows)-1,
             "HANDOFF_EVENT_COUNT_MISMATCH")
    for i, e in enumerate(rows[1:], 2):
        _require(isinstance(e, dict) and e.get('record_type') == 'event', f'INVALID_EVENT_{i}')
        _require(e.get('kind') in STAGES or e.get('kind') in ('wait_enter', 'wait_timeout'),
                 f'UNKNOWN_EVENT_KIND_{i}')
        for field in ('frame_type', 'sequence', 'host_steady_ns'):
            _require(type(e.get(field)) is int and e[field] >= 0,
                     f'INVALID_{field}_{i}')
    return h, rows[1:]


def reconcile(case: Path, *, trace: Path | None = None, assembly: dict | None = None,
              require_writer_coverage: bool = False) -> dict[str, Any]:
    """Pure read-only per-sequence reconciliation: no inference for unrecorded boundaries.

    Caller must publish through KinectTrace Governor after checking probe provenance
    and ABI; this function does not generate or publish reports.
    """
    case = Path(case).expanduser().resolve(strict=True)
    _require(case.is_dir(), 'CASE_NOT_DIRECTORY')
    indexes = list(case.glob('joint_*/kinect/rgb_evidence/frames.ndjson'))
    _require(len(indexes) == 1, f'FRAME_INDEX_COUNT_{len(indexes)}')
    index = indexes[0]
    _require(index.is_file() and not index.is_symlink(), 'UNSAFE_FRAME_INDEX')
    archive = []
    with index.open(encoding='utf8') as f:
        for lineno, line in enumerate(f, 1):
            _require(bool(line.strip()), f'BLANK_FRAME_INDEX_LINE_{lineno}')
            e = json.loads(line)
            _require(type(e.get('depth_seq')) is int, f'INVALID_DEPTH_SEQUENCE_{lineno}')
            archive.append(e['depth_seq'])
    _require(len(archive) > 1 and len(set(archive)) == len(archive), 'DUPLICATE_OR_EMPTY_INDEX')
    _require(all(a < b for a,b in zip(archive,archive[1:])), 'NONMONOTONIC_FRAME_INDEX')
    archive_set = set(archive)
    if assembly is None:
        from .depth_assembly import examine_depth_assembly  # installed validated instrument
        assembly = examine_depth_assembly(case/'journals')
    _require(assembly.get('status') == 'EVIDENCE_VALIDATED', 'FRAMETRACE_ASSEMBLY_NOT_VALIDATED')
    events = assembly.get('events') or []
    _require(bool(events), 'EMPTY_PARSER_EVENT_LIST')
    seqs = [e['depth_sequence'] for e in events]
    _require(len(set(seqs)) == len(seqs), 'DUPLICATE_PARSER_SEQUENCES')
    missing = [s for s in range(archive[0], archive[-1] + 1) if s not in archive_set]
    per_id = {e['depth_sequence']: e for e in events}
    _require(all(s in per_id for s in missing), 'MISSING_PARSER_EVIDENCE_FOR_ARCHIVE_GAP')
    report = {
        'schema': SCHEMA, 'case': case.name, 'source_policy': 'READ_ONLY',
        'publication': 'NOT_PUBLISHED_PENDING_GOVERNOR',
        'archive_sha256': sha256(index),
        'depth_assembly_sha256': (assembly.get('source_integrity') or {}).get('sha256'),
        'archive_frames': len(archive), 'missing_ids': missing,
        'parser_incomplete_missing_ids': [s for s in missing if per_id[s]['forwarded'] is False],
        'parser_forwarded_missing_ids': [s for s in missing if per_id[s]['forwarded'] is True],
        'handoff': 'NOT_ACQUIRED', 'handoff_sha256': None,
        'per_missing_sequence': [], 'limitations': []
    }
    if trace is None:
        report['limitations'].append('No callback/replacement/consumer/writer handoff trace recorded; cannot reconstruct the missing events.')
        return report
    trace = Path(trace).expanduser().resolve(strict=True)
    _require(trace != index and not trace.is_relative_to(case), 'HANDOFF_TRACE_MUST_BE_INDEPENDENT_OF_PRESERVED_RECORDING')
    _hdr, entries = _load_trace(trace)
    # Known Kinect v2 depth enum value = 4; confirm with installed libfreenect2 headers before promotion.
    by_stage = defaultdict(set)
    replacements = {}
    for e in entries:
        if e['frame_type'] != 4:
            continue
        kind = e['kind']; seq = e['sequence']
        by_stage[kind].add(seq)
        if kind == 'pending_replaced':
            _require(seq not in replacements, f'DUPLICATE_REPLACEMENT_FOR_{seq}')
            _require(type(e.get('replaced_by')) is int, f'BAD_REPLACEMENT_FOR_{seq}')
            replacements[seq] = e['replaced_by']
    _require(not (by_stage['pending_replaced'] & by_stage['wait_delivered']), 'REPLACED_SEQUENCE_ALSO_DELIVERED')
    _require(not (by_stage['writer_submit'] & by_stage['writer_submit_rejected']), 'CONFLICTING_WRITER_ADMISSION')
    writer_hook = bool(by_stage['writer_submit'] or by_stage['writer_submit_rejected'])
    if require_writer_coverage:
        _require(writer_hook, 'WRITER_ADMISSION_INSTRUMENTATION_MISSING')
        _require(by_stage['wait_delivered'] <= (by_stage['writer_submit'] | by_stage['writer_submit_rejected']),
                 'WRITER_ADMISSION_HOOK_NOT_COMPLETE_FOR_DELIVERED_DEPTH')
    for s in report['parser_forwarded_missing_ids']:
        if s in by_stage['pending_replaced']:
            classification = 'LISTENER_REPLACEMENT_PROVEN'
        elif s in by_stage['callback_rejected']:
            classification = 'LISTENER_REJECTION_PROVEN'
        elif s not in by_stage['callback_accepted']:
            classification = 'NO_RECORDED_LISTENER_CALLBACK_FOR_SEQUENCE'
        elif s in by_stage['writer_submit_rejected']:
            classification = 'WRITER_ADMISSION_REJECTION_PROVEN'
        elif s in by_stage['writer_submit']:
            classification = 'WRITER_ACCEPTED_BUT_NOT_ARCHIVED'
        elif s in by_stage['wait_delivered']:
            classification = ('DELIVERED_NOT_WRITER_SUBMITTED' if writer_hook and require_writer_coverage
                              else 'DELIVERED_WRITER_BOUNDARY_UNVERIFIED')
        else:
            classification = 'LISTENER_ACCEPTED_NOT_DELIVERED_OR_FINAL_PENDING'
        report['per_missing_sequence'].append({
            'depth_sequence':s, 'classification':classification,
            'callback_accepted':s in by_stage['callback_accepted'],
            'listener_replaced':s in by_stage['pending_replaced'],
            'replacement_new_sequence':replacements.get(s),
            'wait_delivered':s in by_stage['wait_delivered'],
            'released':s in by_stage['frame_released'],
            'writer_accepted':s in by_stage['writer_submit'],
        })
    report['handoff']='OBSERVED_SEQUENCE_LINKED'
    report['handoff_sha256']=sha256(trace)
    report['writer_hook_observed']=writer_hook
    report['writer_hook_coverage_checked']=require_writer_coverage
    report['class_counts']=dict(Counter(x['classification'] for x in report['per_missing_sequence']))
    report['limitations'].extend([
        'Trace proves behavior of the instrumented listener, not a historical listener that was not instrumented.',
        'Parser forwarding logs a submission decision, not a per-packet GPU-processing success result.',
        'FrameTrace does not publish without the production Governor and probe-source hash validation.',
    ])
    return report


if __name__ == '__main__':
    import argparse
    p=argparse.ArgumentParser(description='KinectTrace internal FrameTrace handoff reconciliation research candidate')
    p.add_argument('--case', required=True, type=Path)
    p.add_argument('--trace', type=Path)
    p.add_argument('--require-writer-coverage', action='store_true')
    a=p.parse_args()
    try:
        print(json.dumps(reconcile(a.case, trace=a.trace, require_writer_coverage=a.require_writer_coverage),indent=2))
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        p.exit(2, 'FRAMETRACE_FAIL_CLOSED: '+str(exc)+'\n')
