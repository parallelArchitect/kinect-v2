"""Readable calibration CLI: use the existing public SDK method."""
from __future__ import annotations
import argparse
import sys
from .recording import NativeRecording


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m kinecttrace calibration")
    parser.add_argument("recording", help="Native recording directory")
    args = parser.parse_args(argv)
    try:
        with NativeRecording.open(args.recording) as recording:
            print(recording.calibration_report())
    except (OSError, ValueError, IndexError, TypeError) as exc:
        print(f"CALIBRATION=FAIL: {exc}", file=sys.stderr)
        return 1
    return 0
