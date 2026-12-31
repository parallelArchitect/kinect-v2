"""KinectTrace public SDK command-line interface."""

import argparse
import importlib
import inspect
import sys

INSTRUMENTS = {
    "Core": "kinecttrace.core",
    "Governor": "kinecttrace.governor",
    "FrameTraceTiming": "kinecttrace.frametrace_timing",
    "FrameTrace": "kinecttrace.frametrace_handoff",
    "USBTrace": "kinecttrace.usbtrace",
    "PulseTrace": "kinecttrace.pulsetrace",
    "IntegrityTrace": "kinecttrace.preserved_examiner",
    "LightingTrace": "kinecttrace.lighting",
    "Recording": "kinecttrace.recording",
    "Hardware": "kinecttrace.hardware_core",
}

LEGACY = {"gui", "analyze", "verify", "api-example"}

def main(argv=None):
    # KINECTTRACE_RECORD_DISPATCH_V1
    import sys
    commands = list(sys.argv[1:] if argv is None else argv)
    if commands and commands[0] == "discover":
        from .discovery import main as discovery_main
        return int(discovery_main(commands[1:]) or 0)
    if commands and commands[0] == "record":
        from .acquisition import main as record_main
        return int(record_main(commands[1:]) or 0)
    if commands and commands[0] == "xyz":
        from ._xyz_cli import main as xyz_main
        return int(xyz_main(commands[1:]) or 0)
    argv = list(sys.argv[1:] if argv is None else argv)

    parser = argparse.ArgumentParser(
        prog="kinecttrace",
        description="KinectTrace forensic SDK and developer tools",
    )
    sub = parser.add_subparsers(dest="command")
    compare = sub.add_parser("compare", help="Compare two preserved recordings through Core and Governor")
    compare.add_argument("run_a")
    compare.add_argument("run_b")
    compare.add_argument("--output", required=True, help="New JSON report outside both cases")
    sub.add_parser("reconcile", help="Reconcile preserved FrameTrace and USBTrace evidence")

    timing = sub.add_parser("timing", help="Examine preserved host acquisition timing")
    timing.add_argument("case")
    sub.add_parser("xyz", help="Reconstruct verified depth-camera XYZ offline")
    sub.add_parser("discover", help="One-time ESP32 and Vibeat hardware setup")
    sub.add_parser("record", help="Record synchronized Kinect v2 and Vibeat evidence")
    sub.add_parser("instruments", help="Discover SDK instruments")
    api = sub.add_parser("api", help="Inspect public Python APIs")
    api.add_argument("instrument", nargs="?")
    sub.add_parser("examples", help="Show Python SDK examples")
    examine = sub.add_parser("examine", help="Read-only native recording integrity report")
    examine.add_argument("recording", help="Case or preserved recording directory")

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

    if argv and argv[0] == "reconcile":
        from ._reconciliation import main as reconcile_main
        try:
            return reconcile_main(argv[1:])
        except (OSError, ValueError) as exc:
            print(f"KINECTTRACE | RECONCILIATION FAILED: {exc}", file=sys.stderr)
            return 2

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

    if args.command == "compare":
        from pathlib import Path
        try:
            from .core import examine_case
            roots = [Path(x).expanduser().resolve(strict=True) for x in (args.run_a, args.run_b)]
            runs = []
            for root in roots:
                candidates = [root] if (root / "kinect").is_dir() else [p for p in root.glob("joint_*") if (p / "kinect").is_dir()]
                if len(candidates) != 1:
                    raise ValueError(f"Expected exactly one joint recording in {root}")
                runs.append(candidates[0].resolve(strict=True))
            output = Path(args.output).expanduser().resolve()
            if any(output.is_relative_to(root) for root in roots):
                raise ValueError("Report must be outside both original cases")
            print("KINECTTRACE | CORE COMPARATIVE EXAMINATION", flush=True)
            print("Measuring preserved recordings and independently reconciling evidence...", flush=True)
            result = examine_case(*runs, output=output)
            if result.get("status") != "KINECTTRACE_CORE_CASE_ACCEPTED":
                raise RuntimeError("Core did not accept comparative publication")
            print(Path(result["reports"]["text"]).read_text(encoding="utf-8"))
            print("Comparison publication: PASS (not acquisition acceptance)")
            print("Report:", result["reports"]["text"])
            return 0
        except Exception as exc:
            print(f"KINECTTRACE | COMPARISON FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 2

    if args.command == "timing":
        from .core import examine_host_timing
        try:
            report = examine_host_timing(args.case)
            print("KINECTTRACE | FRAMETRACE HOST TIMING")
            print("Evidence:", report['status'])
            print("GPUTrace:", report['GPUTrace'])
            if report['status'] == 'NOT_ACQUIRED':
                return 2
            print(f"Coverage: {report['coverage']} ({report['timed_rows']}/{report['archive_rows']} archive rows)")
            print(f"{'Stage':22} {'Count':>7} {'Median ms':>10} {'P95 ms':>10} {'Max ms':>10}")
            for name, m in report['measurements']['stages'].items():
                print(f"{name:22} {m['count']:7d} {m['median_ms']:10.3f} {m['p95_ms']:10.3f} {m['max_ms']:10.3f}")
            first = report['measurements']['first_frame']
            print(f"First frame: depth={first['depth_seq']} RGB={first['color_seq']}")
            print(' | '.join(f'{k}={v:.3f} ms' for k,v in first['ms'].items()))
            print("Host intervals only; overlapping stages are not additive. Total excludes camera read.")
            print("Index-linked evidence; raw pixels and probe authenticity not independently verified.")
            return 0
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"KINECTTRACE | TIMING FAILED: {exc}", file=sys.stderr)
            return 2
    if args.command == "examine":
        from .recording_examine import examine_recording
        try:
            return examine_recording(args.recording)
        except (OSError, ValueError) as exc:
            print(f"KINECTTRACE | EXAMINATION FAILED: {exc}", file=sys.stderr)
            return 2
    if args.command == "examples":
        print("from kinecttrace.core import instrument_registry")
        print("print(instrument_registry())")
        print()
        print("from kinecttrace.recording import NativeRecording")
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
