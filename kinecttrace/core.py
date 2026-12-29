"""Unified read-only KinectTrace Core examination and report publication.

Integrates validated specialist APIs. No ML, agents or modifications to original
capture data. Internal report staging is private; only accepted case artifacts
are published. Other native-case instruments remain external until matched source
identity and clock contracts can be verified.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import json
import os
import shutil
import tempfile

from .workflow import examine_and_publish
from .case_analysis import compare_cases
from .forensic_reporting import assemble, publish


class CoreError(RuntimeError):
    pass


@dataclass(frozen=True)
class Instrument:
    name: str
    source: str
    invocation: str
    required: bool = True


INSTRUMENTS = (
    Instrument('PulseTrace', 'preserved optical evidence', 'examine_pulse_recording'),
    Instrument('FrameTrace', 'RGB archive index', 'examine_frame_recording'),
    Instrument('ReconciliationCore', 'PulseTrace + FrameTrace', 'examine_and_publish'),
    Instrument('ContractGate', 'governed measurements', 'audit_governor_report'),
    Instrument('CaseInvestigator', 'accepted governed artifacts', 'compare_cases'),
    Instrument('ExaminerReport', 'accepted case findings', 'assemble + publish'),
)


def _validate_sources(run_a, run_b, output):
    runs = [Path(r).expanduser().resolve(strict=True) for r in (run_a, run_b)]
    if any(not r.is_dir() for r in runs) or runs[0] == runs[1]:
        raise CoreError('Two distinct source recording directories are required')
    out = Path(output).expanduser().resolve()
    if out.suffix != '.json':
        raise CoreError('Output must be a .json report path')
    if any(out.is_relative_to(r) for r in runs):
        raise CoreError('Refusing to write reports inside immutable source evidence')
    if any(p.exists() for p in (out, out.with_suffix('.html'), out.with_suffix('.txt'))):
        raise CoreError('Existing report outputs will not be overwritten')
    return runs, out


def examine_case(run_a, run_b, *, output, window_duration_s=20.0, prior_correlations=None):
    """Run instrument APIs and complete guarded publication in one API call.

    The completed report includes only evidence from the selected recordings.
    Native USB / GPU logs are never auto-associated based on proximity alone.
    """
    runs, destination = _validate_sources(run_a, run_b, output)
    if window_duration_s <= 0:
        raise CoreError('Window duration must be positive')
    if prior_correlations is not None and len(prior_correlations) != 2:
        raise CoreError('Expected two optional correlation inputs')
    try:
        from kinecttrace_pulse_api import examine_pulse_recording, examine_frame_recording
    except ImportError as e:
        raise CoreError('Existing instrument SDK kinecttrace_pulse_api not importable; check PYTHONPATH') from e

    # Temporary derived evidence is kept away from the original source trees.
    with tempfile.TemporaryDirectory(prefix='kinecttrace-core-') as staging:
        stage = Path(staging)
        pulses = []
        governed = []
        examiner = []
        for i, run in enumerate(runs):
            pulse = examine_pulse_recording(run, verify_all_rgb=False)
            frame = examine_frame_recording(run)
            if not isinstance(pulse, dict) or not isinstance(frame, dict):
                raise CoreError('Instrument violated structured-report contract')
            previous = None
            if prior_correlations is not None and prior_correlations[i] is not None:
                previous = json.loads(Path(prior_correlations[i]).read_text(encoding='utf8'))
            result = examine_and_publish(
                run, pulse, frame, output=stage / f'run_{i}.json',
                prior_correlation=previous, window_duration_s=window_duration_s)
            if result['status'] != 'CORE_EXAMINER_PUBLICATION_PASS':
                raise CoreError(f'Core publication blocked for {run.name}')
            pulses.append(pulse)
            governed.append(Path(result['governor_report']))
            examiner.append(Path(result['examiner_report']))
        case = compare_cases(runs[0], governed[0], examiner[0], pulses[0],
                             runs[1], governed[1], examiner[1], pulses[1])
        report = assemble(case)
        # Add structured coverage without converting absent evidence into a pass.
        report['core_execution'] = {
            'schema': 'kinecttrace.core_execution.v1',
            'invoked': [i.name for i in INSTRUMENTS],
            'source_recordings': [r.name for r in runs],
            'workflow': 'instrument -> independent reconciliation -> contract gate -> comparison -> examiner',
            'source_write_policy': 'READ_ONLY',
            'external_native_instruments': 'NOT_INVOKED_NO_RECORDING_IDENTITY_LINK',
            'rgb_frame_content_rehashed_in_this_run': False,
        }
        # Generated report path only. Files are published exclusively after all
        # provenance and measurement checks pass.
        outputs = publish(report, destination, runs)
        return {'status': 'KINECTTRACE_CORE_CASE_ACCEPTED',
                'findings': len(report['findings']),
                'verified_claims': sum(s['verified_claims'] for s in report['summary'].values()),
                'reports': {key: str(path) for key, path in zip(('json', 'html', 'text'), outputs)},
                'causal_status': report['status'],
                'recordings': [r.name for r in runs]}


def instrument_registry():
    """Return only installed validated case pipeline instrument contract names."""
    return tuple(INSTRUMENTS)

# Native hardware examination is an independent, explicitly selected workflow.
# It is never implicitly attached to the PulseTrace two-recording case workflow.
def examine_native_hardware(session, *, output=None):
    """Reconcile one native hardware bundle using USBTrace, without acquisition."""
    from .hardware_core import examine_hardware_session, publish_hardware_session
    if output is None:
        return examine_hardware_session(session)
    return publish_hardware_session(session, output=output)


def native_hardware_instrument_registry():
    """Installed native-hardware instrument contracts; no device required."""
    return (Instrument('USBTrace', 'explicit native USB command and readback evidence',
                       'examine_usb_session'),
            Instrument('NativeFrameJournal', 'explicit native RGB/depth journal',
                       'examine_hardware_session'),
            Instrument('HardwareCore', 'USBTrace + journal + runtime statistics',
                       'examine_native_hardware'))



def preserved_examiner_instrument_registry():
    """Optional reporting-only instrument, never called during acquisition."""
    return (Instrument('PreservedExaminer',
                       'already accepted cross-instrument examination',
                       'examine_preserved_evidence'),)


def examine_preserved_evidence(report_file, *, cache_dir, deep_verify=False):
    """Reuse immutable examiner instrument outputs through the Governor."""
    from .preserved_examiner import examine_preserved
    return examine_preserved(report_file, cache_dir=cache_dir, deep_verify=deep_verify)


def timing_instrument_registry():
    return (Instrument('FrameTraceTiming', 'preserved host loop timing + archive index', 'examine_host_timing', required=False),)


def examine_host_timing(case):
    """Explicit optional forensic workflow, through Governor; never invokes GPU."""
    from .governor import govern_host_timing
    return govern_host_timing(case)
