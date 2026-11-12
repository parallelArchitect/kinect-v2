#!/usr/bin/env python3
"""Continuous hip-knee kinematics from preserved Kinect evidence."""
import csv
import json
import math
import hashlib
from pathlib import Path

ROOT = Path.home() / "kinect_v2"
BASE = ROOT / "results/biomechanics"
PHASE = BASE / "hip_pelvis_phase02"
OUT = PHASE / "coordination_analysis"
VIEWS = ("front", "right", "left")
SIDES = ("left", "right")


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def numeric(value):
    try:
        x = float(value)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def read_csv(path):
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        rows = {}
        for row in reader:
            i = int(row["pair_index"])
            if i in rows:
                raise ValueError(f"Duplicate frame {i}: {path}")
            rows[i] = row
    return rows


def correlation(pairs):
    pairs = [(a, b) for a, b in pairs
             if a is not None and b is not None]
    n = len(pairs)
    if n < 3:
        return {"n": n, "r": None}

    a, b = zip(*pairs)
    ma, mb = sum(a) / n, sum(b) / n
    aa = sum((x - ma) ** 2 for x in a)
    bb = sum((x - mb) ** 2 for x in b)

    r = (sum((x - ma) * (y - mb) for x, y in pairs)
         / math.sqrt(aa * bb)) if aa > 0 and bb > 0 else None

    return {"n": n, "r": r}


def analyze(view):
    hp = PHASE / view / "hip_3d_trajectory.csv"
    hr = PHASE / view / "hip_3d_report.json"

    kp = (PHASE / "left_recovery" / "knee_3d_trajectory.csv"
          if view == "left"
          else BASE / f"knee_{view}_voice/3d/knee_3d_trajectory.csv")

    kr = (PHASE / "left_recovery" / "report_3d.json"
          if view == "left"
          else BASE / f"knee_{view}_voice/3d/report_3d.json")

    hip_report = json.loads(hr.read_text())
    knee_report = json.loads(kr.read_text())

    if sha(hp) != hip_report["trajectory_sha256"]:
        raise ValueError(f"{view}: hip SHA-256 mismatch")

    if view == "left":
        xyz = PHASE / "left_recovery/native_xyz.csv"
        if sha(xyz) != knee_report["native_xyz_csv_sha256"]:
            raise ValueError("Left recovered XYZ SHA-256 mismatch")
    else:
        manifest = ROOT / "results/research_baseline_001/SHA256SUMS.txt"
        rel = kp.relative_to(ROOT).as_posix()
        expected = [
            line.split("  ", 1)[0]
            for line in manifest.read_text().splitlines()
            if line.endswith("  " + rel)
        ]
        if len(expected) != 1 or sha(kp) != expected[0]:
            raise ValueError(f"{view}: frozen knee evidence mismatch")

    h, k = read_csv(hp), read_csv(kp)

    if set(h) != set(k):
        raise ValueError(f"{view}: hip/knee frame coverage mismatch")

    ids = sorted(h)
    if ids != list(range(len(ids))):
        raise ValueError(f"{view}: noncontiguous frame indices")

    if len(ids) != hip_report["paired_frames"]:
        raise ValueError(f"{view}: hip report count mismatch")

    if len(ids) != knee_report["total_paired_frames"]:
        raise ValueError(f"{view}: knee report count mismatch")

    rows = []
    for i in ids:
        t = numeric(h[i]["arrival_s"])
        kt = numeric(k[i]["arrival_s"])

        if t is None or kt is None or abs(t - kt) > 1e-6:
            raise ValueError(f"{view}: timestamp mismatch frame {i}")

        if rows and t <= rows[-1]["arrival_s"]:
            raise ValueError(f"{view}: nonmonotonic timestamps")

        row = {
            "pair_index": i,
            "arrival_s": t,
            "pelvis_y_m": numeric(
                h[i]["pelvis_mid_y_displacement_from_first_valid_m"]
            )
        }

        for side in SIDES:
            row[f"{side}_hip_deg"] = numeric(
                h[i][f"{side}_hip_flexion_proxy_deg"]
            )
            row[f"{side}_knee_deg"] = numeric(
                k[i][f"{side}_knee_flexion_3d_deg"]
            )

        rows.append(row)

    for i, row in enumerate(rows):
        previous = rows[i - 1] if i else None
        dt = row["arrival_s"] - previous["arrival_s"] if previous else None

        for key in (
            "pelvis_y_m",
            "left_hip_deg", "right_hip_deg",
            "left_knee_deg", "right_knee_deg"
        ):
            a = row[key]
            b = previous[key] if previous else None
            row[key + "_velocity"] = (
                (a - b) / dt
                if a is not None and b is not None and dt > 0
                else None
            )

    summary = {
        "frames": len(rows),
        "duration_s": rows[-1]["arrival_s"] - rows[0]["arrival_s"],
        "hip_source_sha256": sha(hp),
        "knee_source_sha256": sha(kp),
        "point_clouds": len(hip_report.get("point_clouds", [])),
        "hip_knee_correlations": {},
        "angular_velocity_correlations": {}
    }

    for side in SIDES:
        summary["hip_knee_correlations"][side] = correlation([
            (r[f"{side}_hip_deg"], r[f"{side}_knee_deg"])
            for r in rows
        ])
        summary["angular_velocity_correlations"][side] = correlation([
            (r[f"{side}_hip_deg_velocity"],
             r[f"{side}_knee_deg_velocity"])
            for r in rows
        ])

    OUT.mkdir(parents=True, exist_ok=True)
    target = OUT / f"{view}_coordination.csv"

    with target.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows({
            key: "" if value is None else value
            for key, value in row.items()
        } for row in rows)

    summary["output_sha256"] = sha(target)

    print(
        f"{view.upper()}: frames={len(rows)} "
        f"hip-knee correlation "
        f"L={summary['hip_knee_correlations']['left']['r']} "
        f"R={summary['hip_knee_correlations']['right']['r']}",
        flush=True
    )

    return summary


def main():
    # Verify all three inputs before publishing the combined report.
    results = {view: analyze(view) for view in VIEWS}

    report = {
        "analysis": "continuous_3d_hip_knee_coordination",
        "phase01_commit": "5617ad0",
        "status": "REAL_EVIDENCE_EXECUTED",
        "views": results,
        "limitations": [
            "Hip flexion is a reconstructed geometric proxy.",
            "Camera Y is not independently gravity calibrated.",
            "Velocity is a raw consecutive-frame derivative.",
            "Joint moments and forces are not measured."
        ]
    }

    path = OUT / "coordination_report.json"
    path.write_text(json.dumps(report, indent=2) + "\n")
    print("REPORT:", path)


if __name__ == "__main__":
    main()
