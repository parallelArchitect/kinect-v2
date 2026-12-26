"""KinectTrace public SDK command-line interface."""

import argparse
import importlib
import inspect
import sys

INSTRUMENTS = {
    "Core": "kinecttrace.core",
    "Governor": "kinecttrace.governor",
    "FrameTrace": "kinecttrace.frametrace_handoff",
    "USBTrace": "kinecttrace.usbtrace",
    "PulseTrace": "kinecttrace.pulsetrace",
    "IntegrityTrace": "kinecttrace.preserved_examiner",
    "Recording": "kinecttrace.recording",
    "Hardware": "kinecttrace.hardware_core",
}

LEGACY = {"gui", "analyze", "verify", "api-example"}

def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)

    parser = argparse.ArgumentParser(
        prog="kinecttrace",
        description="KinectTrace forensic SDK and developer tools",
    )
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("instruments", help="Discover SDK instruments")
    api = sub.add_parser("api", help="Inspect public Python APIs")
    api.add_argument("instrument", nargs="?")
    sub.add_parser("examples", help="Show Python SDK examples")

    for name in sorted(LEGACY):
        sub.add_parser(name, help="Existing examiner command")

    if argv and argv[0] in LEGACY:
        from kinecttrace_examiner.runner import main as legacy_main
        previous = sys.argv
        try:
            sys.argv = ["kinecttrace", *argv]
            return legacy_main()
        finally:
            sys.argv = previous

    args = parser.parse_args(argv)

    if args.command is None:
        parser.print_help()
        return 0

    if args.command == "instruments":
        for name, module in INSTRUMENTS.items():
            print(f"{name:18} {module}")
        return 0

    if args.command == "api":
        selected = (
            {args.instrument: INSTRUMENTS[args.instrument]}
            if args.instrument in INSTRUMENTS
            else INSTRUMENTS if args.instrument is None else None
        )
        if selected is None:
            parser.error("Unknown instrument")

        for name, path in selected.items():
            module = importlib.import_module(path)
            print(f"\n{name} | {path}")
            for member_name, obj in inspect.getmembers(module):
                if member_name.startswith("_"):
                    continue
                if not (inspect.isfunction(obj) or inspect.isclass(obj)):
                    continue
                if getattr(obj, "__module__", None) != module.__name__:
                    continue
                try:
                    signature = str(inspect.signature(obj))
                except (TypeError, ValueError):
                    signature = "(signature unavailable)"
                print(f"  {member_name}{signature}")
        return 0

    if args.command == "examples":
        print("from kinecttrace.core import instrument_registry")
        print("print(instrument_registry())")
        print()
        print("from kinecttrace.recording import NativeRecording")
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
