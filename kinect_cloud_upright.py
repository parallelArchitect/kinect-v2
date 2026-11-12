#!/usr/bin/env python3
"""Read-only Kinect PLY exporter with upright geometry and separate landmarks."""
import csv
import hashlib
import json
from pathlib import Path

import numpy as np

ROOT = Path.cwd()
BASE = ROOT / "results/biomechanics/hip_pelvis_phase02"
INDEX = BASE / "3d_results/hip_region_examiner/hip_region_index.json"
OUT = BASE / "3d_results/upright_examiner"

DT = np.dtype([
    ("x", "<f4"), ("y", "<f4"), ("z", "<f4"),
    ("r", "u1"), ("g", "u1"), ("b", "u1")
])

HEADER_PROPERTIES = [
    "property float x",
    "property float y",
    "property float z",
    "property uchar red",
    "property uchar green",
    "property uchar blue",
]


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(4 << 20), b""):
            h.update(block)
    return h.hexdigest()


def verified(path, expected):
    if not path.is_file() or digest(path) != expected:
        raise RuntimeError(f"SHA256 FAILURE: {path}")


def read_ply(path):
    with path.open("rb") as f:
        lines = []
        for _ in range(100):
            raw = f.readline()
            if not raw:
                raise RuntimeError(f"Invalid PLY header: {path}")
            value = raw.decode("ascii").strip()
            lines.append(value)
            if value == "end_header":
                break
        else:
            raise RuntimeError("PLY header too long")

        if lines[:2] != ["ply", "format binary_little_endian 1.0"]:
            raise RuntimeError(f"Unsupported format: {path}")

        if [s for s in lines if s.startswith("property ")] != HEADER_PROPERTIES:
            raise RuntimeError(f"Unsupported vertex schema: {path}")

        count = int(next(
            s.split()[2] for s in lines
            if s.startswith("element vertex ")
        ))

        data = np.fromfile(f, dtype=DT, count=count)
        if len(data) != count or f.read(1):
            raise RuntimeError(f"PLY length mismatch: {path}")

    return data


def write_ply(path, points):
    path.parent.mkdir(parents=True, exist_ok=True)
    header = (
        "ply\nformat binary_little_endian 1.0\n"
        f"element vertex {len(points)}\n"
        + "\n".join(HEADER_PROPERTIES)
        + "\nend_header\n"
    )

    temp = path.with_suffix(".tmp")
    with temp.open("wb") as f:
        f.write(header.encode("ascii"))
        points.tofile(f)
    temp.replace(path)


def rotate(points):
    result = points.copy()

    # Kinect X-right, Y-down, Z-depth
    # Display X-right, Y-depth, Z-up
    result["x"] = points["x"]
    result["y"] = points["z"]
    result["z"] = -points["y"]

    return result


def landmark(row, prefix):
    try:
        p = np.array([
            float(row[f"{prefix}_{axis}_m"])
            for axis in "xyz"
        ])
        return p if np.isfinite(p).all() else None
    except (KeyError, TypeError, ValueError):
        return None


def marker_cloud(row):
    # Separate derived annotation layer, never source geometry.
    specs = (
        ("left_hip", (255, 30, 30)),
        ("right_hip", (20, 110, 255)),
        ("pelvis_mid", (255, 200, 0)),
    )

    points = []
    labels = []

    # Deterministic spherical display markers, radius 15 mm.
    phi = np.linspace(0, np.pi, 13)
    theta = np.linspace(0, 2*np.pi, 25, endpoint=False)
    sphere = np.array([
        [
            .015*np.sin(a)*np.cos(b),
            .015*np.sin(a)*np.sin(b),
            .015*np.cos(a)
        ]
        for a in phi for b in theta
    ])

    for name, rgb in specs:
        center = landmark(row, name)
        if center is None:
            continue

        display_center = np.array([
            center[0], center[2], -center[1]
        ])

        shell = sphere + display_center
        layer = np.zeros(len(shell), dtype=DT)

        for j, axis in enumerate("xyz"):
            layer[axis] = shell[:, j]

        for axis, value in zip("rgb", rgb):
            layer[axis] = value

        points.append(layer)
        labels.append({
            "name": name,
            "source_xyz_m": center.tolist(),
            "display_xyz_m": display_center.tolist(),
            "marker_radius_m": 0.015,
        })

    if not points:
        return np.zeros(0, dtype=DT), labels

    return np.concatenate(points), labels


def main():
    index = json.loads(INDEX.read_text())
    results = {}

    # Verify all inputs before writing outputs.
    prepared = []

    for view in ("front", "right", "left"):
        folder = BASE / view
        report = json.loads(
            (folder / "hip_3d_report.json").read_text()
        )
        trajectory = folder / "hip_3d_trajectory.csv"
        verified(trajectory, report["trajectory_sha256"])

        with trajectory.open(newline="") as f:
            rows = {
                int(r["pair_index"]): r
                for r in csv.DictReader(f)
            }

        if len(rows) != report["paired_frames"]:
            raise RuntimeError(f"{view}: frame count mismatch")

        for record in index["views"][view]:
            src = ROOT / record["region_ply"]
            original = ROOT / record["source_ply"]
            verified(src, record["region_sha256"])
            verified(original, record["source_sha256"])

            frame = int(record["frame"])
            if frame not in rows:
                raise RuntimeError(f"{view}: missing frame {frame}")

            prepared.append((view, frame, src, record, rows[frame]))

    if len(prepared) != 18:
        raise RuntimeError(
            f"Expected 18 indexed cloud records, found {len(prepared)}"
        )

    for view, frame, src, record, row in prepared:
        source = read_ply(src)
        upright = rotate(source)

        # Rigid-transform verification: exact RGB and preserved distances.
        for channel in "rgb":
            if not np.array_equal(source[channel], upright[channel]):
                raise RuntimeError("RGB integrity failure")

        if not (
            np.array_equal(source["x"], upright["x"])
            and np.array_equal(source["z"], upright["y"])
            and np.array_equal(-source["y"], upright["z"])
        ):
            raise RuntimeError("Coordinate transform failure")

        markers, labels = marker_cloud(row)

        directory = OUT / view
        cloud_path = directory / f"frame_{frame:04d}_upright.ply"
        marker_path = directory / f"frame_{frame:04d}_landmarks.ply"

        write_ply(cloud_path, upright)
        write_ply(marker_path, markers)

        results.setdefault(view, []).append({
            "frame": frame,
            "source": record["region_ply"],
            "source_sha256": record["region_sha256"],
            "vertices": len(upright),
            "upright_ply": str(cloud_path.relative_to(ROOT)),
            "upright_sha256": digest(cloud_path),
            "landmarks_ply": str(marker_path.relative_to(ROOT)),
            "landmarks_sha256": digest(marker_path),
            "landmarks": labels
        })

        print(
            f"{view.upper()} frame={frame:04d} "
            f"points={len(upright)} "
            f"landmarks={len(labels)}",
            flush=True
        )

    OUT.mkdir(parents=True, exist_ok=True)
    report_path = OUT / "upright_evidence_index.json"

    report_path.write_text(json.dumps({
        "source_baseline_commit": "5617ad0",
        "transform": {
            "x_display": "x_kinect",
            "y_display": "z_kinect",
            "z_display": "-y_kinect",
            "units": "meters"
        },
        "landmarks_are_derived_annotations": True,
        "original_evidence_modified": False,
        "views": results
    }, indent=2) + "\n")

    print("\n=== UPRIGHT 3D EXAMINER COMPLETE ===")
    print("Clouds:", sum(map(len, results.values())))
    print("Source evidence: UNCHANGED")
    print("Index:", report_path)


if __name__ == "__main__":
    main()
