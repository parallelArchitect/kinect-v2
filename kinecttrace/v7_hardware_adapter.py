"""Read-only V7 native recording compatibility for HardwareCore.

Does not transcode V7 evidence into legacy journals, rewrite sources, or bypass
USBTrace/NativeRecording validation. Reports only verifiable coverage.
"""
from __future__ import annotations
from pathlib import Path
import json
from .recording import NativeRecording
from .usbtrace import examine_usb_session

class V7HardwareAdapterError(RuntimeError):
    pass

def _case_root(path):
    p = Path(path).expanduser().resolve(strict=True)
    for ancestor in (p, *list(p.parents)[:3]):
        if (ancestor / 'kinecttrace_acceptance.json').is_file() and (ancestor / 'kinecttrace_full_capture_contract.json').is_file():
            return ancestor
    return None

def is_v7_recording(path):
    try:
        return _case_root(path) is not None
    except (OSError, ValueError):
        return False

def _json(path):
    with path.open('r', encoding='utf-8') as f:
        return json.load(f)

def examine_v7_hardware_session(session):
    case = _case_root(session)
    if case is None:
        raise V7HardwareAdapterError('NOT_V7_RECORDING')
    acceptance = _json(case / 'kinecttrace_acceptance.json')
    contract = _json(case / 'kinecttrace_full_capture_contract.json')
    if acceptance.get('status') != 'PASS' or contract.get('status') != 'PASS':
        raise V7HardwareAdapterError('V7_ACCEPTANCE_OR_FULL_CAMERA_CONTRACT_NOT_PASS')
    source = Path(acceptance['session']).expanduser().resolve(strict=True)
    if not source.is_dir() or not source.is_relative_to(case):
        raise V7HardwareAdapterError('V7_SESSION_OUTSIDE_CASE')
    # Prevent a different selected session from silently being associated with this case.
    selected = Path(session).expanduser().resolve(strict=True)
    if selected != case and selected != source and not selected.is_relative_to(source):
        raise V7HardwareAdapterError('V7_SESSION_IDENTITY_MISMATCH')
    with NativeRecording(source) as rec:
        count = rec.frame_count
        if not count or not all(x in rec.streams for x in ('color_bgra','depth_native','ir_native')):
            raise V7HardwareAdapterError('V7_REQUIRED_MODALITY_NOT_AVAILABLE')
        indices = tuple(sorted(set((0, count // 2, count - 1))))
        verification = rec.verify(indices)
        if 'PUBLIC_SDK_ACCEPTANCE=PASS' not in verification:
            raise V7HardwareAdapterError('V7_NATIVE_FRAME_VERIFICATION_FAILED')
        prev = None
        for index in range(count):
            m = rec.frame_metadata(index)
            vals = tuple(m.get(k) for k in ('color_seq','depth_seq','ir_seq','color_timestamp','depth_timestamp','ir_timestamp'))
            if any(type(x) is not int or x < 0 for x in vals):
                raise V7HardwareAdapterError(f'V7_INVALID_FRAME_METADATA_{index}')
            if prev is not None:
                if any(vals[j] - prev[j] != 1 for j in range(3)):
                    raise V7HardwareAdapterError(f'V7_SEQUENCE_GAP_{index}')
                if any(vals[j] <= prev[j] for j in range(3,6)):
                    raise V7HardwareAdapterError(f'V7_TIMESTAMP_REGRESSION_{index}')
            prev = vals
        calibration = rec.calibration
        calibration_level = ('INTRINSICS_ONLY' if isinstance(calibration,dict) and
                             isinstance(calibration.get('color'),dict) and
                             isinstance(calibration.get('ir'),dict) and
                             not calibration.get('extrinsics') else
                             'EXTRINSICS_PRESENT_NOT_INDEPENDENTLY_VERIFIED' if isinstance(calibration,dict) and calibration.get('extrinsics') else
                             'INCOMPLETE')
        if calibration_level == 'INCOMPLETE':
            raise V7HardwareAdapterError('V7_MISSING_CAMERA_INTRINSICS')
    usb = examine_usb_session(source)
    if usb.get('status') != 'EVIDENCE_VALIDATED' or usb.get('issues'):
        raise V7HardwareAdapterError('V7_USBTRACE_NOT_VALIDATED')
    return {'schema':'kinecttrace.hardware_core.v7_compatibility.v1',
            'instrument':'HardwareCore', 'status':'EVIDENCE_VALIDATED',
            'source_policy':'READ_ONLY', 'source_directory':str(source),
            'recording_case':case.name, 'native_frame_count':count,
            'sequence_gaps':0, 'timestamp_regressions':0,
            'verified_sample_indices':indices, 'usbtrace_status':usb['status'],
            'usb_command_events':(usb.get('usb_commands') or {}).get('event_count'),
            'calibration_coverage':calibration_level, 'issues':[],
            'limitations':['Per-frame native pixels independently verified only at sampled indices; full archive integrity relies on preexisting PASS acceptance.',
                           'Vibeat-to-Kinect clock drift not independently analyzed in this adapter.',
                           'No callback/replacement/writer handoff trace available.',
                           'No extrinsic calibration correctness claim.']}
