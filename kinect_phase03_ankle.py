#!/usr/bin/env python3
"""Phase 03: calibrated ankle/shank measurements from preserved Kinect data."""
import csv
import hashlib
import json
import math
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from kinect_hip_pelvis_phase02 import read_native, xyz

ROOT = Path(__file__).resolve().parent
BASE = ROOT / "results/biomechanics"
OUT = BASE / "ankle_foot_phase03"


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(4 << 20), b""):
            h.update(block)
    return h.hexdigest()


def source(view):
    if view == "left":
        folder = BASE / "hip_pelvis_phase02/left_recovery"
        path = folder / "native_xyz.csv"
        report = json.loads((folder / "report_3d.json").read_text())
        expected = report["native_xyz_csv_sha256"]
    else:
        path = BASE / f"knee_{view}_voice/3d/native_xyz.csv"
        manifest = ROOT / "results/research_baseline_001/SHA256SUMS.txt"
        rel = path.relative_to(ROOT).as_posix()
        hashes = [
            line.split("  ", 1)[0]
            for line in manifest.read_text().splitlines()
            if line.endswith("  " + rel)
        ]
        if len(hashes) != 1:
            raise RuntimeError(f"{view}: frozen manifest entry invalid")
        expected = hashes[0]

    if sha(path) != expected:
        raise RuntimeError(f"{view}: source SHA256 FAILED")
    return path


def geometry(knee, ankle):
    if knee is None or ankle is None:
        return None, None
    delta = [a - k for a, k in zip(ankle, knee)]
    length = math.sqrt(sum(v*v for v in delta))
    if length <= 0:
        return None, None
    angle = math.degrees(math.acos(
        min(1.0, abs(delta[1]) / length)
    ))
    return length, angle


def stats(rows, key):
    v = [r[key] for r in rows if r[key] is not None]
    return {
        "valid": len(v),
        "min": min(v) if v else None,
        "max": max(v) if v else None,
        "mean": sum(v)/len(v) if v else None,
    }


def process(view):
    path = source(view)
    groups, times = read_native(path)

    if not groups:
        raise RuntimeError(f"{view}: no 3D frames")

    rows = []

    for i in sorted(groups):
        joints = {
            f"{side}_{joint}": xyz(groups[i].get(f"{side}_{joint}"))
            for side in ("left", "right")
            for joint in ("knee", "ankle")
        }

        row = {"pair_index": i, "arrival_s": times[i]}

        for side in ("left", "right"):
            ankle = joints[f"{side}_ankle"]
            knee = joints[f"{side}_knee"]

            for j, axis in enumerate("xyz"):
                row[f"{side}_ankle_{axis}_m"] = (
                    ankle[j] if ankle is not None else None
                )

            length, inclination = geometry(knee, ankle)
            row[f"{side}_shank_length_m"] = length
            row[f"{side}_shank_camera_y_inclination_deg"] = inclination

        left = joints["left_ankle"]
        right = joints["right_ankle"]

        row["interankle_distance_m"] = (
            math.dist(left, right)
            if left is not None and right is not None else None
        )

        rows.append(row)

    # Continuous timestamps and explicit missing-data propagation.
    for n, row in enumerate(rows):
        previous = rows[n-1] if n else None
        dt = (
            row["arrival_s"] - previous["arrival_s"]
            if previous else None
        )
        if previous and (dt is None or dt <= 0):
            raise RuntimeError(f"{view}: nonmonotonic timestamps")

        for side in ("left", "right"):
            for field in (
                "ankle_x_m", "ankle_y_m", "ankle_z_m",
                "shank_camera_y_inclination_deg"
            ):
                key = f"{side}_{field}"
                a = row[key]
                b = previous[key] if previous else None
                row[key + "_velocity"] = (
                    (a-b)/dt
                    if a is not None and b is not None and dt > 0
                    else None
                )

    folder = OUT / view
    folder.mkdir(parents=True, exist_ok=True)

    csv_path = folder / "ankle_shank_trajectory.csv"
    with csv_path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows({
            k: "" if v is None else v for k, v in row.items()
        } for row in rows)

    t = [r["arrival_s"] for r in rows]
    fig, axes = plt.subplots(3, 1, figsize=(12, 9), sharex=True)

    for side in ("left", "right"):
        for ax, field in (
            (axes[0], "ankle_y_m"),
            (axes[1], "shank_camera_y_inclination_deg")
        ):
            ax.plot(t, [r[f"{side}_{field}"] for r in rows],
                    label=side)

    axes[2].plot(
        t, [r["interankle_distance_m"] for r in rows],
        label="Ankle separation"
    )

    for ax, title in zip(axes, (
        "Camera-Y ankle position (m)",
        "Shank inclination relative to camera Y (degrees)",
        "3D ankle separation (m)"
    )):
        ax.set_ylabel(title)
        ax.legend()
        ax.grid(alpha=0.2)

    axes[2].set_xlabel("Recording time (s)")
    fig.suptitle(f"{view.upper()} — Continuous Ankle/Shank Kinematics")
    fig.tight_layout()

    plot = folder / "ankle_shank_motion.png"
    fig.savefig(plot, dpi=150)
    plt.close(fig)

    metrics = [
        "interankle_distance_m",
        *[
            f"{side}_{field}"
            for side in ("left", "right")
            for field in (
                "ankle_y_m",
                "shank_length_m",
                "shank_camera_y_inclination_deg"
            )
        ]
    ]

    result = {
        "frames": len(rows),
        "source": str(path.relative_to(ROOT)),
        "source_sha256": sha(path),
        "trajectory_sha256": sha(csv_path),
        "plot_sha256": sha(plot),
        "metrics": {key: stats(rows, key) for key in metrics}
    }

    print(
        f"{view.upper()}: frames={len(rows)} "
        f"ankle L/R="
        f"{stats(rows,'left_ankle_y_m')['valid']}/"
        f"{stats(rows,'right_ankle_y_m')['valid']} "
        f"bilateral={stats(rows,'interankle_distance_m')['valid']}",
        flush=True
    )
    return result


def main():
    import sys

    if "--self-test" in sys.argv:
        assert geometry((0,0,2), (0,1,2)) == (1.0, 0.0)
        a, b = geometry((0,0,2), (1,1,2))
        assert math.isclose(a, math.sqrt(2))
        assert math.isclose(b, 45)
        assert geometry(None, (0,1,2)) == (None, None)
        print("SELF-TEST PASS")
        return

    results = {
        view: process(view)
        for view in ("front", "right", "left")
    }

    report = OUT / "phase03_ankle_report.json"
    report.write_text(json.dumps({
        "phase": "03_ANKLE_SHANK",
        "source_baseline": "5617ad0",
        "views": results,
        "conventions": {
            "coordinates": "Kinect XYZ meters, camera Y downward",
            "shank_angle": "Unsigned angle to camera Y, not gravity",
            "ankle_separation": "3D distance, not validated stance width"
        },
        "limitations": [
            "Foot orientation and dorsiflexion are not measured",
            "Joint centers are not independently validated",
            "Frame derivatives are unfiltered"
        ]
    }, indent=2) + "\n")

    print("REPORT:", report)


if __name__ == "__main__":
    main()
