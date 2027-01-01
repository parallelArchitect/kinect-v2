"""KinectTrace-owned recording API using preserved V7 acquisition lifecycle.

No research repository or frozen baseline is needed at runtime.  Fail closed on
native ABI and user-selected runtime dependencies before camera acquisition.
"""
from __future__ import annotations
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from datetime import datetime, timezone

class AcquisitionError(RuntimeError):
    pass

def record(*, driver, bridge, serial, output_root, duration=30.0, s5w_address, model=None):
    if not 20 <= duration <= 120:
        raise AcquisitionError('Duration must be 20..120 seconds')
    argv=['--driver',str(driver),'--bridge',str(bridge),'--serial',str(serial),
          '--output',str(output_root),'--duration',str(duration),'--s5w-address',str(s5w_address)]
    if model is not None:argv+=['--model',str(model)]
    code=main(argv)
    if code:
        raise AcquisitionError('KinectTrace recording failed; review acquisition report')
    return {'status':'EVIDENCE_VALIDATED'}

def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def preflight(driver, bridge, serial, model=None):
    native = Path(driver).expanduser().resolve(strict=True)
    capture = Path(bridge).expanduser().resolve(strict=True)
    if not Path(serial).is_char_device():
        raise RuntimeError('Vibeat serial interface is not a character device')
    if not os.access(serial, os.R_OK | os.W_OK):
        raise RuntimeError('Vibeat serial device permission denied')
    # The monitor relies on these existing validated API dependencies.
    try:
        import numpy, scipy, cv2
        from ultralytics import YOLO
    except ImportError as error:
        raise RuntimeError(f'Missing live acquisition dependency: {error}. Install kinecttrace-examiner[live].') from error
    if model is not None and not Path(model).expanduser().is_file():
        raise RuntimeError(f'Pose model not found: {model}')
    lib = ctypes.CDLL(str(native), mode=ctypes.RTLD_GLOBAL)
    for symbol in ('open','submit','close','destroy','status'):
        if not hasattr(lib,'kinecttrace_native_writer_'+symbol):
            raise RuntimeError('Native writer symbol missing: '+symbol)
    bridge_lib = ctypes.CDLL(str(capture))
    for symbol in ('limb_open_evidence','limb_next_evidence','limb_close','limb_get_calibration_json','limb_fps_watchdog_report_json'):
        if not hasattr(bridge_lib,symbol):
            raise RuntimeError('Native capture bridge symbol missing: '+symbol)
    bridge_lib.limb_evidence_contract_version.argtypes=[]
    bridge_lib.limb_evidence_contract_version.restype=ctypes.c_uint32
    if bridge_lib.limb_evidence_contract_version()!=2:
        raise RuntimeError('Incorrect capture evidence ABI version')
    # Reject accidental system driver interposition.
    mapped=set()
    for line in Path('/proc/self/maps').read_text().splitlines():
        location=line.split()[-1]
        if Path(location).name.startswith('libfreenect2.so') and Path(location).is_file():
            mapped.add(Path(location).resolve())
    if mapped != {native}:
        raise RuntimeError('Bridge loaded unexpected libfreenect2 driver: '+str(sorted(map(str,mapped))))
    return {'status':'PASS','driver_sha256':digest(native),'bridge_sha256':digest(capture)}


def resolve_native_component(value, *, key, filename):
    """Use explicit override, configured path, or the SDK installation's native directory.

    Never scan research trees or silently choose among arbitrary system libraries.
    """
    if value:
        path = Path(value).expanduser().resolve()
        if not path.is_file():
            raise RuntimeError(f'{key}: explicitly selected library missing: {path}')
        return path
    configured = os.environ.get(key)
    if configured:
        path = Path(configured).expanduser().resolve()
        if not path.is_file():
            raise RuntimeError(f'{key}: configured library missing: {path}')
        return path
    # Native runtime installed separately from the Python wheel.
    runtime = Path(sys.prefix) / 'native'
    if runtime.exists():
        manifest = runtime / 'NATIVE_MANIFEST.sha256'
        path = runtime / filename
        if not manifest.is_file() or not path.is_file():
            raise RuntimeError(f'{key}: incomplete installed native runtime')
        entries = [line.split() for line in manifest.read_text().splitlines() if line.strip()]
        matches = [row[0] for row in entries if len(row) == 2 and row[1] == filename]
        if len(matches) != 1 or digest(path) != matches[0]:
            raise RuntimeError(f'{key}: installed native checksum mismatch')
        return path.resolve()
    # venv/bin/python -> SDK_ROOT/venv; SDK_ROOT/native is populated by the
    # standalone installer. Do NOT resolve the Python symlink into /usr/bin.
    executable = Path(sys.executable)
    if executable.parent.name != 'bin' or executable.parent.parent.name != 'venv':
        raise RuntimeError(f'{key}: native backend not configured. Set {key} or pass explicit override.')
    path = executable.parent.parent.parent / 'native' / filename
    if not path.is_file():
        raise RuntimeError(f'{key}: installed library missing: {path}')
    return path.resolve()


def _kinecttrace_joint_completion_gate(case):
    """Reject a superficially successful supervisor when its camera child failed."""
    sessions = [p for p in case.glob('joint_*') if p.is_dir()]
    if len(sessions) != 1:
        return False, f'Expected one synchronized session, found {len(sessions)}'
    manifest = sessions[0] / 'manifest.json'
    if not manifest.is_file():
        return False, 'Joint acquisition manifest missing'
    try:
        data = json.loads(manifest.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        return False, f'Joint acquisition manifest unreadable: {error}'
    if type(data.get('kinect_exit_code')) is not int or data['kinect_exit_code'] != 0:
        return False, f"Kinect monitor exit: {data.get('kinect_exit_code')!r} (required: 0)"
    if data.get('status') not in (None, 'COMPLETE'):
        return False, f"Joint manifest status: {data['status']}"
    if data.get('serial_errors') != []:
        return False, f"Serial errors: {data.get('serial_errors')!r}"
    if type(data.get('s5w_valid_packets_observed')) is not int or data['s5w_valid_packets_observed'] <= 0:
        return False, 'No valid Vibeat reference packets'
    logs = data.get('kinect_logs')
    if not isinstance(logs, list) or len(logs) != 1 or not Path(logs[0]).is_file():
        return False, 'Missing or ambiguous Kinect recording log'
    return True, 'Acquisition gate passed; full Core/Governor examination pending'


def main(argv=None):
    p=argparse.ArgumentParser(prog='kinecttrace record',description='Proven lifecycle Kinect v2 + Vibeat recording')
    p.add_argument('--driver',default=None,help='Override auto-discovered native driver')
    p.add_argument('--bridge',default=None,help='Override auto-discovered capture bridge')
    p.add_argument('--serial', default=None, help='Override configured ESP32 interface')
    p.add_argument('--s5w-address', default=None, help='Override configured Vibeat address')
    p.add_argument('--output',type=Path,default=Path.home()/'kinecttrace_recordings')
    p.add_argument('--duration',type=float,default=30.0)
    p.add_argument('--model',default=None)
    p.add_argument('--preflight',action='store_true')
    a=p.parse_args(argv)
    if not 20 <= a.duration <= 120: p.error('Duration must be 20..120 seconds')
    try:
        a.driver = resolve_native_component(a.driver, key='KINECTTRACE_DRIVER_LIBRARY', filename='libfreenect2.so.0.4.0')
        a.bridge = resolve_native_component(a.bridge, key='KINECTTRACE_CAPTURE_BRIDGE', filename='libkinecttrace_capture_bridge_verified.so')
        from .discovery import resolve_configuration
        a.serial, a.s5w_address = resolve_configuration(
            serial=a.serial, address=a.s5w_address
        )
        checks=preflight(a.driver,a.bridge,a.serial,a.model)
    except (OSError,RuntimeError) as error:
        print('KINECTTRACE PREFLIGHT FAILED:',error,file=sys.stderr)
        return 2
    print('KINECTTRACE | NATIVE RUNTIME PREFLIGHT: PASS', flush=True)
    if a.preflight: return 0
    out=a.output.expanduser().resolve()
    out.mkdir(parents=True,exist_ok=True)
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    case=out / ('case_'+stamp)
    case.mkdir()
    journal=case/'journals';journal.mkdir()
    env=os.environ.copy()
    env.update({
        'LD_LIBRARY_PATH':str(Path(a.driver).resolve().parent) + ((':' + env['LD_LIBRARY_PATH']) if env.get('LD_LIBRARY_PATH') else ''),
        'KINECTTRACE_CAPTURE_EVIDENCE':'1',
        'KINECTTRACE_EVIDENCE_BRIDGE':str(Path(a.bridge).resolve()),
        'KINECTTRACE_USB_STREAM_JSONL':str(journal/'usb_stream.jsonl'),
        'KINECTTRACE_USB_COMMAND_JSONL':str(journal/'usb_commands.jsonl'),
        'KINECTTRACE_DEPTH_ASSEMBLY_JSONL':str(journal/'depth_assembly.jsonl'),
        'KINECTTRACE_HARDWARE_READBACKS_JSONL':str(journal/'hardware_readbacks.jsonl'),
        'KINECTTRACE_CALIBRATION_P0_BIN':str(journal/'factory_p0.bin'),
        'KINECTTRACE_FPS_WATCHDOG_ENABLE':'1',
    })
    # Use the January 1, 2027 hardware-accepted synchronization configuration.
    env.pop('KINECTTRACE_INDEPENDENT_STREAM_DIR', None)
    env['KINECTTRACE_PULSE_BOUNDED_LISTENER'] = '1'
    args=[sys.executable, str(Path(__file__).parent/'_proven_lifecycle'/'supervisor.py'),
          '--bridge',str(Path(a.bridge).resolve()),'--serial',a.serial,
          '--duration',str(a.duration),'--output-root',str(case),
          '--s5w-address',a.s5w_address]
    if a.model:args+=['--model',str(Path(a.model).expanduser().resolve())]
    (case/'sdk_capture_provenance.json').write_text(json.dumps({
      'sdk_capture_schema':'kinecttrace.proven_lifecycle.v1',
      'command':args,'sha256':checks,'date_utc':stamp},indent=2)+'\n')
    print(f'  Recording duration: {a.duration:g} seconds', flush=True)
    print('  Evidence directory:', case, flush=True)
    print('  Waiting for reference and camera startup...', flush=True)
    with (case/'launcher_stdout.txt').open('wb') as stdout, (case/'launcher_stderr.txt').open('wb') as stderr:
        process=subprocess.Popen(args, env=env,stdout=stdout,stderr=stderr,start_new_session=True)
        try:
            # Explicit bounded watchdog including YOLO startup and native finalize.
            rc=process.wait(timeout=120+a.duration+90)
        except subprocess.TimeoutExpired:
            import signal
            os.killpg(process.pid,signal.SIGINT)
            try:rc=process.wait(timeout=45)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid,signal.SIGTERM)
                try:rc=process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid,signal.SIGKILL)
                    rc=process.wait(timeout=10)
        except KeyboardInterrupt:
            import signal
            os.killpg(process.pid,signal.SIGINT)
            try:rc=process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid,signal.SIGTERM); rc=process.wait(timeout=10)
    sessions=[x for x in case.glob('joint_*') if x.is_dir()]

    # Report supervisor failures before secondary manifest errors.
    if rc != 0:
        _report_supervisor_failure(case, rc)

    from ._capture_acceptance import finalize
    try:
        accepted = finalize(case, rc)
    except Exception as exc:
        print(f'FULL ACCEPTANCE FAILED: {type(exc).__name__}: {exc}', flush=True)
        accepted = False
    if not _kinecttrace_record_summary(case,rc,sessions,accepted=accepted) or not accepted:
        if rc == 0:
            _report_supervisor_failure(case, rc)
        return 2
    return 0



def _report_supervisor_failure(case, rc):
    """Expose actual acquisition diagnostics without dumping raw logs."""
    print("\\nKINECTTRACE | ACQUISITION DIAGNOSTICS".replace("\\n", "\n"), flush=True)
    print(f"  Supervisor exit: {rc}", flush=True)

    for name in ("launcher_stdout.txt", "launcher_stderr.txt"):
        path = case / name
        try:
            if not path.is_file() or path.stat().st_size == 0:
                continue
            with path.open("rb") as stream:
                stream.seek(max(0, path.stat().st_size - 65536))
                lines = stream.read().decode("utf-8", errors="replace").splitlines()

            for line in lines:
                if "PREFLIGHT FAIL:" in line:
                    print("  " + line.strip(), flush=True)
                elif line.startswith("Camera not opened"):
                    print("  Camera acquisition: NOT STARTED", flush=True)

            print(f"  Diagnostic log: {path}", flush=True)
        except OSError:
            print(f"  Diagnostic log unavailable: {path}", flush=True)

    for session in sorted(case.glob("joint_*")):
        for name in ("esp32_serial.raw", "esp32_events.jsonl"):
            path = session / name
            if path.is_file():
                print(f"  Reference evidence: {path}", flush=True)


def _kinecttrace_record_summary(case, supervisor_exit, sessions, *, accepted=False):
    """Evidence-backed user report. Never equate successful process exit with acceptance."""
    import json
    from pathlib import Path

    def value(x):
        return str(x) if x is not None else 'NOT AVAILABLE'

    manifest = None
    error = None
    if len(sessions) == 1:
        path = sessions[0] / 'manifest.json'
        try:
            manifest = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(manifest, dict):
                raise ValueError('manifest is not an object')
        except (OSError, ValueError) as exc:
            error = f'Missing or unreadable joint manifest: {exc}'
    else:
        error = f'Expected exactly one joint session; found {len(sessions)}'

    monitor = manifest.get('kinect_exit_code') if manifest else None
    vibeat = manifest.get('s5w_valid_packets_observed') if manifest else None
    status = manifest.get('status') if manifest else None
    logs = manifest.get('kinect_logs') if manifest else None
    serial_errors = manifest.get('serial_errors') if manifest else None
    print('\nKINECTTRACE | RECORDING RESULT', flush=True)
    print(f'  Supervisor: {"PASS" if supervisor_exit == 0 else "FAIL"} (exit {supervisor_exit})', flush=True)
    print(f'  Kinect monitor: {"PASS" if monitor == 0 else "FAIL/UNKNOWN"} (exit {value(monitor)})', flush=True)
    print(f'  Vibeat valid packets: {value(vibeat)}', flush=True)

    core = None
    try:
        from .hardware_core import examine_hardware_session
        core = examine_hardware_session(case)
    except Exception as exc:
        error = f'Core examination unavailable: {type(exc).__name__}: {exc}' if error is None else error
    if isinstance(core, dict):
        print(f'  Frames indexed: {value(core.get("native_frame_count"))}', flush=True)
        gaps = core.get('sequence_gaps')
        if isinstance(gaps, dict):
            fmt = ', '.join(f'{k}={value(v)}' for k, v in gaps.items())
            print(f'  Sequence gaps: {fmt}', flush=True)
        print(f'  USBTrace: {value(core.get("usbtrace_status"))}', flush=True)
        print(f'  HardwareCore: {value(core.get("status"))}', flush=True)
        issues = core.get('issues')
        if issues:
            print('  Issues: ' + ', '.join(map(str, issues)), flush=True)

    logs_valid = isinstance(logs, list) and len(logs) == 1 and isinstance(logs[0], str) and Path(logs[0]).is_file()
    capture_ok = (supervisor_exit == 0 and len(sessions) == 1 and monitor == 0
                  and status in (None, 'COMPLETE') and type(vibeat) is int and vibeat > 0
                  and serial_errors == [] and logs_valid)
    print(f'  Joint session: {"VERIFIED" if capture_ok else "NOT VERIFIED"}', flush=True)
    if not capture_ok:
        print('  CAPTURE: FAIL / NOT VERIFIED', flush=True)
    else:
        print('  CAPTURE: COMPLETE (joint monitor and reference present)', flush=True)
    # Core stand-alone evidence status does not establish the full camera contract.
    print('  FORENSIC ACCEPTANCE: NOT ESTABLISHED' if not (accepted and capture_ok and core and core.get('status') == 'EVIDENCE_VALIDATED')
          else '  FORENSIC ACCEPTANCE: EVIDENCE VALIDATED', flush=True)
    if error:
        print(f'  Examiner limitation: {error}', flush=True)
    print(f'  Evidence: {case}', flush=True)
    final_ok = accepted and capture_ok and isinstance(core, dict) and core.get('status') == 'EVIDENCE_VALIDATED'
    print('FINAL RESULT: ' + ('PASS' if final_ok else 'FAIL'), flush=True)
    return final_ok
