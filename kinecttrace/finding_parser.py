"""Evidence-aware PulseTrace findings. No diagnosis, clinical criteria, or I/O.

Structured numeric findings distinguish *what* was compared, source coverage,
precision, and evidence; the public examiner summary remains intentionally short.
"""
from __future__ import annotations
from dataclasses import dataclass
from math import isfinite
from typing import Iterable


def _valid(v, label):
    if isinstance(v, bool) or not isinstance(v, (float, int)) or not isfinite(v) or v < 0:
        raise ValueError(f"Invalid {label}: expected finite nonnegative BPM")
    return float(v)


@dataclass(frozen=True)
class ParsedFinding:
    kind: str
    summary: str
    measurement: dict
    support: dict
    limitation: str

    def as_dict(self):
        return {"kind": self.kind, "summary": self.summary,
                "measurement": dict(self.measurement), "support": dict(self.support),
                "limitation": self.limitation}


def parse_transition(kinect_range: tuple[float,float],
                     reference_range: tuple[float,float], *,
                     source_lines: tuple[int | None,int | None] = (None,None)) -> ParsedFinding:
    """Compare *one* transition's two paired observations, not full-run ranges."""
    if len(kinect_range) != 2 or len(reference_range) != 2:
        raise ValueError("Two values per instrument required")
    kl, kh = (_valid(v, "Kinect value") for v in kinect_range)
    vl, vh = (_valid(v, "reference value") for v in reference_range)
    if min(kl, vl) <= 0 or kl > kh or vl > vh:
        raise ValueError("Invalid ordered BPM range")
    a, b = kh-kl, vh-vl
    diff = a-b
    rounded = round(abs(diff), 1)
    if rounded == 0:
        msg = "Finding: Both instruments showed the same BPM variation at displayed precision."
        kind = "equal_variation_at_display_precision"
    else:
        kind = "larger_kinect_variation" if diff > 0 else "smaller_kinect_variation"
        msg = (f"Finding: Kinect v2 varied by {rounded:.1f} BPM "
               f"{'more' if diff > 0 else 'less'} than the Vibeat S5W reference.")
    if len(source_lines)!=2 or any(x is not None and (not isinstance(x,int) or isinstance(x,bool) or x < 1) for x in source_lines):
        raise ValueError("Invalid source line reference")
    return ParsedFinding(kind,msg,{"kinect_variation_bpm":a,"reference_variation_bpm":b,
                               "variation_difference_bpm":diff},
                         {"scope":"single_transition","paired_observations":2,
                          "comparison_lines":list(source_lines)},
                         "Two-point transition range is not the recording-wide BPM range.")


def parse_paired_windows(pairs: Iterable[tuple[float,float]]) -> ParsedFinding:
    """Compute the paired-window metrics once, preserving actual sample coverage."""
    rows = list(pairs)
    if not rows:
        return ParsedFinding("insufficient_evidence", "Finding: Paired reference measurements unavailable.",
                             {}, {"scope":"paired_windows", "paired_observations":0},
                             "No valid paired measurements.")
    values = []
    for i, item in enumerate(rows):
        if len(item) != 2:
            raise ValueError(f"Pair {i} must contain two BPM values")
        k,v = (_valid(x, f"pair {i}") for x in item)
        if k == 0 or v == 0:
            raise ValueError(f"Nonpositive BPM in pair {i}")
        values.append((k,v))
    err = [k-v for k,v in values]
    n = len(err)
    mae = sum(abs(e) for e in err)/n
    bias = sum(err)/n
    max_abs_error = max(abs(e) for e in err)
    return ParsedFinding("paired_reference_difference",
                         (f"Finding: Mean absolute BPM difference from Vibeat S5W: {mae:.2f} BPM.\n"
                          f"         Maximum absolute BPM difference: {max_abs_error:.2f} BPM."),
                         {"mean_absolute_difference_bpm":mae, "mean_signed_difference_bpm":bias,
                          "maximum_absolute_difference_bpm":max_abs_error,
                          "kinect_low_bpm":min(k for k,_ in values),
                          "kinect_high_bpm":max(k for k,_ in values),
                          "reference_low_bpm":min(v for _,v in values),
                          "reference_high_bpm":max(v for _,v in values)},
                         {"scope":"paired_windows", "paired_observations":n},
                         "Overlapping windows are not independent physiological observations.")
