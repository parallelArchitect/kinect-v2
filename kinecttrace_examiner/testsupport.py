"""Self-contained real HTTP/API regression tests with synthetic evidence fixture."""
import base64
import csv
import json
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from .evidence import Evidence, XYZ, PARTS, sha256, verified_path
from .server import handler_for

def self_test():
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        rec = root / 'recording'
        rec.mkdir()
        # A tiny original RGB PNG stored as evidence; no external imaging dependency.
        import base64
        (rec / 'frame.png').write_bytes(base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Xz3kAAAAASUVORK5CYII='))
        data = root / 'data'; data.mkdir()
        detections = [{'index': 0, 'sequence': 100, 'device_timestamp': 500,
                       'people': 1, 'keypoints': [[[float(i), float(i+1), .8] for i in range(17)]]}]
        (data / 'pose_report.json').write_text(json.dumps({'detections': detections}))
        (data / 'pairing_report.json').write_text(json.dumps({'source_recording': str(rec),
            'pose_report_sha256': sha256(data / 'pose_report.json'),
            'pairs': [{'color_path': 'frame.png', 'color_index': 0, 'depth_index': 0,
                       'color_timestamp': 500, 'depth_timestamp': 505,
                       'signed_clock_difference_ms': -.625}]}))
        with (data / 'native_xyz.csv').open('w', newline='') as f:
            w = csv.DictWriter(f, fieldnames=['pair_index','joint','valid', *XYZ, 'match_distance_px'])
            w.writeheader()
            for side in ('left', 'right'):
                for part in PARTS:
                    w.writerow(dict(pair_index=0, joint=f'{side}_{part}', valid='1',
                                    x_depth_m=.1, y_depth_m=.2, z_depth_m=2., match_distance_px=1.3))
        ev = Evidence(data)
        assert len(ev.pairs) == 1
        assert ev.frame(0)['markers_rgb_px']['right']['knee'] == [14., 15., .8]
        assert ev.frame(0)['sampled_xyz']['left']['ankle']['valid']
        for bad in ('../outside.png','/tmp/foo.png'):
            try: verified_path(rec, bad)
            except ValueError: pass
            else: raise AssertionError('Path traversal was accepted')
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler_for(ev))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f'http://127.0.0.1:{server.server_port}'
            assert b'Examiner Evidence Viewer' in urllib.request.urlopen(base + '/').read()
            manifest = json.load(urllib.request.urlopen(base + '/api/manifest'))
            assert manifest['total_pairs'] == 1
            assert manifest['input_sha256']['pose_report.json'] == sha256(data / 'pose_report.json')
            frame = json.load(urllib.request.urlopen(base + '/api/frame?i=0'))
            assert frame['color_sequence'] == 100
            assert urllib.request.urlopen(base + '/rgb?i=0').read() == (rec / 'frame.png').read_bytes()
            try: urllib.request.urlopen(base + '/rgb?i=1')
            except urllib.error.HTTPError as e: assert e.code == 404
            else: raise AssertionError('Out-of-range frame request succeeded')
        finally:
            server.shutdown();server.server_close();thread.join(timeout=3)
    print('SELF_TEST=PASS (original RGB, pose overlay, XYZ provenance, HTTP routes, path safety)')
