#!/usr/bin/env python3
"""Read-only forensic analysis of hip-knee dynamics and pelvis motion."""
import csv
import hashlib
import json
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

BASE = Path("results/biomechanics/hip_pelvis_phase02/coordination_analysis")
OUT = BASE / "forensic_motion"


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1048576), b""):
            h.update(block)
    return h.hexdigest()


def column(rows, name):
    if name not in rows[0]:
        raise ValueError(f"Missing column: {name}")
    result = []
    for row in rows:
        try:
            result.append(float(row[name]))
        except (TypeError, ValueError):
            result.append(float("nan"))
    return np.asarray(result)


def correlation(a, b):
    valid = np.isfinite(a) & np.isfinite(b)
    x, y = a[valid], b[valid]
    if len(x) < 3 or np.std(x) == 0 or np.std(y) == 0:
        return {"n": int(len(x)), "r": None}
    return {"n": int(len(x)), "r": float(np.corrcoef(x, y)[0, 1])}


def median_filter(x, width):
    result = np.full(len(x), np.nan)
    radius = width // 2
    for i in range(len(x)):
        if not np.isfinite(x[i]):
            continue
        segment = x[max(0, i-radius):min(len(x), i+radius+1)]
        valid = segment[np.isfinite(segment)]
        if len(valid) >= max(2, width//2):
            result[i] = np.median(valid)
    return result


def derivative(x, t):
    result = np.full(len(x), np.nan)
    if len(x) < 3:
        return result
    valid = (
        np.isfinite(x[:-2])
        & np.isfinite(x[1:-1])
        & np.isfinite(x[2:])
        & ((t[2:] - t[:-2]) > 0)
    )
    d = np.full(len(x)-2, np.nan)
    d[valid] = (
        (x[2:][valid] - x[:-2][valid])
        / (t[2:][valid] - t[:-2][valid])
    )
    result[1:-1] = d
    return result


def inspect(view):
    source = BASE / f"{view}_coordination.csv"
    with source.open(newline="") as f:
        rows = list(csv.DictReader(f))

    if len(rows) < 3:
        raise ValueError(f"{view}: insufficient frames")

    index = column(rows, "pair_index")
    t = column(rows, "arrival_s")
    pelvis = column(rows, "pelvis_y_m")

    if not np.all(np.isfinite(index)) or not np.all(np.diff(index) == 1):
        raise ValueError(f"{view}: frame-index inconsistency")
    if not np.all(np.isfinite(t)) or not np.all(np.diff(t) > 0):
        raise ValueError(f"{view}: timestamp inconsistency")

    summary = {
        "frames": len(rows),
        "source_sha256": sha(source),
        "frame_interval_s": {
            "minimum": float(np.min(np.diff(t))),
            "median": float(np.median(np.diff(t))),
            "maximum": float(np.max(np.diff(t))),
        },
        "joints": {},
    }

    traces = {}

    for side in ("left", "right"):
        hip = column(rows, f"{side}_hip_deg")
        knee = column(rows, f"{side}_knee_deg")
        hip_v = column(rows, f"{side}_hip_deg_velocity")
        knee_v = column(rows, f"{side}_knee_deg_velocity")

        valid = np.isfinite(hip_v) & np.isfinite(knee_v)

        trimmed_hip = hip_v.copy()
        trimmed_knee = knee_v.copy()

        if valid.sum() >= 3:
            hip_limit = np.quantile(np.abs(hip_v[valid]), 0.99)
            knee_limit = np.quantile(np.abs(knee_v[valid]), 0.99)

            extreme = (
                (np.abs(hip_v) > hip_limit)
                | (np.abs(knee_v) > knee_limit)
            )
            trimmed_hip[extreme] = np.nan
            trimmed_knee[extreme] = np.nan

        smooth_hip = derivative(median_filter(hip, 5), t)
        smooth_knee = derivative(median_filter(knee, 5), t)
        mid = len(rows) // 2

        summary["joints"][side] = {
            "angle": correlation(hip, knee),
            "raw_velocity": correlation(hip_v, knee_v),
            "velocity_first_half": correlation(hip_v[:mid], knee_v[:mid]),
            "velocity_second_half": correlation(hip_v[mid:], knee_v[mid:]),
            "velocity_99pct_trimmed": correlation(
                trimmed_hip, trimmed_knee
            ),
            "five_frame_median_velocity": correlation(
                smooth_hip, smooth_knee
            ),
        }

        traces[side] = (hip, knee, hip_v, knee_v)

    # Camera-frame Y motion, not gravity-calibrated squat labeling.
    smooth_y = median_filter(pelvis, 9)
    velocity_y = derivative(smooth_y, t)
    available = np.abs(velocity_y[np.isfinite(velocity_y)])

    threshold = float(np.quantile(available, 0.25)) if len(available) else None
    directions = np.full(len(t), "unavailable", dtype=object)

    if threshold is not None:
        directions[np.isfinite(velocity_y)] = "low_motion"
        directions[velocity_y > threshold] = "camera_Y_increasing"
        directions[velocity_y < -threshold] = "camera_Y_decreasing"

    segments = []
    start = 0
    for i in range(1, len(directions)+1):
        if i == len(directions) or directions[i] != directions[start]:
            segments.append({
                "direction": str(directions[start]),
                "first_frame": int(index[start]),
                "last_frame": int(index[i-1]),
                "duration_s": float(t[i-1]-t[start]),
            })
            start = i

    summary["pelvis_motion"] = {
        "camera_y_threshold_m_s": threshold,
        "frame_counts": {
            str(label): int(np.sum(directions == label))
            for label in np.unique(directions)
        },
        "segments": segments,
    }

    fig, axes = plt.subplots(3, 1, figsize=(12, 9), sharex=True)

    for side, (hip, knee, hip_v, knee_v) in traces.items():
        axes[0].plot(t, hip, label=f"{side} hip")
        axes[0].plot(t, knee, label=f"{side} knee", alpha=0.7)
        axes[1].plot(t, hip_v, label=f"{side} hip", alpha=0.7)
        axes[1].plot(t, knee_v, label=f"{side} knee", alpha=0.5)

    axes[0].set_ylabel("Angle (degrees)")
    axes[1].set_ylabel("Angular velocity (degrees/s)")

    axes[2].plot(t, pelvis, label="Original pelvis Y", alpha=0.4)
    axes[2].plot(t, smooth_y, label="9-frame median")
    axes[2].set_ylabel("Camera-Y displacement (m)")
    axes[2].set_xlabel("Time (s)")

    for axis in axes:
        axis.grid(alpha=0.2)
        axis.legend(fontsize=8, ncol=4)

    fig.suptitle(f"{view.upper()} — Hip/Knee Forensic Motion")
    fig.tight_layout()
    fig.savefig(OUT / f"{view}_forensic_motion.png", dpi=145)
    plt.close(fig)

    r = summary["joints"]["right"]
    print(
        f"{view.upper()}: frames={len(rows)} "
        f"right_velocity_raw={r['raw_velocity']['r']} "
        f"trimmed={r['velocity_99pct_trimmed']['r']} "
        f"smoothed={r['five_frame_median_velocity']['r']}",
        flush=True,
    )
    return summary


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    results = {
        view: inspect(view)
        for view in ("front", "right", "left")
    }
    report = {
        "status": "REAL_EVIDENCE_FORENSIC_ANALYSIS",
        "views": results,
        "limitations": [
            "Camera Y is not independently calibrated to gravity.",
            "Median filters are diagnostic sensitivity tests.",
            "No joint forces or torques were measured.",
        ],
    }
    target = OUT / "forensic_motion_report.json"
    target.write_text(json.dumps(report, indent=2) + "\n")
    print("REPORT:", target)


if __name__ == "__main__":
    main()
