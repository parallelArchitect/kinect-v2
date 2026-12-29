"""Read-only failed standalone capture evidence reconciliation (no acquisition)."""
from pathlib import Path
import json
from .usbtrace import examine_usb_session, _read_jsonl, _hash_file

class StandaloneEvidenceError(ValueError):
    pass

def _resolve_case(session):
    p = Path(session).expanduser().resolve(strict=True)
    candidates = (p,) + tuple(p.parents[:2])
    for root in candidates:
        if (root / 'journals').is_dir() and list(root.glob('joint_*/manifest.json')):
            return root
    return None

def is_standalone_case(session):
    try:
        return _resolve_case(session) is not None
    except (OSError, ValueError):
        return False

def examine_standalone_case(session):
    case = _resolve_case(session)
    if case is None:
        raise StandaloneEvidenceError('NOT_STANDALONE_CASE')
    joints = sorted(case.glob('joint_*/manifest.json'))
    if len(joints) != 1:
        raise StandaloneEvidenceError('AMBIGUOUS_JOINT_MANIFEST')
    manifest_path = joints[0]
    if manifest_path.is_symlink() or not manifest_path.resolve().is_relative_to(case):
        raise StandaloneEvidenceError('UNSAFE_JOINT_MANIFEST')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if not isinstance(manifest, dict):
        raise StandaloneEvidenceError('INVALID_JOINT_MANIFEST')
    usb = examine_usb_session(case / 'journals')
    rgb = manifest_path.parent / 'kinect' / 'rgb_evidence' / 'frames.ndjson'
    if rgb.is_symlink() or not rgb.is_file() or not rgb.resolve().is_relative_to(case):
        raise StandaloneEvidenceError('MISSING_OR_UNSAFE_FRAME_INDEX')
    frames = _read_jsonl(rgb)
    sequence_gaps = {}
    for field in ('color_seq', 'depth_seq', 'ir_seq'):
        values = [row.get(field) for row in frames]
        if any(type(v) is not int for v in values):
            sequence_gaps[field] = None
            continue
        advances = [((b-a)&0xffffffff) for a,b in zip(values, values[1:])]
        sequence_gaps[field] = sum(x-1 for x in advances if 1 < x < 0x80000000)
    exit_code = manifest.get('kinect_exit_code')
    state = manifest.get('status')
    packets = manifest.get('s5w_valid_packets_observed')
    errors = []
    if exit_code != 0:
        errors.append('KINECT_MONITOR_NONZERO_EXIT')
    if type(packets) is not int or packets < 1:
        errors.append('MISSING_VIBEAT_REFERENCE')
    if state not in (None, 'COMPLETE', 'PASS'):
        errors.append('JOINT_ACQUISITION_NOT_COMPLETE')
    if any(n is None or n > 0 for n in sequence_gaps.values()):
        errors.append('FRAME_SEQUENCE_GAPS_OR_UNAVAILABLE')
    if usb.get('issues') or usb.get('status') != 'EVIDENCE_VALIDATED':
        errors.append('USBTRACE_EVIDENCE_NOT_VALIDATED')
    # Explicit non-success for any standalone recording until full acceptance contract is independently verified.
    return {
        'schema': 'kinecttrace.hardware_core.standalone_incomplete.v1',
        'instrument': 'HardwareCore',
        'status': 'ACQUISITION_FAILED' if errors else 'ACQUISITION_UNVERIFIED',
        'source_policy': 'READ_ONLY',
        'recording_case': case.name,
        'monitor_exit_code': exit_code,
        'joint_manifest_status': state,
        'vibeat_valid_packets': packets,
        'native_frame_count': len(frames),
        'sequence_gaps': sequence_gaps,
        'usbtrace_status': usb.get('status'),
        'usb_command_events': (usb.get('usb_commands') or {}).get('event_count'),
        'instrument_reports': {'USBTrace': usb},
        'integrity': {'joint_manifest': _hash_file(manifest_path), 'frame_index': _hash_file(rgb)},
        'issues': errors,
        'limitations': [
            'USBTrace evidence validation does not establish continuous USB delivery.',
            'A frame index and journal snapshot are not a full camera acceptance contract.',
            'No definitive causal attribution for FPS watchdog stops.',
            'This examiner never promotes an unaccepted recording to EVIDENCE_VALIDATED.',
        ],
    }
