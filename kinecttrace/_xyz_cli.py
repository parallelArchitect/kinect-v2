"""Human-readable native XYZ CLI backed by NativeRecording.depth_to_xyz."""
from __future__ import annotations
import argparse
from pathlib import Path
import sys
import numpy as np
from .recording import NativeRecording


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m kinecttrace xyz")
    parser.add_argument("recording", help="Native recording directory")
    parser.add_argument("--frame", type=int, default=0, help="Archive frame index (default: 0)")
    parser.add_argument("--calibration", type=Path, default=None,
                        help="Compatible original calibration manifest when recording lacks full calibration")
    args = parser.parse_args(argv)
    try:
        with NativeRecording.open(args.recording) as recording:
            xyz = recording.depth_to_xyz(args.frame, calibration=args.calibration)
            if xyz.shape != (424, 512, 3) or xyz.dtype != np.float32:
                raise ValueError(f"Unexpected XYZ format: {xyz.shape}, {xyz.dtype}")
            mask = np.isfinite(xyz).all(axis=2) & (xyz[:, :, 2] > 0)
            count = int(np.count_nonzero(mask))
            if count == 0:
                raise ValueError("No valid reconstructed XYZ points")
            print("KINECTTRACE — NATIVE XYZ")
            print("─────────────────────────────────────")
            print(f"Frame                 : {args.frame}")
            print(f"Camera Serial         : {recording.calibration.get('serial', 'UNKNOWN')}")
            print("Geometry              : Depth-camera XYZ")
            print("Array                 : 424 × 512 × 3")
            print("Coordinate Units      : meters")
            print(f"Valid 3D Points       : {count:,}")
            print("RGB Registration      : NOT CLAIMED")
            print("Source Evidence       : READ ONLY")
            print("STATUS: XYZ PASS")
        return 0
    except (OSError, ValueError, IndexError, TypeError, RuntimeError) as exc:
        print(f"XYZ=FAIL: {exc}", file=sys.stderr)
        return 1
