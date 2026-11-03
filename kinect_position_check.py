#!/usr/bin/env python3
"""Hands-free Kinect v2 positioning check; preserves native recording evidence."""
import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


def make_contact_sheet(recording: Path, destination: Path, count: int = 6):
    from PIL import Image, ImageDraw
    images = sorted((recording / 'frames' / 'color').glob('*.jpg'))
    images += sorted((recording / 'frames' / 'color').glob('*.jpeg'))
    images.sort()
    if not images:
        raise RuntimeError('No RGB JPEG frames found in recording; evidence retained')
    indices = sorted(set(round(i * (len(images) - 1) / (count - 1)) for i in range(count)))
    tile_w, tile_h, title_h = 640, 360, 36
    cols, rows = 2, (len(indices) + 1) // 2
    sheet = Image.new('RGB', (cols * tile_w, rows * (tile_h + title_h)), '#151515')
    draw = ImageDraw.Draw(sheet)
    for j, idx in enumerate(indices):
        path = images[idx]
        with Image.open(path) as im:
            im = im.convert('RGB')
            im.thumbnail((tile_w, tile_h))
            col, row = j % cols, j // cols
            x, y = col * tile_w, row * (tile_h + title_h)
            sheet.paste(im, (x + (tile_w - im.width)//2, y + title_h + (tile_h - im.height)//2))
        draw.text((x + 10, y + 9), f'RGB {idx + 1}/{len(images)}  {path.name}', fill='white')
    destination.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(destination, quality=88, optimize=True)
    return {'color_frames': len(images), 'sample_indices': indices, 'contact_sheet': str(destination)}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--ready-seconds', type=int, default=10)
    ap.add_argument('--capture-seconds', type=int, default=10)
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    if args.self_test:
        from tempfile import TemporaryDirectory
        from PIL import Image
        with TemporaryDirectory() as d:
            p = Path(d) / 'rec' / 'frames' / 'color'
            p.mkdir(parents=True)
            for i in range(9):
                Image.new('RGB', (80, 60), (i*24, 50, 40)).save(p / f'{i:010d}.jpg')
            r = make_contact_sheet(p.parent.parent, Path(d)/'out.jpg')
            assert r['color_frames'] == 9 and (Path(d)/'out.jpg').is_file()
        print('SELF-TEST: PASS')
        return 0
    if args.ready_seconds < 0 or args.ready_seconds > 120 or not 1 <= args.capture_seconds <= 30:
        ap.error('Ready must be 0..120 seconds; capture must be 1..30 seconds')
    project = Path.home() / 'kinect_v2'
    binary = project / 'libfreenect2-metal/build/bin/KinectCapture'
    if not binary.is_file():
        sys.exit(f'Capture executable not found: {binary}')
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    recording = project / 'evidence' / f'position_check_{stamp}'
    pictures = project / 'results' / 'position_check'
    pictures.mkdir(parents=True, exist_ok=True)
    sheet = pictures / f'position_check_{stamp}.jpg'
    print(f'POSITION CHECK (not a squat trial)\nEvidence: {recording}\n', flush=True)
    print('Move to your marked location, stand front-facing, then make ONE comfortable squat.', flush=True)
    for remaining in range(args.ready_seconds, 0, -1):
        print(f'Starting in {remaining:2d} ...', flush=True)
        if remaining <= 5:
            subprocess.Popen(
                ['spd-say', str(remaining)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        time.sleep(1)
    print(f'\nRECORDING FOR {args.capture_seconds} SECONDS — automatic stop', flush=True)
    cmd = [str(binary), 'record', str(recording), '--duration-seconds', str(args.capture_seconds)]
    try:
        proc = subprocess.run(cmd, cwd=str(binary.parent.parent.parent), check=False)
    except KeyboardInterrupt:
        print('Interrupted by user. Inspect evidence directory; recording may be incomplete.', file=sys.stderr)
        return 130
    print(f'RECORDER EXIT STATUS: {proc.returncode}', flush=True)
    marker = recording / 'recording.complete'
    if proc.returncode != 0 or not marker.is_file():
        print('INCOMPLETE OR FAILED recording; preserving original evidence for inspection.', file=sys.stderr)
        print(f'Evidence: {recording}', file=sys.stderr)
        return 2
    try:
        info = make_contact_sheet(recording, sheet)
    except (ImportError, OSError, RuntimeError) as e:
        print(f'Recording complete, but contact sheet unavailable: {e}', file=sys.stderr)
        print(f'Original JPEGs: {recording / "frames" / "color"}', file=sys.stderr)
        return 3
    summary = {'recording': str(recording), 'complete': True, 'requested_capture_seconds': args.capture_seconds, **info}
    report = pictures / f'position_check_{stamp}.json'
    report.write_text(json.dumps(summary, indent=2) + '\n')
    print('\n=== POSITION CHECK COMPLETE ===', flush=True)
    print(f'RECORDING: {recording}', flush=True)
    print(f'RGB FRAMES: {info["color_frames"]}', flush=True)
    print(f'UPLOAD THIS PICTURE: {sheet}', flush=True)
    print(f'REPORT: {report}', flush=True)
    return 0

if __name__ == '__main__':
    sys.exit(main())
