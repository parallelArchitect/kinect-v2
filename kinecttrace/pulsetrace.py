"""Read-only public PulseTrace examination over preserved optical/reference logs.

Delegates optical frequency review to the existing PulseTrace v2 instrument.
Never substitutes transition counts for BPM accuracy or asserts physical causation.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from .governor import (
    EvidenceContractError,
    digest as governor_digest,
    read_jsonl as governor_read_jsonl,
)
from math import isfinite
import json
from pathlib import Path
from typing import Iterable, Mapping

from .finding_parser import parse_transition, parse_paired_windows


class PulseTraceError(ValueError):
    """Invalid, incomplete or inconsistent preserved evidence."""


@dataclass(frozen=True)
class PulseSession:
    recording: Path
    optical_sha256: str
    comparison_sha256: str
    transition_count: int
    forehead_green_transitions: int
    by_region_method: Mapping[str, int]
    findings: tuple[dict, ...]

    @property
    def summary(self) -> str:
        """Concise, evidence-scoped comparison; never treat event counts as accuracy.

        Prioritize all valid paired forehead windows. A two-point transition is
        permitted only when recording-wide paired evidence is unavailable.
        This is an explicit scope decision, not a hardcoded BPM threshold.
        """
        heading = "PulseTrace — Examiner Summary"
        review = self.recording / "kinecttrace_pulsetrace_v2" / "frequency_review.json"
        comparison = self.recording / "comparison_candidates.jsonl"
        project_root = Path(__file__).resolve().parent.parent
        evidence = review if review.is_file() else comparison
        try:
            display_path = str(evidence.relative_to(project_root))
        except ValueError:
            display_path = evidence.name
        footer = f"Evidence: {display_path}" if evidence.is_file() else "Evidence: unavailable"

        paired, coverage = _scored_green_evidence(comparison)
        if paired:
            # These Low/High values span the validated, paired recording windows.
            kl, kh = min(k for k, _ in paired), max(k for k, _ in paired)
            vl, vh = min(v for _, v in paired), max(v for _, v in paired)
            finding = parse_paired_windows(paired).summary
            if coverage == "Legacy reception-time pairing; not latency-corrected.":
                finding += "\nTiming: nearest host reception; not latency-corrected."
        else:
            # A transition is a narrower, two-observation measurement. Never
            # present it as if it described an entire recording.
            primary = (f for f in self.findings if f.get("region") == "forehead"
                       and f.get("method") == "baseline_green")
            def transition_values(f):
                before, after = f.get("before"), f.get("after")
                if not isinstance(before, dict) or not isinstance(after, dict):
                    return None
                pairs = []
                for key in ("kinect_bpm", "reference_bpm"):
                    v = (before.get(key), after.get(key))
                    if not all(isinstance(x, (int, float)) and not isinstance(x, bool)
                               and isfinite(x) and x > 0 for x in v):
                        return None
                    pairs.append((min(v), max(v)))
                moment = before.get("time_s")
                if (not isinstance(moment, (int, float)) or isinstance(moment, bool)
                        or not isfinite(moment)):
                    return None
                lines = before.get("source_line"), after.get("source_line")
                if not all(type(x) is int and x > 0 for x in lines):
                    lines = (None, None)
                return moment, pairs[0], pairs[1], lines

            valid = [v for event in primary if (v := transition_values(event)) is not None]
            if not valid:
                return f"{heading}\n\nFinding: {coverage}\n\n{footer}"
            _, (kl, kh), (vl, vh), lines = min(valid, key=lambda row: row[0])
            finding = parse_transition((kl, kh), (vl, vh), source_lines=lines).summary
            finding += "\nScope: one paired transition; recording-wide comparison unavailable."

        return (f"{heading}\n\n"
                "                 Low       High      Variation\n"
                f"Kinect v2       {kl:5.1f}      {kh:5.1f} BPM   {kh-kl:5.1f} BPM\n"
                f"Vibeat S5W      {vl:5.1f}      {vh:5.1f} BPM   {vh-vl:5.1f} BPM\n\n"
                f"{finding}\n\n{footer}")

    @property
    def details(self) -> dict:
        """Structured examiner conclusion plus original, unmodified transition evidence."""
        comparison = self.recording / "comparison_candidates.jsonl"
        pairs, coverage, rows = _scored_green_evidence(comparison, with_provenance=True)
        measurements = {"frequency_transition_count": self.transition_count,
                        "forehead_green_transition_count": self.forehead_green_transitions,
                        "transitions_by_region_method": dict(self.by_region_method)}
        if pairs:
            parsed = parse_paired_windows(pairs)
            # Reuse the same validated paired windows and parser metrics as summary.
            worst = max(rows, key=lambda row: abs(row["kinect_bpm"] - row["reference_bpm"]))
            worst = dict(worst)
            worst["absolute_difference_bpm"] = abs(worst["kinect_bpm"] - worst["reference_bpm"])
            worst["evidence_file"] = str(comparison)
            measurements["paired_windows"] = parsed.support["paired_observations"]
            measurements.update(parsed.measurement)
            measurements["worst_paired_window"] = worst
            examiner = {
                "status": "MEASURED",
                "finding": (f"Mean absolute BPM difference {parsed.measurement['mean_absolute_difference_bpm']:.2f}; "
                            f"maximum {parsed.measurement['maximum_absolute_difference_bpm']:.2f} BPM "
                            f"at comparison source line {worst['source_line']}."),
                "source_line": worst["source_line"],
                "kinect_window_end_monotonic_ns": worst["kinect_window_end_monotonic_ns"],
                "timing": ("Nearest host reception, not latency-corrected" if
                           coverage == "Legacy reception-time pairing; not latency-corrected." else
                           "Reference window mean; alignment accuracy not established"),
                "interpretation": "Magnitude of disagreement measured; physical cause not established.",
            }
        else:
            examiner = {"status": "UNAVAILABLE", "finding": coverage}
        return {
            "recording_id": self.recording.name,
            "recording_path": str(self.recording),
            "sources": {"optical_sha256": self.optical_sha256, "comparison_sha256": self.comparison_sha256},
            "measurements": measurements,
            "examiner_finding": examiner,
            "findings": list(self.findings),  # retain existing developer contract
            "limitations": ["Reference-conditioned transition review; not reference-blind.",
                            "Frequency switches do not establish BPM accuracy or physical cause.",
                            "Center-field depth is not subject-motion displacement; unchanged RGB XY does not establish a motionless subject.",
                            "Overlapping windows are not independent physiological observations."],
        }

    @property
    def examination(self) -> str:
        """Examiner-readable view of measured findings; no new computations.

        Values and provenance come exclusively from the existing details API.
        Raw structured evidence remains available through ``details``/``findings``.
        """
        result = self.details
        finding = result["examiner_finding"]
        lines = ["PulseTrace — Examiner Examination", "─" * len("PulseTrace — Examiner Examination")]
        if finding["status"] != "MEASURED":
            lines.append(f"Finding: {finding['finding']}")
        else:
            m = result["measurements"]
            w = m["worst_paired_window"]
            lines += [
                f"Paired windows: {m['paired_windows']}",
                f"Mean absolute difference: {m['mean_absolute_difference_bpm']:.2f} BPM",
                f"Maximum absolute difference: {m['maximum_absolute_difference_bpm']:.2f} BPM",
                f"Worst paired window: Kinect {w['kinect_bpm']:.2f} BPM; Vibeat {w['reference_bpm']:.2f} BPM",
                f"Source line: {w['source_line']}",
                f"Window end (monotonic ns): {w['kinect_window_end_monotonic_ns']}",
                f"Timing: {finding['timing']}",
                f"Interpretation: {finding['interpretation']}",
                f"Evidence: {w['evidence_file']}",
            ]
        return "\n".join(lines)

    def evidence(self, line_number: int) -> dict:
        """Read original comparison evidence with verified SHA-256 provenance."""
        if type(line_number) is not int or line_number < 1:
            raise PulseTraceError("Evidence source line must be a positive integer")

        comparison = (self.recording / "comparison_candidates.jsonl").resolve(strict=True)

        if _digest(comparison) != self.comparison_sha256:
            raise PulseTraceError(f"Preserved comparison SHA-256 changed: {comparison}")

        try:
            for current, record in enumerate(governor_read_jsonl(comparison), 1):
                if current == line_number:
                    break
            else:
                raise PulseTraceError(
                    f"Evidence line {line_number} does not exist: {comparison}"
                )

            if _digest(comparison) != self.comparison_sha256:
                raise PulseTraceError(
                    f"Preserved comparison SHA-256 changed while reading: {comparison}"
                )

        except (EvidenceContractError, OSError, UnicodeError) as exc:
            raise PulseTraceError(
                f"Cannot read evidence line {line_number}: {comparison}: {exc}"
            ) from exc

        return {
            "source_file": str(comparison),
            "source_line": line_number,
            "source_sha256": self.comparison_sha256,
            "record": record,
        }


    @property
    def reference_validated_transitions(self) -> dict:
        """Examine forehead GREEN transitions against preserved Vibeat evidence.

        Source evidence remains read-only. Reference-conditioned spectral
        diagnostics are not interpreted as reference-blind measurements.
        """
        accepted = []
        excluded = []

        def valid_reference(record):
            bpm = record.get("vibeat_window_mean_bpm")
            count = record.get("vibeat_window_samples")
            return (
                record.get("event") == "comparison_candidate"
                and record.get("paired") is True
                and all(
                    isinstance(value, (int, float))
                    and not isinstance(value, bool)
                    and isfinite(value)
                    and value > 0
                    for value in (bpm, count)
                )
            )

        for finding in self.findings:
            if (
                finding.get("region") != "forehead"
                or finding.get("method") != "baseline_green"
            ):
                continue

            before = finding.get("before") or {}
            after = finding.get("after") or {}
            lines = (before.get("source_line"), after.get("source_line"))

            reason = None
            if not all(type(n) is int and n > 0 for n in lines):
                reason = "MISSING_SOURCE_LINE"
            else:
                records = [
                    self.evidence(n)["record"] for n in lines
                ]
                if not all(valid_reference(r) for r in records):
                    reason = "MISSING_VALID_PAIRED_VIBEAT_REFERENCE"

            spectra = (
                finding.get("spectrum_before") or {},
                finding.get("spectrum_after") or {},
            )

            if reason is None and not all(
                isinstance(s, dict) and s.get("status") == "CALCULATED"
                for s in spectra
            ):
                reason = "SPECTRAL_EVIDENCE_UNAVAILABLE"

            if reason:
                excluded.append({
                    "source_lines": lines,
                    "reason": reason,
                })
                continue

            accepted.append({
                "source_lines": lines,
                "kinect_bpm": (
                    before.get("kinect_bpm"),
                    after.get("kinect_bpm"),
                ),
                "vibeat_window_mean_bpm": (
                    records[0]["vibeat_window_mean_bpm"],
                    records[1]["vibeat_window_mean_bpm"],
                ),
                "observed_spectral_peaks_bpm": (
                    spectra[0].get("observed_peak_bpm"),
                    spectra[1].get("observed_peak_bpm"),
                ),
                "harmonic_power_ratios": (
                    spectra[0].get("double_over_fundamental_power"),
                    spectra[1].get("double_over_fundamental_power"),
                ),
                "candidate_second_harmonic":
                    finding.get("candidate_second_harmonic"),
                "reference_stable_across_transition":
                    finding.get("reference_stable_across_transition"),
            })

        return {
            "recording": self.recording.name,
            "comparison_sha256": self.comparison_sha256,
            "optical_sha256": self.optical_sha256,
            "accepted_count": len(accepted),
            "excluded_count": len(excluded),
            "accepted": accepted,
            "excluded": excluded,
            "limitations": [
                "Reference-conditioned spectral diagnostics.",
                "Overlapping windows are not independent observations.",
                "Harmonic selection and physical cause are not established.",
            ],
        }

    def export(self, path: str | Path) -> Path:
        return _export(path, {"schema": "kinecttrace_pulsetrace_examination_v1", **self.details})


@dataclass(frozen=True)
class PulseComparison:
    sessions: tuple[PulseSession, ...]
    status: str = "EXAMINED_NOT_GOVERNOR_PUBLISHED"


    metrics: tuple[str, ...] | None = None
    reference: str = "vibeat"
    frame_reports: Mapping | None = None

    @property
    def metric_results(self) -> dict:
        """Evidence-backed comparison metrics; no new BPM estimation."""
        if self.metrics is None:
            return {}

        output = {"reference": self.reference}

        if "bpm_accuracy" in self.metrics:
            rows = []
            for session in self.sessions:
                details = session.details
                m = details["measurements"]
                available = (
                    details["examiner_finding"]["status"] == "MEASURED"
                    and "mean_absolute_difference_bpm" in m
                )
                rows.append({
                    "recording": session.recording.name,
                    "status": "MEASURED" if available else "UNAVAILABLE",
                    "paired_windows": m.get("paired_windows", 0),
                    "mean_absolute_difference_bpm":
                        m.get("mean_absolute_difference_bpm") if available else None,
                    "maximum_absolute_difference_bpm":
                        m.get("maximum_absolute_difference_bpm") if available else None,
                    "worst_paired_window":
                        m.get("worst_paired_window") if available else None,
                    "sources": details["sources"],
                    "limitations": details["limitations"],
                })
            output["bpm_accuracy"] = rows

        if "spectral_stability" in self.metrics:
            rows = []
            for session in self.sessions:
                transitions = []

                for finding in session.findings:
                    before = finding.get("spectrum_before")
                    after = finding.get("spectrum_after")

                    if not isinstance(before, dict) or not isinstance(after, dict):
                        continue
                    if before.get("status") != "CALCULATED" or after.get("status") != "CALCULATED":
                        continue

                    b = before.get("observed_peak_bpm")
                    a = after.get("observed_peak_bpm")

                    if not all(
                        isinstance(x, (int, float))
                        and not isinstance(x, bool)
                        and isfinite(x)
                        and x > 0
                        for x in (b, a)
                    ):
                        continue

                    transitions.append({
                        "region": finding.get("region"),
                        "method": finding.get("method"),
                        "observed_peak_before_bpm": b,
                        "observed_peak_after_bpm": a,
                        "observed_peak_shift_bpm": a - b,
                        "sample_count_before": before.get("sample_count"),
                        "sample_count_after": after.get("sample_count"),
                        "sample_span_before_s": before.get("sample_span_s"),
                        "sample_span_after_s": after.get("sample_span_s"),
                        "double_over_fundamental_before":
                            before.get("double_over_fundamental_power"),
                        "double_over_fundamental_after":
                            after.get("double_over_fundamental_power"),
                        "candidate_second_harmonic":
                            finding.get("candidate_second_harmonic"),
                        "reference_stable_across_transition":
                            finding.get("reference_stable_across_transition"),
                        "spectral_method_before": before.get("method"),
                        "spectral_method_after": after.get("method"),
                        "source_line_before":
                            (finding.get("before") or {}).get("source_line"),
                        "source_line_after":
                            (finding.get("after") or {}).get("source_line"),
                        "evidence": finding.get("evidence"),
                    })

                rows.append({
                    "recording": session.recording.name,
                    "status": (
                        "OBSERVED_TRANSITIONS_ONLY"
                        if transitions else "UNAVAILABLE"
                    ),
                    "total_frequency_transitions": session.transition_count,
                    "spectral_transitions_measured": len(transitions),
                    "transitions": transitions,
                    "sources": {
                        "optical_sha256": session.optical_sha256,
                        "comparison_sha256": session.comparison_sha256,
                    },
                    "limitations": [
                        "Transition-conditioned observations, not recording-wide stability.",
                        "Reference-derived frequency bins are not reference-blind.",
                        "Overlapping windows are not independent observations.",
                        "Harmonic switching and physiological cause are not established.",
                    ],
                })

            output["spectral_stability"] = rows


        if "frame_timing" in self.metrics:
            rows = []
            for session in self.sessions:
                recording = session.recording
                report = (
                    self.frame_reports.get(recording)
                    if self.frame_reports is not None else None
                )

                row = {
                    "recording": recording.name,
                    "status": "UNAVAILABLE",
                    "reason": "No verified FrameTrace report supplied",
                    "measurements": None,
                }

                if report is not None:
                    if not isinstance(report, Mapping):
                        raise PulseTraceError("FrameTrace report must be a mapping")

                    if report.get("recording") != recording.name:
                        raise PulseTraceError(
                            f"FrameTrace recording mismatch: {recording}"
                        )

                    index = recording / "kinect/rgb_evidence/frames.ndjson"
                    expected = report.get("source_frame_index_sha256")

                    if not isinstance(expected, str) or len(expected) != 64:
                        raise PulseTraceError(
                            f"Missing FrameTrace source SHA-256: {recording}"
                        )

                    if not index.is_file():
                        raise PulseTraceError(
                            f"Original FrameTrace index unavailable: {index}"
                        )

                    actual = governor_digest(index)["sha256"]
                    if actual != expected:
                        raise PulseTraceError(
                            f"FrameTrace source SHA-256 mismatch: {recording}"
                        )

                    fields = (
                        "rgb_frames_archived",
                        "color_sequence_gap_count",
                        "color_sequence_ids_skipped",
                        "host_interarrival_ms_max",
                    )
                    values = {key: report.get(key) for key in fields}

                    if any(value is None for value in values.values()):
                        row["reason"] = "Incomplete FrameTrace measurements"
                    else:
                        if (
                            any(type(values[key]) is not int or values[key] < 0
                                for key in fields[:3])
                            or isinstance(values["host_interarrival_ms_max"], bool)
                            or not isinstance(
                                values["host_interarrival_ms_max"], (int, float)
                            )
                            or not isfinite(values["host_interarrival_ms_max"])
                            or values["host_interarrival_ms_max"] < 0
                        ):
                            raise PulseTraceError(
                                f"Invalid FrameTrace measurement: {recording}"
                            )

                        row.update({
                            "status": "MEASURED",
                            "reason": None,
                            "measurements": values,
                            "source_frame_index_sha256": actual,
                            "clock": "HOST_CAPTURE_RETURN_MONOTONIC",
                            "limitations": [
                                "Delivered-frame timing, not exposure timing.",
                                "Sequence gaps do not establish USB packet loss.",
                                "Frame timing does not establish BPM accuracy.",
                            ],
                        })

                rows.append(row)

            output["frame_timing"] = rows

        return output

    @property
    def summary(self) -> str:
        return "\n\n".join(session.summary for session in self.sessions)

    @property
    def details(self) -> dict:
        return {"recordings": [s.details for s in self.sessions],
                "limitations": ["Source windows may overlap; counts are not independent events.",
                                "Reference-conditioned transitions; BPM accuracy not established by counts."]}

    def export(self, path: str | Path) -> Path:
        return _export(path, {"schema": "kinecttrace_pulsetrace_comparison_v1", **self.details})



def _scored_green_evidence(comparison: Path, *, with_provenance: bool = False):
    """Return validated paired windows and a precise non-numeric coverage status.

    No field-name guessing: unknown historical schemas are not reinterpreted as
    missing sensor data. Only the established comparison contract is accepted.
    """
    observed: dict[int, tuple[float, float] | None] = {}
    candidates = 0
    matched = 0
    legacy_count = 0
    provenance: dict[int, dict] = {}
    try:
        for line_number, row in enumerate(governor_read_jsonl(comparison), 1):
            if row.get("event") != "comparison_candidate":
                continue
            candidates += 1
            if row.get("kinect_region") != "forehead" or row.get("method") != "baseline_green":
                continue
            matched += 1
            end = row.get("kinect_window_end_monotonic_ns")
            if isinstance(end, bool) or not isinstance(end, (int, float)) or not isfinite(end):
                continue
            key = int(end)
            if key in observed:
                raise PulseTraceError(f"Duplicate forehead comparison window: {comparison}:{line_number}")
            k = row.get("kinect_bpm_candidate")
            # Two explicit, documented formats; never infer a reference from an
            # arbitrary BPM-looking field or treat reception pairing as sync.
            legacy = ("vibeat_window_mean_bpm" not in row
                      and "vibeat_window_samples" not in row
                      and "vibeat_bpm_candidate" in row)
            if legacy:
                v = row.get("vibeat_bpm_candidate")
                eligible = (row.get("paired") is True and
                            row.get("timing_status") == "NEAREST_RECEPTION_NOT_LATENCY_CORRECTED")
            else:
                v = row.get("vibeat_window_mean_bpm")
                n = row.get("vibeat_window_samples")
                eligible = (isinstance(n, (int, float)) and not isinstance(n, bool)
                            and isfinite(n) and n > 0)
            valid = (eligible and all(isinstance(x, (int, float)) and not isinstance(x, bool)
                                      and isfinite(x) and x > 0 for x in (k, v)))
            observed[key] = ((float(k), float(v)) if valid else None)
            if valid:
                provenance[key] = {"source_line": line_number,
                                   "kinect_window_end_monotonic_ns": key,
                                   "kinect_bpm": float(k), "reference_bpm": float(v)}
            if valid and legacy:
                legacy_count += 1
    except (EvidenceContractError, OSError, UnicodeError) as exc:
        raise PulseTraceError(
            f"Cannot read comparison evidence: {comparison}: {exc}"
        ) from exc
    paired = [pair for pair in observed.values() if pair is not None]
    if paired:
        coverage = ("Legacy reception-time pairing; not latency-corrected."
                    if legacy_count else "Validated paired measurements present.")
        return (paired, coverage, list(provenance.values())) if with_provenance else (paired, coverage)
    if candidates == 0:
        reason = "No supported comparison_candidate records; recording schema may differ."
    elif matched == 0:
        reason = "No compatible forehead paired windows; recording schema or region coverage differs."
    else:
        reason = "Forehead comparison records exist, but no valid paired BPM measurements are available."
    return (paired, reason, []) if with_provenance else (paired, reason)


def _scored_green_windows(comparison: Path) -> list[tuple[float, float]]:
    """Compatibility with existing private caller; use validated contract only."""
    return _scored_green_evidence(comparison)[0]


def _export(path: str | Path, content: dict) -> Path:
    target = Path(path).expanduser().absolute()
    # No source overwrite: derived JSON only, exclusive creation, source filenames never accepted.
    if target.suffix.lower() != ".json":
        raise PulseTraceError("Report output must have a .json extension")
    if target.parent.exists() and not target.parent.is_dir():
        raise PulseTraceError("Report parent must be a directory")
    with target.open("x", encoding="utf-8") as fp:
        json.dump(content, fp, indent=2, allow_nan=False)
        fp.write("\n")
    return target


def _digest(path: Path) -> str:
    return governor_digest(path)["sha256"]


def _detect(optical: Path, comparison: Path) -> dict:
    from ._pulse_detector import detect_frequency_switches
    return detect_frequency_switches(optical, comparison)


def _resolve(recording: str | Path) -> tuple[Path, Path, Path]:
    try:
        root = Path(recording).expanduser().resolve(strict=True)
    except (OSError, ValueError, TypeError) as exc:
        raise PulseTraceError(f"Cannot resolve preserved recording: {recording}") from exc
    if not root.is_dir():
        raise PulseTraceError(f"Recording must be a directory: {root}")
    optical = sorted((root / "kinect").glob("heart_rgb_*.jsonl"))
    if len(optical) != 1:
        raise PulseTraceError(f"Expected exactly one preserved Kinect optical log in {root / 'kinect'}, found {len(optical)}")
    reference = root / "comparison_candidates.jsonl"
    if not reference.is_file():
        raise PulseTraceError(f"Missing independent comparison evidence: {reference}")
    return root, optical[0].resolve(strict=True), reference.resolve(strict=True)


def _check_existing_review(root: Path, optical_sha: str, comparison_sha: str) -> None:
    path = root / "kinecttrace_pulsetrace_v2" / "frequency_review.json"
    if not path.exists():
        return
    try:
        review = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PulseTraceError(f"Invalid existing frequency review: {path}") from exc
    if not isinstance(review, dict) or (review.get("source_kinect_sha256") != optical_sha
                                         or review.get("source_comparison_sha256") != comparison_sha):
        raise PulseTraceError(f"Existing frequency review disagrees with source SHA-256: {path}")


def _examine(recording: str | Path) -> PulseSession:
    root, optical, reference = _resolve(recording)
    optical_sha, comparison_sha = _digest(optical), _digest(reference)
    _check_existing_review(root, optical_sha, comparison_sha)
    result = _detect(optical, reference)
    if not isinstance(result, dict) or not isinstance(result.get("findings"), list):
        raise PulseTraceError(f"Invalid PulseTrace result contract: {root}")
    if (result.get("source_kinect_sha256") != optical_sha
            or result.get("source_comparison_sha256") != comparison_sha):
        raise PulseTraceError(f"PulseTrace source SHA-256 disagreement: {root}")
    findings = result["findings"]
    if not all(isinstance(item, dict) for item in findings):
        raise PulseTraceError(f"Invalid PulseTrace finding type: {root}")
    counts = Counter(f"{f.get('region')}/{f.get('method')}" for f in findings)
    return PulseSession(recording=root, optical_sha256=optical_sha,
                        comparison_sha256=comparison_sha, transition_count=len(findings),
                        forehead_green_transitions=counts.get("forehead/baseline_green", 0),
                        by_region_method=dict(sorted(counts.items())), findings=tuple(findings))


class PulseTrace:
    """Public API for preserved-evidence pulse examinations and comparisons."""

    @staticmethod
    def examine(recording: str | Path) -> PulseSession:
        return _examine(recording)

    @staticmethod
    def compare(
        recordings: Iterable[str | Path],
        *,
        metrics: Iterable[str] | None = None,
        reference: str = "vibeat",
        frame_reports: Mapping | None = None,
    ) -> PulseComparison:
        if reference != "vibeat":
            raise PulseTraceError(f"Unsupported reference: {reference}")
        if isinstance(metrics, str):
            raise PulseTraceError("metrics must be an iterable of metric names")
        selected = None if metrics is None else tuple(metrics)
        supported = {"bpm_accuracy", "spectral_stability", "frame_timing"}
        if selected is not None and (
            len(selected) != len(set(selected))
            or any(metric not in supported for metric in selected)
        ):
            raise PulseTraceError(f"Supported metrics: {sorted(supported)}")
        if isinstance(recordings, (str, Path)):
            raise TypeError("recordings must be an iterable of recording directories")
        paths = list(recordings)
        if not paths:
            raise PulseTraceError("At least one preserved recording is required")
        sessions = []
        seen = set()
        for recording in paths:
            session = _examine(recording)
            if session.recording in seen:
                raise PulseTraceError(f"Duplicate recording: {session.recording}")
            seen.add(session.recording)
            sessions.append(session)
        return PulseComparison(tuple(sessions), metrics=selected, reference=reference, frame_reports=frame_reports)
