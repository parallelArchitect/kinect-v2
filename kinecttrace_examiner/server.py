"""Read-only evidence HTTP API plus explicitly requested derived depth-cache export."""
from __future__ import annotations
import hashlib
import json
import mimetypes
import tempfile
import threading
from pathlib import Path
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit
from .interface import HTML
from .geometry_measure import measure as measure_geometry
from .lighting_bridge import lighting_for_pair
from .depth import (get_cached, path_for, render_depth, sample as depth_sample,
                    export_depth)


def handler_for(evidence, depth_helper=None, depth_cache=None, forensic_report=None, lighting_analyzer=None):
    helper = Path(depth_helper).expanduser().resolve() if depth_helper else None
    cache = (Path(depth_cache).expanduser().resolve() if depth_cache else
             Path.home() / 'kinect_v2_research/results/examiner_depth_cache')
    export_lock = threading.Lock()
    photo_lock = threading.RLock()
    photo_dir = tempfile.TemporaryDirectory(prefix='kinecttrace-photo-')
    photo = {'path': None, 'sha256': None, 'name': None, 'mime': None}
    max_photo_bytes = 16 * 1024 * 1024

    def photo_snapshot():
        with photo_lock:
            if photo['path'] is None:
                return None
            return {k: v for k, v in photo.items() if k != 'path'}

    if not getattr(evidence, "photo_only", False) and (cache == evidence.recording or cache.is_relative_to(evidence.recording)):
        raise ValueError('Depth cache must be outside original recording')

    class Handler(BaseHTTPRequestHandler):
        def index(self, url):
            vals = parse_qs(url.query).get('i')
            if not vals or len(vals) != 1 or not vals[0].isdigit():
                raise ValueError('Missing/invalid pair index')
            idx = int(vals[0])
            if not 0 <= idx < len(evidence.pairs):
                raise IndexError('Pair index outside recording')
            return idx

        def depth_status(self, idx):
            p = evidence.pairs[idx]
            ticks = int(p['depth_timestamp'])
            info = get_cached(cache, idx, ticks, evidence.recording)
            return {'pair_index': idx, 'source_depth_timestamp_ticks': ticks,
                    'available': info is not None, 'can_export': helper is not None,
                    'provenance': info,
                    'source_type': 'decoded original libfreenect2 replay Float32 depth in millimeters',
                    'note': 'Preview uses per-frame min-max contrast; select pixel for exact depth mm'}

        def do_GET(self):
            url = urlsplit(self.path)
            try:
                if url.path == '/':
                    return self.send_content(HTML.encode(), 'text/html; charset=utf-8')
                if url.path == '/api/diagnostics':
                    if forensic_report is None: return self.send_error(404, 'No forensic report configured')
                    return self.send_json(forensic_report.overview())
                if url.path == '/api/diagnostics/native-line':
                    if forensic_report is None: return self.send_error(404, 'No forensic report configured')
                    vals = parse_qs(url.query).get('line', [])
                    if len(vals) != 1 or not vals[0].isdigit():
                        raise ValueError('Invalid source line')
                    return self.send_json(forensic_report.source_line(int(vals[0])))
                if url.path == '/api/photo/status':
                    return self.send_json({'selected': photo_snapshot(),
                                           'lightingtrace_available': lighting_analyzer is not None})
                if url.path == '/photo/image':
                    with photo_lock:
                        if photo['path'] is None:
                            return self.send_error(404, 'No photo selected')
                        data = photo['path'].read_bytes()
                        mime = photo['mime']
                    return self.send_content(data, mime)
                if url.path == '/api/photo/lighting':
                    if lighting_analyzer is None:
                        return self.send_error(503, 'LightingTrace analyzer not configured')
                    roi = self.photo_roi(parse_qs(url.query))
                    with photo_lock:
                        if photo['path'] is None:
                            return self.send_error(404, 'No photo selected')
                        result = lighting_analyzer(
                            photo['path'],
                            roi_xywh={'examiner_selection': roi} if roi is not None else {},
                            tile_size=64)
                        result.update({'pair_index': None, 'color_index': None,
                                       'color_timestamp_ticks': None,
                                       'photo_name': photo['name'],
                                       'source_mode': 'local_photo'})
                    return self.send_json(result)
                if url.path == '/api/lighting':
                    if lighting_analyzer is None: return self.send_error(503, 'LightingTrace analyzer not configured')
                    idx = self.index(url)
                    qs = parse_qs(url.query)
                    fields = ('x', 'y', 'w', 'h')
                    if any(key in qs for key in fields):
                        if any(len(qs.get(key, [])) != 1 for key in fields):
                            raise ValueError('ROI requires exactly one x,y,w,h')
                        if any(not qs[key][0].isdigit() for key in fields):
                            raise ValueError('ROI coordinates must be nonnegative integers')
                        roi = tuple(int(qs[key][0]) for key in fields)
                        if roi[2] < 1 or roi[3] < 1:
                            raise ValueError('ROI width and height must be positive')
                    else:
                        roi = None
                    return self.send_json(lighting_for_pair(evidence, idx, lighting_analyzer, roi))
                if url.path == '/api/geometry/measure':
                    idx = self.index(url)
                    path = evidence.cloud_paths.get(idx)
                    if path is None:
                        return self.send_error(404, 'No preserved PLY for exact pair')
                    qs = parse_qs(url.query)
                    def one(key):
                        values = qs.get(key, [])
                        if len(values) != 1:
                            raise ValueError('Expected one '+key)
                        return values[0]
                    method = one('method')
                    if method not in ('distance','plane','surface'):
                        raise ValueError('Unsupported geometry instrument')
                    sha = one('sha256')
                    if len(sha) != 64 or any(c not in '0123456789abcdef' for c in sha):
                        raise ValueError('Invalid source hash')
                    raw = one('vertices').split(',')
                    if len(raw) != (2 if method == 'distance' else 1) or any(not x.isdigit() for x in raw):
                        raise ValueError('Expected original vertex indices')
                    indices = [int(x) for x in raw]
                    radius = float(one('radius_m')) if method != 'distance' else None
                    result = measure_geometry(path,method=method,indices=indices,
                                              expected_sha256=sha,radius_m=radius)
                    result['pair_index'] = idx
                    return self.send_json(result)
                if url.path == '/api/manifest':
                    payload = {'total_pairs': len(evidence.pairs), 'recording': str(evidence.recording),
                               'input_sha256': evidence.input_sha256, 'v2_sha256': evidence.v2_hashes,
                               'ply_pairs': sorted(evidence.cloud_paths),
                               'native_depth_helper_available': helper is not None,
                               'forensic_report_available': forensic_report is not None,
                               'lightingtrace_available': lighting_analyzer is not None,
                               'photo_input_available': lighting_analyzer is not None}
                    return self.send_json(payload)
                if url.path not in ('/api/frame','/rgb','/api/cloud','/api/depth/status',
                                    '/depth/preview','/api/depth/sample'):
                    return self.send_error(404)
                idx = self.index(url)
                if url.path == '/api/frame':
                    return self.send_json(evidence.frame(idx))
                if url.path == '/api/cloud':
                    result = evidence.cloud(idx)
                    if result is None:
                        return self.send_error(404, 'No preserved PLY for this exact pair')
                    return self.send_json(result)
                if url.path == '/api/depth/status':
                    return self.send_json(self.depth_status(idx))
                if url.path in ('/depth/preview','/api/depth/sample'):
                    info = self.depth_status(idx)
                    if not info['available']:
                        return self.send_error(404, 'Depth not exported for this frame')
                    path = path_for(cache, idx)
                    if url.path == '/depth/preview':
                        png, _ = render_depth(path)
                        return self.send_content(png, 'image/png')
                    query = parse_qs(url.query)
                    try:
                        x = int(query['x'][0]); y = int(query['y'][0])
                    except (KeyError, IndexError, ValueError):
                        raise ValueError('Missing or invalid x/y depth pixel coordinates')
                    if not (0 <= x < 512 and 0 <= y < 424):
                        raise ValueError('Depth pixel outside image')
                    return self.send_json({'pair_index': idx, 'x': x, 'y': y,
                                           'raw_depth_mm': depth_sample(path, x, y),
                                           'source_sha256': info['provenance']['depth_sha256']})
                path = evidence.image_paths[idx]
                if path.suffix.lower() not in ('.jpg','.jpeg','.png','.webp','.bmp'):
                    return self.send_error(415, 'Unsupported original RGB format')
                self.send_response(200)
                self.send_header('Content-Type', mimetypes.guess_type(path.name)[0] or 'application/octet-stream')
                self.send_header('Content-Length', str(path.stat().st_size))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                with path.open('rb') as f:
                    for chunk in iter(lambda: f.read(1<<20), b''):
                        self.wfile.write(chunk)
            except IndexError as exc:
                self.send_error(404, str(exc))
            except (ValueError, FileNotFoundError) as exc:
                self.send_error(400, str(exc))
            except Exception as exc:
                self.send_error(500, str(exc))

        def photo_roi(self, qs):
            fields = ('x', 'y', 'w', 'h')
            if not any(k in qs for k in fields):
                return None
            if any(len(qs.get(k, [])) != 1 or not qs[k][0].isdigit() for k in fields):
                raise ValueError('Photo ROI requires one nonnegative integer per x,y,w,h')
            roi = tuple(int(qs[k][0]) for k in fields)
            if roi[2] < 1 or roi[3] < 1:
                raise ValueError('Photo ROI must have positive width and height')
            return roi

        def same_origin(self):
            origin = self.headers.get('Origin')
            host = self.headers.get('Host', '')
            allowed = {f'http://{host}', f'http://127.0.0.1:{self.server.server_port}',
                       f'http://localhost:{self.server.server_port}'}
            return origin is None or origin in allowed

        def do_POST(self):
            url = urlsplit(self.path)
            if url.path not in ('/api/depth/export', '/api/photo/select'):
                return self.send_error(404)
            # Explicit user action through a localhost-only origin.
            origin = self.headers.get('Origin')
            host = self.headers.get('Host')
            if not self.same_origin():
                return self.send_error(403, 'Cross-origin request denied')
            if url.path == '/api/photo/select':
                if lighting_analyzer is None:
                    return self.send_error(503, 'LightingTrace analyzer not configured')
                try:
                    raw_length = self.headers.get('Content-Length', '')
                    if not raw_length.isdigit() or not 0 < int(raw_length) <= max_photo_bytes:
                        return self.send_error(413, 'Photo must be between 1 byte and 16 MiB')
                    content_type = self.headers.get('Content-Type', '').split(';')[0].strip().lower()
                    if content_type not in ('image/jpeg', 'image/png', 'image/webp'):
                        return self.send_error(415, 'Expected JPEG, PNG, or WebP photo')
                    data = self.rfile.read(int(raw_length))
                    if len(data) != int(raw_length):
                        return self.send_error(400, 'Incomplete photo')
                    # Validate both declared type and source bytes; no user-controlled path.
                    valid = ((content_type == 'image/jpeg' and data.startswith(b'\xff\xd8\xff')) or
                             (content_type == 'image/png' and data.startswith(b'\x89PNG\r\n\x1a\n')) or
                             (content_type == 'image/webp' and data.startswith(b'RIFF') and data[8:12] == b'WEBP'))
                    if not valid:
                        return self.send_error(415, 'Photo content does not match declared type')
                    import cv2
                    import numpy as np
                    decoded = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
                    if decoded is None or decoded.ndim != 3:
                        return self.send_error(415, 'Cannot decode photo')
                    if decoded.shape[0] * decoded.shape[1] > 30_000_000:
                        return self.send_error(413, 'Photo exceeds 30 megapixels')
                    ext = {'image/jpeg': '.jpg', 'image/png': '.png', 'image/webp': '.webp'}[content_type]
                    digest = hashlib.sha256(data).hexdigest()
                    path = Path(photo_dir.name) / ('evidence-' + digest + ext)
                    with photo_lock:
                        if not path.exists():
                            path.write_bytes(data)
                        photo.update(path=path, sha256=digest,
                                     name='Locally selected image', mime=content_type)
                    return self.send_json({'status': 'PHOTO_SELECTED', 'sha256': digest,
                                           'dimensions_wh': [int(decoded.shape[1]), int(decoded.shape[0])],
                                           'bytes': len(data), 'source_mode': 'local_photo'})
                except (ValueError, OSError) as exc:
                    return self.send_error(400, str(exc))
            if self.headers.get('Content-Length', '0') != '0':
                return self.send_error(400, 'No POST body accepted')
            try:
                idx = self.index(url)
                if helper is None:
                    return self.send_error(409, 'No native helper configured; run build_depth_export.py')
                if not export_lock.acquire(blocking=False):
                    return self.send_error(409, 'Depth replay already in progress')
                try:
                    result = export_depth(helper, evidence.recording, idx,
                                          evidence.pairs[idx]['depth_timestamp'], cache)
                    return self.send_json({'status': 'REPLAY_DEPTH_EXPORTED', 'provenance': result})
                finally:
                    export_lock.release()
            except IndexError as exc:
                self.send_error(404, str(exc))
            except (ValueError, FileNotFoundError, FileExistsError) as exc:
                self.send_error(400, str(exc))
            except Exception as exc:
                self.send_error(500, str(exc))

        def send_json(self, obj):
            return self.send_content(json.dumps(obj, allow_nan=False).encode(), 'application/json')

        def send_content(self, b, mime):
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(b)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, fmt, *args):
            pass

    return Handler
