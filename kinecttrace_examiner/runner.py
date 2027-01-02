#!/usr/bin/env python3
"""KinectTrace V1 convenience runner. Does not modify SDK source or original evidence.

Usage:
  python kinecttrace_runner.py gui
  python kinecttrace_runner.py analyze ~/Downloads/photo.jpg
  python kinecttrace_runner.py verify ~/Downloads/photo.jpg --roi 10,20,30,40
  python kinecttrace_runner.py api-example
"""
from __future__ import annotations
import argparse
import hashlib
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def parse_roi(spec: str):
    try:
        vals = tuple(int(x.strip()) for x in spec.split(','))
    except ValueError as e:
        raise argparse.ArgumentTypeError('ROI must be x,y,width,height integers') from e
    if len(vals) != 4 or vals[0] < 0 or vals[1] < 0 or vals[2] <= 0 or vals[3] <= 0:
        raise argparse.ArgumentTypeError('ROI must be x,y,width,height with positive width/height')
    return vals


def main():
    p = argparse.ArgumentParser(description='KinectTrace LightingTrace: GUI, report and read-only numerical verification')
    p.add_argument('--repo', type=Path, default=Path(__file__).resolve().parent.parent, help='Optional source checkout containing both modules')
    sub = p.add_subparsers(dest='command', required=True)
    gui = sub.add_parser('gui', help='Launch independent photo examiner')
    gui.add_argument('--port', type=int, default=8765)
    gui.add_argument('--no-browser', action='store_true')
    analyze = sub.add_parser('analyze', help='Standalone photo -> JSON, text, spatial map and histogram')
    analyze.add_argument('photo', type=Path)
    analyze.add_argument('--roi', type=parse_roi, help='x,y,width,height')
    analyze.add_argument('--output-dir', type=Path, help='Separate derived-output folder')
    verify = sub.add_parser('verify', help='Numerically verify an actual photo report against source pixels')
    verify.add_argument('photo', type=Path)
    verify.add_argument('--roi', type=parse_roi, help='x,y,width,height')
    sub.add_parser('api-example', help='Show independent Python API usage')
    args = p.parse_args()
    root = args.repo.expanduser().resolve()
    lighting_src = root / 'lightingtrace_v3'
    source_mode = (lighting_src / 'lightingtrace' / 'evidence_api.py').is_file()
    if not source_mode:
        try:
            import lightingtrace  # independent installed distribution
        except ImportError:
            p.error('Install the optional lighting package or run from a source checkout')
    env = os.environ.copy()
    if source_mode:
        env['PYTHONPATH'] = str(lighting_src) + os.pathsep + str(root) + (os.pathsep + env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
    if args.command == 'api-example':
        print('from lightingtrace import examine_image\nreport = examine_image("photo.jpg", regions={"sample": (10, 20, 30, 40)})\nprint(report["rgb"]["whole_image"]["luma_mean"])')
        return 0
    if args.command == 'gui':
        try:
            import kinecttrace_examiner.cli
        except ImportError:
            p.error('KinectTrace examiner is not installed')
        cache = (Path.home() / '.cache' / 'kinecttrace' / 'photo-depth').resolve()
        cache.mkdir(parents=True, exist_ok=True)
        cmd = [sys.executable, '-m', 'kinecttrace_examiner', '--photo-only', '--depth-cache', str(cache), '--port', str(args.port)]
        if source_mode:
            cmd += ['--lightingtrace-root', str(lighting_src)]
        if args.no_browser:
            cmd.append('--no-browser')
        print('Starting KinectTrace Photo Examiner; press Ctrl+C to stop.', flush=True)
        process = subprocess.Popen(
            cmd,
            cwd=(root if source_mode else Path.cwd()),
            env=env,
            start_new_session=True,
        )
        try:
            return process.wait()
        except KeyboardInterrupt:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            print("\nKINECTTRACE EXAMINER: STOPPED", flush=True)
            return 0
    photo = args.photo.expanduser().resolve(strict=True)
    if not photo.is_file():
        p.error('Photo must be a file')
    if photo.suffix.lower() not in {'.jpg', '.jpeg', '.png', '.webp', '.tif', '.tiff', '.bmp'}:
        p.error('Unsupported photo extension')
    if args.command == 'analyze':
        out = (args.output_dir.expanduser().resolve() if args.output_dir else
               (Path.home() / 'Downloads' / 'lightingtrace_reports' /
                f'{photo.stem[:60]}_{datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")}_{digest(photo)[:8]}').resolve())
        if out == photo.parent or out == photo or photo in out.parents:
            # A nested derived-output folder is fine, but never use the evidence parent itself.
            if out == photo.parent or out == photo:
                p.error('Derived output directory cannot be the source image or its parent')
        cmd = [sys.executable, '-m', 'lightingtrace.pro', '--image', str(photo), '--output-dir', str(out)]
        if args.roi:
            cmd += ['--roi', 'selected=' + ','.join(map(str, args.roi))]
        print('SOURCE_SHA256=' + digest(photo), flush=True)
        return subprocess.call(cmd, cwd=(root if source_mode else Path.cwd()), env=env)
    # Numerical verification: direct independent decoding against the source pixels.
    if source_mode:
        sys.path.insert(0, str(lighting_src))
    import cv2
    import numpy as np
    from lightingtrace import examine_image
    before = digest(photo)
    regs = {'selected': args.roi} if args.roi else None
    report = examine_image(photo, regions=regs)
    img = cv2.imread(str(photo), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f'Failed to decode {photo}')
    rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    luma = np.rint(rgb.astype(np.float64) @ np.array([.299, .587, .114])).astype(np.uint8)
    whole = report['rgb']['whole_image']
    counts = np.bincount(luma.ravel(), minlength=256)
    assert whole['pixels'] == img.shape[0] * img.shape[1]
    assert counts.tolist() == whole['luma_histogram_256']
    assert np.isclose(whole['luma_mean'], float(luma.mean()), atol=1e-10)
    assert report['spatial']['coverage_pixels'] == whole['pixels']
    print('WHOLE_IMAGE_PIXELS_HISTOGRAM_LUMA=PASS')
    if args.roi:
        x,y,w,h = args.roi
        patch = luma[y:y+h, x:x+w]
        region = report['rgb']['regions']['selected']
        assert patch.shape == (h, w) and region['pixels'] == w*h
        assert region['luma_histogram_256'] == np.bincount(patch.ravel(), minlength=256).tolist()
        assert np.isclose(region['luma_mean'], float(patch.mean()), atol=1e-10)
        print('ROI_PIXELS_HISTOGRAM_LUMA=PASS')
    assert report['source']['sha256'] == before == digest(photo)
    print('SOURCE_SHA256_UNCHANGED=PASS')
    print('LIGHTINGTRACE_NUMERICAL_GATE=PASS')
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (FileNotFoundError, ValueError, AssertionError, ImportError) as exc:
        print(f'LIGHTINGTRACE_RUNNER=FAIL: {exc}', file=sys.stderr)
        raise SystemExit(1)
