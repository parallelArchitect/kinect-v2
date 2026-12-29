"""CLI adapter for existing NativeRecording.verify; no duplicate validation."""
from __future__ import annotations
import argparse
import sys
from .recording import NativeRecording


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m kinecttrace verify")
    parser.add_argument("recording", help="Native recording directory")
    parser.add_argument("--frames", type=int, nargs="+", metavar="INDEX",
                        help="Frame indices (default: representative sample)")
    args = parser.parse_args(argv)
    try:
        with NativeRecording.open(args.recording) as recording:
            print(recording.verify(args.frames))
    except (OSError, ValueError, IndexError, TypeError) as exc:
        print(f"VERIFY=FAIL: {exc}", file=sys.stderr)
        return 1
    return 0
