#!/usr/bin/env python3
"""Hip-centered RGB-D point-cloud examiner. Original evidence is read-only."""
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
OUT = BASE / "3d_results/hip_region_examiner"

DT = np.dtype([
    ("x", "<f4"), ("y", "<f4"), ("z", "<f4"),
    ("r", "u1"), ("g", "u1"), ("b", "u1")
])

# Visualization bounds in meters relative to the measured pelvis.
# These are display settings, NOT anatomical segmentation thresholds.
ROI = {
    "x": (-0.65, 0.65),
    "y": (-0.95, 1.10),
    "z": (-0.55, 0.55)
}


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def read_ply(path):
    with path.open("rb") as f:
        header = []
        for _ in range(100):
            line = f.readline().decode("ascii").strip()
            header.append(line)
            if line == "end_header":
                break
        else:
            raise ValueError(f"Invalid PLY header: {path}")

        if header[:2] != ["ply", "format binary_little_endian 1.0"]:
            raise ValueError(f"Unsupported PLY format: {path}")

        count = int(next(
            x.split()[2] for x in header
            if x.startswith("element vertex ")
        ))

        expected = [
            "property float x",
            "property float y",
            "property float z",
            "property uchar red",
            "property uchar green",
            "property uchar blue"
        ]

        start = header.index(next(
            x for x in header if x.startswith("element vertex ")
        ))

        if header[start + 1:start + 7] != expected:
            raise ValueError(f"Unexpected vertex schema: {path}")

        data = np.fromfile(f, dtype=DT, count=count)

        if len(data) != count:
            raise ValueError(f"Truncated point cloud: {path}")

        return data


def write_ply(path, data):
    header = (
        "ply\n"
        "format binary_little_endian 1.0\n"
        f"element vertex {len(data)}\n"
        "property float x\n"
        "property float y\n"
        "property float z\n"
        "property uchar red\n"
        "property uchar green\n"
        "property uchar blue\n"
        "end_header\n"
    )

    with path.open("wb") as f:
        f.write(header.encode("ascii"))
        data.tofile(f)


def get_xyz(row, prefix):
    try:
        p = np.array([
            float(row[f"{prefix}_{axis}_m"])
            for axis in "xyz"
        ])
        return p if np.isfinite(p).all() else None
    except (KeyError, ValueError, TypeError):
        return None


def render(view, index, cloud, pelvis, hips, output):
    x, y, z = (cloud[k].astype(np.float64) for k in "xyz")

    valid = np.isfinite(x) & np.isfinite(y) & np.isfinite(z)
    valid &= z > 0

    for axis, values in zip("xyz", (x, y, z)):
        lo, hi = ROI[axis]
        valid &= (
            (values >= pelvis["xyz".index(axis)] + lo)
            & (values <= pelvis["xyz".index(axis)] + hi)
        )

    cropped = cloud[valid]

    if not len(cropped):
        raise RuntimeError(
            f"{view} frame {index}: empty hip-centered region"
        )

    output.mkdir(parents=True, exist_ok=True)

    ply = output / f"hip_region_{index:04d}.ply"
    write_ply(ply, cropped)

    # Limit plotted points only. Exported PLY retains every cropped point.
    stride = max(1, len(cropped) // 40000)
    sample = cropped[::stride]

    coords = np.column_stack([
        sample[k] for k in "xyz"
    ])

    colors = np.column_stack([
        sample[k] for k in "rgb"
    ]).astype(float) / 255.0

    # Display enhancement only; no RGB evidence modification.
    colors = np.clip(colors ** 0.75, 0, 1)

    fig = plt.figure(figsize=(16, 12))

    fig.suptitle(
        f"{view.upper()} | FRAME {index} | "
        "HIP-CENTERED RGB-D EXAMINATION",
        fontsize=16,
        fontweight="bold"
    )

    configurations = [
        (1, "FRONT / CAMERA XY", 0, 1),
        (2, "SIDE / CAMERA ZY", 2, 1),
        (3, "TOP / CAMERA XZ", 0, 2)
    ]

    labels = ["Camera X (m)", "Camera Y (m)", "Depth Z (m)"]

    for position, title, a, b in configurations:
        ax = fig.add_subplot(2, 2, position)

        ax.scatter(
            coords[:, a],
            coords[:, b],
            c=colors,
            s=0.65,
            alpha=0.95,
            linewidths=0,
            rasterized=True
        )

        for name, point, color in hips:
            ax.scatter(
                point[a], point[b],
                s=95,
                c=color,
                edgecolors="black",
                linewidths=1.2,
                label=name,
                zorder=10
            )

        ax.set_title(title, fontweight="bold")
        ax.set_xlabel(labels[a])
        ax.set_ylabel(labels[b])
        ax.set_aspect("equal", adjustable="box")
        ax.grid(alpha=0.15)

        if b == 1:
            ax.invert_yaxis()

        ax.legend(loc="best", fontsize=8)

    ax = fig.add_subplot(2, 2, 4, projection="3d")

    ax.scatter(
        coords[:, 0],
        coords[:, 1],
        coords[:, 2],
        c=colors,
        s=0.4,
        alpha=0.8,
        linewidths=0,
        rasterized=True
    )

    for name, point, color in hips:
        ax.scatter(
            point[0], point[1], point[2],
            s=110,
            c=color,
            edgecolors="black",
            depthshade=False
        )

    ax.set_xlim(pelvis[0] + ROI["x"][0],
                pelvis[0] + ROI["x"][1])
    ax.set_ylim(pelvis[1] + ROI["y"][1],
                pelvis[1] + ROI["y"][0])
    ax.set_zlim(pelvis[2] + ROI["z"][0],
                pelvis[2] + ROI["z"][1])

    ax.set_xlabel("X (m)")
    ax.set_ylabel("Y (m)")
    ax.set_zlabel("Z (m)")
    ax.set_title("3D HIP REGION")
    ax.view_init(elev=17, azim=-65)

    fig.tight_layout(rect=(0, 0, 1, 0.96))

    png = output / f"hip_examiner_{index:04d}.png"
    fig.savefig(png, dpi=170)
    plt.close(fig)

    return {
        "frame": index,
        "original_points": len(cloud),
        "region_points": len(cropped),
        "region_ply": str(ply.relative_to(ROOT)),
        "region_sha256": sha(ply),
        "figure": str(png.relative_to(ROOT)),
        "figure_sha256": sha(png)
    }


def process(view):
    folder = BASE / view

    trajectory = folder / "hip_3d_trajectory.csv"
    report = json.loads(
        (folder / "hip_3d_report.json").read_text()
    )

    if sha(trajectory) != report["trajectory_sha256"]:
        raise RuntimeError(f"{view}: trajectory integrity failure")

    with trajectory.open(newline="") as f:
        rows = {
            int(row["pair_index"]): row
            for row in csv.DictReader(f)
        }

    if len(rows) != report["paired_frames"]:
        raise RuntimeError(f"{view}: frame coverage mismatch")

    # Verify all source PLYs before generating derived results.
    for record in report["point_clouds"]:
        path = ROOT / record["original_point_cloud"]

        if sha(path) != record["original_point_cloud_sha256"]:
            raise RuntimeError(f"{view}: source PLY integrity failure")

        if record["pair_index"] not in rows:
            raise RuntimeError(f"{view}: unmatched source frame")

    destination = OUT / view
    outputs = []

    for record in report["point_clouds"]:
        index = record["pair_index"]
        row = rows[index]

        left = get_xyz(row, "left_hip")
        right = get_xyz(row, "right_hip")
        pelvis = get_xyz(row, "pelvis_mid")

        if pelvis is None:
            raise RuntimeError(
                f"{view} frame {index}: pelvis coordinate unavailable"
            )

        hips = [("Pelvis", pelvis, "gold")]

        if left is not None:
            hips.append(("Left hip", left, "red"))

        if right is not None:
            hips.append(("Right hip", right, "dodgerblue"))

        source = ROOT / record["original_point_cloud"]

        result = render(
            view,
            index,
            read_ply(source),
            pelvis,
            hips,
            destination
        )

        result["source_ply"] = record["original_point_cloud"]
        result["source_sha256"] = record["original_point_cloud_sha256"]

        outputs.append(result)

    print(
        f"{view.upper()}: "
        f"{len(outputs)} point-cloud examinations generated",
        flush=True
    )

    return outputs


def main():
    results = {}

    for view in ("front", "right", "left"):
        results[view] = process(view)

    index = OUT / "hip_region_index.json"

    index.write_text(json.dumps({
        "phase": "02_HIP_PELVIS",
        "baseline": "5617ad0",
        "representation": "HIP_CENTERED_SPATIAL_ROI",
        "not_anatomical_segmentation": True,
        "roi_offsets_m": ROI,
        "original_evidence_modified": False,
        "views": results
    }, indent=2) + "\n")

    print("\n=== 3D HIP REGION EXAMINATION COMPLETE ===")
    print("Figures:", sum(map(len, results.values())))
    print("Output:", OUT)
    print("Index:", index)


if __name__ == "__main__":
    main()
