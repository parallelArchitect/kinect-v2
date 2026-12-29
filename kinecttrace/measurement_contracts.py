"""KinectTrace Core typed measurement contract and examiner publication gate.

Pure stdlib, dataset-independent, deterministic, immutable input. Measures are
observations/derivations, not fault diagnoses. Does not call acquisition hardware.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from hashlib import sha256
from pathlib import Path
import json
import math
from typing import Mapping

SCHEMA = 'kinecttrace.measurement_contract.v1'
SCOPES = {
    'camera_color_sequence_discontinuity_events': ('CAMERA_COLOR_SEQUENCE_ID','ADJACENT_DELIVERED_RGB_FRAMES','COUNT_ADJACENT_PAIRS_WITH_SEQ_DELTA_GT_ONE','events'),
    'camera_color_sequence_ids_skipped': ('CAMERA_COLOR_SEQUENCE_ID','ADJACENT_DELIVERED_RGB_FRAMES','SUM_POSITIVE_SEQ_DELTA_MINUS_ONE','sequence_ids'),
    'optical_archive_index_nonadjacency_events': ('ARCHIVED_RGB_RECORD_INDEX','CONSECUTIVE_OPTICAL_ROI_SAMPLES','COUNT_ADJACENT_OPTICAL_SAMPLES_WITH_ARCHIVE_INDEX_DELTA_NE_ONE','events'),
    'host_rgb_interarrival_max_ms': ('HOST_MONOTONIC_CAPTURE_RETURN','ADJACENT_DELIVERED_RGB_FRAMES','MAX_TIMESTAMP_DELTA','ms'),
}

class ContractError(ValueError):
    pass

@dataclass(frozen=True)
class Measurement:
    metric_id: str
    value: int | float
    sequence_domain: str
    population: str
    algorithm: str
    unit: str
    clock_domain: str
    start_ns: int | None
    end_ns: int | None
    source_sha256: str
    source_ref: str
    instrument: str
    semantics_version: int = 1

    def validate(self):
        if self.metric_id not in SCOPES:
            raise ContractError(f'Unregistered or ambiguous metric: {self.metric_id!r}')
        expected = SCOPES[self.metric_id]
        if (self.sequence_domain,self.population,self.algorithm,self.unit) != expected:
            raise ContractError(f'Incorrect domain/counting method for {self.metric_id}')
        if self.clock_domain != 'HOST_MONOTONIC_CAPTURE_RETURN':
            raise ContractError('Unreconciled or undisclosed clock domain')
        if not isinstance(self.value,(int,float)) or isinstance(self.value,bool) or not math.isfinite(self.value):
            raise ContractError('Nonfinite or nonnumeric measurement')
        if self.value < 0:
            raise ContractError('Negative count/interval')
        if self.unit in ('events','sequence_ids') and not isinstance(self.value,int):
            raise ContractError('Count must be an integer')
        if (self.start_ns is None) != (self.end_ns is None):
            raise ContractError('Time interval boundaries must both be supplied or both null')
        if self.start_ns is not None and (not isinstance(self.start_ns,int) or not isinstance(self.end_ns,int) or self.end_ns<=self.start_ns):
            raise ContractError('Invalid half-open monotonic time interval')
        if len(self.source_sha256)!=64 or any(c not in '0123456789abcdef' for c in self.source_sha256):
            raise ContractError('Source SHA-256 must be lowercase hex')
        if not self.source_ref or not self.instrument:
            raise ContractError('Source reference and instrument required')
        return self

    def identity(self):
        return (self.metric_id, self.sequence_domain, self.population, self.algorithm,
                self.clock_domain, self.start_ns, self.end_ns, self.source_sha256)


def _create(metric, value, *, instrument, digest, source_ref, start=None, end=None):
    dom,pop,alg,unit = SCOPES[metric]
    return Measurement(metric,value,dom,pop,alg,unit,'HOST_MONOTONIC_CAPTURE_RETURN',
                       start,end,digest,source_ref,instrument).validate()


def from_governor(report: Mapping) -> list[Measurement]:
    """Convert independently verified source measurements to typed contracts.

    NEVER converts different metric populations to the same 'gaps' claim.
    Requires governor's source verification and a noncontradictory report.
    """
    if report.get('status')!='SOURCE_RECONCILIATION_PASS' or report.get('same_metric_contradictions'):
        raise ContractError('Governor has not cleared same-metric contradictions')
    source=report['verified_source_index']
    digest=source['sha256']; ref=source['path']
    c=report['counts']
    result=[
        _create('camera_color_sequence_discontinuity_events',c['color_sequence_discontinuities'],instrument='FrameTrace/Core',digest=digest,source_ref=ref),
        _create('camera_color_sequence_ids_skipped',c['skipped_color_sequence_ids'],instrument='FrameTrace/Core',digest=digest,source_ref=ref),
    ]
    if c.get('largest_host_interarrival_ms') is not None:
        result.append(_create('host_rgb_interarrival_max_ms',c['largest_host_interarrival_ms'],instrument='FrameTrace/Core',digest=digest,source_ref=ref))
    for row in report['window_reconciliation']:
        start,end=row['start_host_monotonic_ns'],row['end_host_monotonic_ns']
        result += [
            _create('camera_color_sequence_discontinuity_events',row['color_sequence_discontinuity_events'],instrument='FrameTrace/Core',digest=digest,source_ref=ref,start=start,end=end),
            _create('camera_color_sequence_ids_skipped',row['skipped_color_sequence_ids'],instrument='FrameTrace/Core',digest=digest,source_ref=ref,start=start,end=end),
            _create('optical_archive_index_nonadjacency_events',row['optical_sample_archive_index_nonadjacency_events'],instrument='PulseTrace/Core',digest=digest,source_ref=ref,start=start,end=end),
        ]
    return result


def evaluate_claims(claims: list[Measurement]) -> dict:
    """Return PASS only for identical semantic metric + interval + source.

    Different domains are intentionally not compared; same metric contradictory
    values are blocked even if each report declares itself successful.
    """
    groups={}
    for m in claims:
        m.validate()
        groups.setdefault(m.identity(),[]).append(m)
    contradictions=[]
    for identity,values in groups.items():
        if len({v.value for v in values})>1:
            contradictions.append({'metric_id':identity[0], 'interval_start_ns':identity[5],
                                   'interval_end_ns':identity[6],
                                   'claims':[{'instrument':v.instrument,'value':v.value} for v in values]})
    return {'status':'BLOCK_EXAMINER_PUBLICATION' if contradictions else 'MEASUREMENT_CONTRACT_PASS',
            'claims_checked':len(claims),'same_metric_contradictions':contradictions}


def audit_governor_report(report: Mapping, *, index_path: Path | None=None) -> dict:
    """Verify current source-index hash again before publishing typed findings."""
    index=report['verified_source_index']
    p=Path(index_path or index['path'])
    if not p.is_file() or sha256(p.read_bytes()).hexdigest()!=index['sha256']:
        raise ContractError('SOURCE_INDEX_SHA256_MISMATCH')
    claims=from_governor(report)
    outcome=evaluate_claims(claims)
    return {'schema':SCHEMA,'recording':report.get('recording'),
            'status':outcome['status'],'governor_status':report['status'],
            'source_index_sha256':index['sha256'],
            'contract_validation':outcome,
            'examiner_measurements':[asdict(m) for m in claims],
            'scope':'Sequence/counting/timing semantics validated; not causal fault attribution',
            'source_integrity_scope':'Frame index SHA-256 verified now; complete raw RGB bytes are not rehashed by this audit'}


def save_audit(audit: Mapping, destination, *, evidence_root):
    dest=Path(destination).expanduser().resolve()
    source=Path(evidence_root).expanduser().resolve()
    if dest.is_relative_to(source):
        raise ContractError('Refusing to write inside evidence root')
    if dest.exists():
        raise ContractError('Refusing to overwrite existing report')
    dest.parent.mkdir(parents=True,exist_ok=True)
    dest.write_text(json.dumps(audit,indent=2,sort_keys=True)+'\n',encoding='utf8')
    return dest
