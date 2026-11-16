"""CLI to launch examiner UI, or run regression tests."""
from __future__ import annotations
import argparse
import threading
import webbrowser
from pathlib import Path
from http.server import ThreadingHTTPServer
from .evidence import Evidence
from .server import handler_for

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data', type=Path, default=Path.home()/'kinect_v2/results/biomechanics/knee_right_voice/3d')
    p.add_argument('--v2', type=Path, default=Path.home()/'kinect_v2_research/results/motion_quality_right_v2')
    p.add_argument('--no-v2', action='store_true', help='View original pairing, pose, XYZ without V2 measurements')
    p.add_argument('--host', default='127.0.0.1')
    p.add_argument('--port', type=int, default=8765)
    p.add_argument('--depth-helper', type=Path, default=None,
                   help='Optional compiled libfreenect2 single-frame replay exporter')
    p.add_argument('--depth-cache', type=Path, default=Path.home()/'kinect_v2_research/results/examiner_depth_cache',
                   help='Derived depth export cache, outside original recording')
    p.add_argument('--forensic-report', type=Path, default=None,
                   help='Optional existing KinectTrace recording forensic JSON (verified read-only)')
    p.add_argument('--lightingtrace-root', type=Path, default=None,
                   help='Optional development source directory override; installed package is auto-detected')
    p.add_argument('--no-lightingtrace', action='store_true', help='Disable optional lighting analysis')
    p.add_argument('--photo-only', action='store_true', help='Launch photo examiner without requiring Kinect evidence')
    p.add_argument('--self-test', action='store_true')
    p.add_argument('--start', type=int, default=0, help='Initial pair index to inspect (e.g. 270 for recorded squat)')
    p.add_argument('--no-browser', action='store_true', help='Do not launch system browser automatically')
    args = p.parse_args()
    if args.self_test:
        from .testsupport import self_test
        self_test();return
    if args.host not in ('127.0.0.1', 'localhost'):
        p.error('Viewer binds to localhost only to protect original recorded imagery')
    if args.photo_only:
        if args.no_lightingtrace:
            p.error('--photo-only requires LightingTrace')
        class PhotoOnlyEvidence:
            photo_only = True
            recording = Path.cwd().resolve()
            pairs = []
            image_paths = []
            cloud_paths = {}
            input_sha256 = {}
            v2_hashes = {}
        evidence = PhotoOnlyEvidence()
    else:
        evidence = Evidence(args.data, None if args.no_v2 else args.v2)
        if not 0 <= args.start < len(evidence.pairs):
            p.error(f'--start must be within 0..{len(evidence.pairs)-1}')
    from .forensic_report import ForensicReport
    forensic = ForensicReport(args.forensic_report, evidence.recording) if args.forensic_report else None
    lighting_analyzer = None
    if not args.no_lightingtrace:
        from .lighting_bridge import load_analyzer
        try:
            lighting_analyzer = load_analyzer(args.lightingtrace_root)
        except ModuleNotFoundError as exc:
            if exc.name != 'lightingtrace':
                raise
            if args.lightingtrace_root is not None:
                raise
            print('LightingTrace unavailable; examiner continues without lighting module.', flush=True)
    server = ThreadingHTTPServer(('127.0.0.1', args.port), handler_for(evidence, depth_helper=args.depth_helper, depth_cache=args.depth_cache, forensic_report=forensic, lighting_analyzer=lighting_analyzer))
    link = f'http://127.0.0.1:{server.server_port}/?frame={args.start}'
    print('KINECTTRACE EXAMINER VIEW:', link, flush=True)
    if not args.no_browser:
        threading.Timer(0.4, lambda: webbrowser.open(link)).start()
    print('PHOTO MODE: no Kinect recording required' if args.photo_only else
          f'PAIRS: {len(evidence.pairs)} | Recording: {evidence.recording}', flush=True)
    print('Read-only source. Press Ctrl+C to stop.', flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()


if __name__ == "__main__":
    main()
