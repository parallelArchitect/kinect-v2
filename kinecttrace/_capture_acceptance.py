"""Native post-capture acceptance adapted from the validated research examiner."""
from pathlib import Path
import hashlib, json, os, time
from ._archive_acceptance import verify_archive
from ._full_capture_contract import audit

def sha256(path: Path, *, progress: bool = False) -> str:
    """Verify original bytes, with visible progress for large forensic archives."""
    h = hashlib.sha256()
    size = path.stat().st_size
    done = 0
    started = time.monotonic()
    next_report = 1 << 30
    if progress:
        print(f"  VERIFY SHA256 {path.name}: {size / (1 << 30):.2f} GiB", flush=True)
    with path.open('rb', buffering=8 * 1024 * 1024) as f:
        for part in iter(lambda: f.read(8 * 1024 * 1024), b''):
            h.update(part)
            done += len(part)
            if progress and done >= next_report:
                print(f"    {done / (1 << 30):.1f}/{size / (1 << 30):.1f} GiB verified", flush=True)
                next_report = done + (1 << 30)
    if progress:
        print(f"    SHA256 complete ({time.monotonic() - started:.1f}s)", flush=True)
    return h.hexdigest()


def jsonl_count(path: Path):
    if not path.is_file():
        return None, 'MISSING'
    count = 0
    try:
        with path.open(encoding='utf-8') as f:
            for count, line in enumerate(f, 1):
                obj = json.loads(line)
                if not isinstance(obj, dict):
                    raise ValueError(f'entry {count} is not a JSON object')
    except (OSError, ValueError) as exc:
        return count, f'INVALID: {exc}'
    return count, 'PASS' if count else 'EMPTY'


def validate(session: Path, journal: Path, *, archive_result=None) -> tuple[dict, bool]:
    """Read-only validation of produced artifacts. Never infers unrecorded events."""
    checks = {}
    manifest_path = session / 'kinect' / 'rgb_evidence' / 'manifest.json'
    manifest = None
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text())
        except (OSError, ValueError) as exc:
            checks['frame_manifest'] = f'INVALID: {exc}'
    else:
        checks['frame_manifest'] = 'MISSING'

    if manifest is not None:
        verified, valid = archive_result if archive_result is not None else verify_archive(manifest_path.parent)
        checks.update(verified)
        for key in ("frame_manifest", "color_bgra", "color_device", "depth_native", "ir_native", "frame_index", "calibration", "frame_metadata"):
            checks.setdefault(key, "NOT_AVAILABLE")
    else:
        for name in ('color_bgra','color_device','depth_native','ir_native',
                     'frame_index','calibration','frame_metadata'):
            checks[name] = 'NOT_AVAILABLE'

    p0 = journal / 'factory_p0.bin'
    checks['factory_p0'] = f'PASS ({p0.stat().st_size} bytes; SHA256={sha256(p0)})' if p0.is_file() and p0.stat().st_size > 1000000 else 'MISSING_OR_INVALID'

    for label, file in (
        ('depth_assembly', journal / 'depth_assembly.jsonl'),
        ('usb_stream', journal / 'usb_stream.jsonl'),
        ('usb_commands', journal / 'usb_commands.jsonl'),
        ('hardware_readbacks', journal / 'hardware_readbacks.jsonl'),
    ):
        count, state = jsonl_count(file)
        checks[label] = f'{state} ({count} records)' if count is not None else state

    paired = session / 'comparison_candidates.jsonl'
    count, state = jsonl_count(paired)
    checks['pulse_comparison'] = f'{state} ({count} records)' if count is not None else state
    count, state = jsonl_count(session / 'esp32_events.jsonl')
    checks['vibeat_ble'] = f'{state} ({count} records)' if count is not None else state

    # Camera readback evidence must be semantically valid, not just JSON syntax.
    readback_file = journal / 'hardware_readbacks.jsonl'
    if checks['hardware_readbacks'].startswith('PASS'):
        with readback_file.open(encoding='utf-8') as f:
            records = [json.loads(line) for line in f if line.strip()]
        camera_events = [r for r in records if r.get('event') == 'camera_readback'
                         and r.get('phase') == 'after_start']
        runtime_events = [r for r in records if r.get('event') == 'runtime_stream_statistics'
                          and r.get('phase') == 'after_start']
        valid_reads = [r for r in camera_events if r.get('status') == 'VALID_RESPONSE'
                       and isinstance(r.get('value_bits'), int)]
        if not camera_events or not runtime_events:
            checks['hardware_readbacks'] = 'FAIL_MISSING_CAMERA_OR_RUNTIME_EVENTS'
        elif not valid_reads:
            checks['hardware_readbacks'] = 'FAIL_NO_VALID_CAMERA_SETTING_READBACK'
        else:
            checks['hardware_readbacks'] = (f'PASS ({len(valid_reads)} valid camera readbacks, '
                                           f'{len(runtime_events)} runtime stream records)')

    # Pulse assessment is a separate required outcome; never claim accuracy
    # merely because BLE samples or a comparison file exists.
    roi_count = 0
    optical_logs = list((session / 'kinect').glob('heart_rgb_*.jsonl'))
    for optical in optical_logs:
        try:
            with optical.open(encoding='utf-8') as f:
                roi_count += sum(1 for line in f if line.strip() and
                                 json.loads(line).get('event') == 'roi_sample')
        except (OSError, ValueError) as exc:
            checks['pulse_roi'] = f'INVALID_OPTICAL_LOG: {exc}'
            break
    else:
        checks['pulse_roi'] = f'PASS ({roi_count} ROI samples)' if roi_count else 'FAIL_NO_VALID_FOREHEAD_ROI'

    required_hardware = ('frame_manifest', 'color_bgra', 'color_device', 'depth_native', 'ir_native',
                         'frame_index', 'frame_metadata', 'depth_assembly', 'usb_stream', 'usb_commands',
                         'hardware_readbacks', 'calibration', 'factory_p0')
    hardware_ok = all(checks[k].startswith('PASS') for k in required_hardware)
    pulse_ok = (checks['pulse_roi'].startswith('PASS') and
                checks['pulse_comparison'].startswith('PASS') and
                checks['vibeat_ble'].startswith('PASS'))
    checks['hardware_acceptance'] = 'PASS' if hardware_ok else 'FAIL'
    checks['pulse_acceptance'] = 'PASS' if pulse_ok else 'FAIL'
    return checks, hardware_ok and pulse_ok



def finalize(case, supervisor_exit):
    """Finalize newly captured evidence only; never rewrite existing reports."""
    from .acquisition import _kinecttrace_joint_completion_gate
    from .usbtrace import examine_usb_session
    case = Path(case).resolve(strict=True)
    gate, reason = _kinecttrace_joint_completion_gate(case)
    if supervisor_exit != 0 or not gate:
        print('FULL ACCEPTANCE: FAIL | '+reason, flush=True)
        return False
    session, = case.glob('joint_*')
    journal = case / 'journals'
    manifest = json.loads((session / 'manifest.json').read_text())
    unchanged = manifest.get('research_monitor_unchanged_during_run') is True
    from ._cli_progress import verification_progress
    print('\nEVIDENCE VERIFICATION', flush=True)
    archive = verify_archive(session / 'kinect/rgb_evidence', progress=verification_progress)
    print('  Reconciling hardware and reference evidence...', flush=True)
    checks, evidence_ok = validate(session, journal, archive_result=archive)
    contract = audit(session, journal, verify_bytes=True, archive_result=archive)
    usb = examine_usb_session(journal)
    usb_ok = usb.get('status') == 'EVIDENCE_VALIDATED' and not usb.get('issues')
    checks['usbtrace'] = 'PASS' if usb_ok else 'FAIL'
    checks['full_camera_contract'] = contract['status']
    accepted = evidence_ok and archive[1] and contract['status'] == 'PASS' and unchanged and usb_ok
    for name in ('depth_assembly.jsonl', 'usb_stream.jsonl', 'usb_commands.jsonl', 'hardware_readbacks.jsonl', 'factory_p0.bin'):
        source, target = journal / name, session / name
        if source.is_file():
            if target.exists():
                if not target.samefile(source):
                    raise RuntimeError('Conflicting journal: '+name)
            else:
                os.link(source, target)
    report = {'session': str(session), 'checks': checks, 'source_unchanged': unchanged,
              'launcher_exit_code': supervisor_exit, 'kinect_monitor_exit_code': manifest['kinect_exit_code'],
              'status': 'PASS' if accepted else 'FAIL_INCOMPLETE_EVIDENCE'}
    for name, data in [('kinecttrace_full_capture_contract.json', contract), ('kinecttrace_acceptance.json', report)]:
        with (case / name).open('x') as f:
            json.dump(data, f, indent=2)
            f.write('\n')
    for label in ('calibration', 'hardware_acceptance', 'pulse_acceptance', 'usbtrace', 'full_camera_contract'):
        print(f'  {label.replace("_", " " ).capitalize():<25} {checks[label]}', flush=True)
    for issue in contract['failures']:
        print('  Finding: '+issue, flush=True)
    print('FULL ACCEPTANCE: '+report['status'], flush=True)
    return accepted
