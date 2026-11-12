#!/usr/bin/env python3
"""Verified 3D pelvis trajectories and native color point-cloud figures."""
import csv
import hashlib
import json
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path.cwd()
BASE = ROOT / "results/biomechanics/hip_pelvis_phase02"
OUT = BASE / "3d_results"

DT = np.dtype([
    ("x", "<f4"), ("y", "<f4"), ("z", "<f4"),
    ("r", "u1"), ("g", "u1"), ("b", "u1")
])

def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(4194304), b""):
            h.update(block)
    return h.hexdigest()

def read_ply(path):
    with path.open("rb") as f:
        header = []
        for _ in range(64):
            line = f.readline().decode("ascii").strip()
            header.append(line)
            if line == "end_header":
                break
        else:
            raise ValueError(f"Incomplete PLY header: {path}")

        if header[:2] != ["ply", "format binary_little_endian 1.0"]:
            raise ValueError(f"Unsupported PLY encoding: {path}")

        count = int(next(
            x.split()[2] for x in header
            if x.startswith("element vertex ")
        ))

        expected = [
            "property float x", "property float y",
            "property float z", "property uchar red",
            "property uchar green", "property uchar blue"
        ]
        if not all(x in header for x in expected):
            raise ValueError(f"Unexpected PLY schema: {path}")

        points = np.fromfile(f, dtype=DT, count=count)
        if len(points) != count:
            raise ValueError(f"Truncated PLY: {path}")
        return points

def xyz(row, prefix):
    try:
        point = np.array([
            float(row[f"{prefix}_{axis}_m"])
            for axis in "xyz"
        ])
        return point if np.isfinite(point).all() else None
    except (KeyError, ValueError, TypeError):
        return None

def set_axes(ax, points):
    low = np.nanmin(points, axis=0)
    high = np.nanmax(points, axis=0)
    center = (low + high) / 2
    radius = max(float(np.max(high - low)), 0.25) * 0.55

    ax.set_xlim(center[0] - radius, center[0] + radius)
    ax.set_ylim(center[1] + radius, center[1] - radius)
    ax.set_zlim(center[2] - radius, center[2] + radius)
    ax.set_box_aspect((1, 1, 1))
    ax.set_xlabel("Camera X (m)")
    ax.set_ylabel("Camera Y (m)")
    ax.set_zlabel("Depth Z (m)")

def process(view):
    folder = BASE / view
    trajectory = folder / "hip_3d_trajectory.csv"
    report = json.loads(
        (folder / "hip_3d_report.json").read_text()
    )

    if sha(trajectory) != report["trajectory_sha256"]:
        raise RuntimeError(f"{view}: trajectory SHA-256 FAILED")

    with trajectory.open(newline="") as f:
        rows = {
            int(row["pair_index"]): row
            for row in csv.DictReader(f)
        }

    if len(rows) != report["paired_frames"]:
        raise RuntimeError(f"{view}: frame count mismatch")

    clouds = report["point_clouds"]

    # Verify all original point clouds before creating figures.
    for cloud in clouds:
        path = ROOT / cloud["original_point_cloud"]
        if sha(path) != cloud["original_point_cloud_sha256"]:
            raise RuntimeError(f"Cloud SHA-256 FAILED: {path}")
        if cloud["pair_index"] not in rows:
            raise RuntimeError(f"Missing cloud frame: {path}")

    destination = OUT / view
    destination.mkdir(parents=True, exist_ok=True)

    # Continuous measured 3D trajectories.
    fig = plt.figure(figsize=(10, 8))
    ax = fig.add_subplot(projection="3d")

    for key, label, color in [
        ("left_hip", "Left hip", "red"),
        ("right_hip", "Right hip", "blue"),
        ("pelvis_mid", "Pelvis midpoint", "orange")
    ]:
        points = np.array([
            p for row in rows.values()
            if (p := xyz(row, key)) is not None
        ])
        if len(points):
            ax.plot(
                points[:, 0], points[:, 1], points[:, 2],
                color=color, linewidth=1, label=label
            )

    pelvis = np.array([
        p for row in rows.values()
        if (p := xyz(row, "pelvis_mid")) is not None
    ])
    if not len(pelvis):
        raise RuntimeError(f"{view}: no valid pelvis coordinates")

    set_axes(ax, pelvis)
    ax.legend()
    ax.set_title(f"{view.upper()} — 3D Hip/Pelvis Trajectories")
    fig.tight_layout()
    fig.savefig(destination / "pelvis_3d_trajectory.png", dpi=150)
    plt.close(fig)

    verified = []

    # Render every existing native RGB-D point cloud.
    for cloud in clouds:
        index = int(cloud["pair_index"])
        source = ROOT / cloud["original_point_cloud"]

        data = read_ply(source)
        if not len(data):
            raise RuntimeError(f"Empty point cloud: {source}")

        # Display sampling only; full native PLY remains unchanged.
        sample = data[::max(1, len(data) // 16000)]

        points = np.column_stack([
            sample[c] for c in "xyz"
        ])
        colors = np.column_stack([
            sample[c] for c in "rgb"
        ]) / 255.0

        valid = (
            np.isfinite(points).all(axis=1)
            & (points[:, 2] > 0)
        )
        points = points[valid]
        colors = colors[valid]

        if not len(points):
            raise RuntimeError(f"No valid points: {source}")

        fig = plt.figure(figsize=(10, 8))
        ax = fig.add_subplot(projection="3d")

        ax.scatter(
            points[:, 0], points[:, 1], points[:, 2],
            c=colors, s=0.35, alpha=0.75,
            rasterized=True
        )

        landmarks = []
        for key, label, color in [
            ("left_hip", "Left hip", "red"),
            ("right_hip", "Right hip", "dodgerblue"),
            ("pelvis_mid", "Pelvis", "gold")
        ]:
            p = xyz(rows[index], key)
            if p is not None:
                ax.scatter(
                    *p, color=color, s=120,
                    edgecolors="black",
                    depthshade=False, label=label
                )
                landmarks.append(p)

        set_axes(
            ax,
            np.vstack([points, np.array(landmarks)])
            if landmarks else points
        )

        ax.set_title(
            f"{view.upper()} — Registered 3D Cloud, Frame {index}"
        )
        if landmarks:
            ax.legend()

        fig.tight_layout()
        output = destination / f"hip_cloud_pair_{index:04d}.png"
        fig.savefig(output, dpi=150)
        plt.close(fig)

        verified.append({
            "frame": index,
            "original_ply": str(source.relative_to(ROOT)),
            "original_sha256": cloud["original_point_cloud_sha256"],
            "original_vertices": len(data),
            "figure": str(output.relative_to(ROOT))
        })

    print(
        f"{view.upper()}: frames={len(rows)} "
        f"clouds={len(verified)} "
        f"3D_figures={len(verified) + 1}",
        flush=True
    )

    return {
        "frames": len(rows),
        "hip_trajectory_sha256": report["trajectory_sha256"],
        "point_clouds": verified,
        "trajectory_figure": str(
            (destination / "pelvis_3d_trajectory.png").relative_to(ROOT)
        )
    }

def main():
    results = {
        view: process(view)
        for view in ("front", "right", "left")
    }

    report = OUT / "3d_evidence_index.json"
    report.write_text(json.dumps({
        "phase": "02_HIP_PELVIS",
        "source_baseline": "5617ad0",
        "original_evidence_modified": False,
        "views": results
    }, indent=2) + "\n")

    print("\n=== 3D HIP/PELVIS EVIDENCE COMPLETE ===")
    print("RESULTS:", OUT)
    print("REPORT:", report)

if __name__ == "__main__":
    main()
