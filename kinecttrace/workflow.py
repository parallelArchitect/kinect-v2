"""KinectTrace Core: governed evidence examination and publication.

No camera, UI, ML, or global state. Input instrument reports remain independently
usable; the governor recomputes their measurements and validates contracts before
any accepted examiner artifact can be published.
"""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import json
import os

from .governor import independently_reconcile, EvidenceContractError
from .measurement_contracts import audit_governor_report, ContractError


def _paths(run, destination):
    source = Path(run).expanduser().resolve(strict=True)
    output = Path(destination).expanduser().resolve()
    # The entire derived-output namespace must be outside the original evidence.
    if output.is_relative_to(source):
        raise ContractError('OUTPUT_WITHIN_ORIGINAL_EVIDENCE')
    acceptance = output.with_name(output.stem + '.examiner.json')
    if output == acceptance or output.exists() or acceptance.exists():
        raise ContractError('REFUSING_TO_OVERWRITE_DERIVED_OUTPUT')
    return source, output, acceptance


def examine_and_publish(run, pulse_report, frame_report, *, output,
                        prior_correlation=None, window_duration_s=20.0):
    """Reconcile, independently audit, then emit governed + examiner artifacts.

    Returns a publication descriptor. A bad source, contradictory same-metric
    observation, or incomplete contract prevents an accepted examiner artifact.
    No raw sources or instrument inputs are modified.
    """
    source, destination, acceptance = _paths(run, output)
    report = independently_reconcile(source, pulse_report, frame_report,
                                     window_duration_s=window_duration_s,
                                     prior_correlation=prior_correlation)
    if report['status'] != 'SOURCE_RECONCILIATION_PASS':
        raise ContractError('CORE_RECONCILIATION_BLOCKED: ' +
                            str(report.get('same_metric_contradictions', [])[:3]))
    audited = audit_governor_report(report)
    if audited['status'] != 'MEASUREMENT_CONTRACT_PASS':
        raise ContractError('CORE_MEASUREMENT_CONTRACT_BLOCKED')
    # These aren't causal conclusions: only individually typed, independently
    # verified observations enter the examiner publication channel.
    examiner = {
        'schema': 'kinecttrace.core_examiner_publication.v1',
        'status': 'ACCEPTED_MEASUREMENTS_ONLY',
        'recording': source.name,
        'measurements': audited['examiner_measurements'],
        'claim_count': audited['contract_validation']['claims_checked'],
        'same_metric_contradictions': [],
        'source_index_sha256': audited['source_index_sha256'],
        'analysis_scope': audited['scope'],
        'integrity_scope': audited['source_integrity_scope'],
        'not_concluded': report['resolved_apparent_conflict']['not_concluded'],
    }
    governed_bytes = (json.dumps(report, sort_keys=True, indent=2) + '\n').encode()
    examiner['governor_report_sha256'] = sha256(governed_bytes).hexdigest()
    examiner_bytes = (json.dumps(examiner, sort_keys=True, indent=2) + '\n').encode()

    destination.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation prevents silent overwrites/races. Examiner publication
    # is written last, only after the governor report has been flushed.
    try:
        with destination.open('xb') as handle:
            handle.write(governed_bytes)
            handle.flush()
            os.fsync(handle.fileno())
        with acceptance.open('xb') as handle:
            handle.write(examiner_bytes)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        # On any failure never leave a seemingly accepted examiner report.
        acceptance.unlink(missing_ok=True)
        destination.unlink(missing_ok=True)
        raise
    return {'status': 'CORE_EXAMINER_PUBLICATION_PASS',
            'recording': source.name,
            'governor_report': str(destination),
            'examiner_report': str(acceptance),
            'verified_claims': examiner['claim_count'],
            'same_metric_contradictions': 0,
            'counts': report['counts'],
            'green_transitions': report['green_transitions']}
