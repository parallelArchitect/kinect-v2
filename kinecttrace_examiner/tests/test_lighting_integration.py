"""Actual HTTP boundary regression for the optional modular LightingTrace analyzer."""
import hashlib
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
from kinecttrace_examiner.lighting_bridge import load_analyzer
from kinecttrace_examiner.server import handler_for


class LightingIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.analyzer = load_analyzer()

    def test_http_exact_pair_roi_and_unmodified_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'source.png'
            pixels = np.zeros((10, 12, 3), dtype=np.uint8)
            pixels[:, :6] = [255, 255, 255]
            pixels[:, 6:] = [60, 80, 100]
            self.assertTrue(cv2.imwrite(str(path), pixels))
            before = hashlib.sha256(path.read_bytes()).hexdigest()
            ev = SimpleNamespace(recording=Path(tmp),
                                 image_paths=[path],
                                 pairs=[{'color_index':11, 'color_timestamp':2048}])
            server = ThreadingHTTPServer(('127.0.0.1', 0), handler_for(ev, lighting_analyzer=type(self).analyzer))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f'http://127.0.0.1:{server.server_port}'
            try:
                payload = json.load(urllib.request.urlopen(base + '/api/lighting?i=0'))
                self.assertEqual(payload['source']['sha256'], before)
                self.assertEqual(payload['spatial']['coverage_pixels'], 120)
                self.assertEqual(payload['whole_image']['any_channel_255_pixels'], 60)
                self.assertEqual(payload['evaluation']['verdict'], 'INFO')
                self.assertEqual(payload['pair_index'], 0)
                self.assertEqual(payload['color_timestamp_ticks'], 2048)
                roi = json.load(urllib.request.urlopen(base + '/api/lighting?i=0&x=0&y=0&w=6&h=10'))
                self.assertEqual(roi['regions']['examiner_selection']['pixels'], 60)
                self.assertEqual(roi['regions']['examiner_selection']['all_channels_255_pixels'], 60)
                for bad in ('/api/lighting?i=0&x=11&y=0&w=3&h=2',
                            '/api/lighting?i=0&x=0&y=1&w=0&h=1',
                            '/api/lighting?i=0&x=0&y=1&w=3',
                            '/api/lighting?i=99',
                            '/api/lighting?i=0&x=-1&y=0&w=2&h=2'):
                    with self.assertRaises(urllib.error.HTTPError) as err:
                        urllib.request.urlopen(base + bad)
                    self.assertIn(err.exception.code,(400,404))
                html = urllib.request.urlopen(base + '/').read().decode()
                self.assertIn('tablighting',html)
                self.assertIn('lightingoverlay',html)
                self.assertEqual(before, hashlib.sha256(path.read_bytes()).hexdigest())
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)

    def test_disabled_api_is_unavailable(self):
        ev = SimpleNamespace(recording=Path('.'), image_paths=[], pairs=[])
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler_for(ev))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with self.assertRaises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(f'http://127.0.0.1:{server.server_port}/api/lighting?i=0')
            self.assertEqual(err.exception.code,503)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)

if __name__=='__main__':unittest.main()
