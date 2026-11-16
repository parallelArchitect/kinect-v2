"""Regression tests for actual depth, existing PLY, provenance and HTTP adapter."""
import base64
import csv
import json
import math
import os
import stat
import struct
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from kinecttrace_examiner import Evidence, read_ply
from kinecttrace_examiner.depth import (FRAME_BYTES, WIDTH, HEIGHT, get_cached,
                                        manifest_for, path_for, render_depth, sample, sha, export_depth)
from kinecttrace_examiner.server import handler_for
from kinecttrace_examiner.evidence import sha256


class ViewerOrientation(unittest.TestCase):
    """Kinect camera +Y is downward, matching HTML canvas +Y."""

    def test_projection_is_camera_down_without_mutating_xyz(self):
        import re
        import shutil
        import subprocess
        from kinecttrace_examiner.interface import HTML

        m = re.search(r'function projectCloudToCanvas\([^\n]+', HTML)
        self.assertIsNotNone(m, 'Shared browser projection function missing')
        self.assertIn('projectCloudToCanvas(xx,yy,w,h,scale)', HTML,
                      'Renderer must use tested projection function')
        self.assertNotIn('py=h/2-yy*scale', HTML)
        if shutil.which('node') is None:
            self.skipTest('Node unavailable: browser projection logic not executed')
        code = m.group(0) + "\n" + """
const assert = require('node:assert/strict');
const w=900,h=560,s=100;
const center=projectCloudToCanvas(0,0,w,h,s);
const down=projectCloudToCanvas(0,1,w,h,s);
const up=projectCloudToCanvas(0,-1,w,h,s);
const right=projectCloudToCanvas(1,0,w,h,s);
assert.deepEqual(center,[450,280]);
assert.deepEqual(down,[450,380]);
assert.deepEqual(up,[450,180]);
assert.deepEqual(right,[550,280]);
"""
        subprocess.run(['node', '-e', code], check=True, capture_output=True, text=True)


class Formats(unittest.TestCase):
    def test_binary_ply_original_color_and_bounds(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / 'cloud.ply'
            p.write_bytes(b'ply\nformat binary_little_endian 1.0\nelement vertex 3\n'
                          b'property float x\nproperty float y\nproperty float z\n'
                          b'property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n' +
                          struct.pack('<fffBBB', .1, .2, 2., 10, 20, 30) +
                          struct.pack('<fffBBB', .3, .4, 3., 40, 50, 60) +
                          struct.pack('<fffBBB', .2, .4, -1., 70, 80, 90))
            c = read_ply(p)
            self.assertEqual(c['total_vertices'], 3)
            self.assertEqual(c['valid_positive_z_vertices'], 2)
            self.assertEqual(c['rgb'], [[10,20,30], [40,50,60]])
            self.assertEqual(c['preview_vertices'], 2)
            self.assertAlmostEqual(c['bounds_xyz_m'][2][1], 3.)
            self.assertEqual(sha256(p), sha(p))

    def test_ascii_and_reject_truncation(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / 'cloud.ply'
            p.write_text('ply\nformat ascii 1.0\nelement vertex 2\n'
                         'property float x\nproperty float y\nproperty float z\nend_header\n'
                         '0 0 2\n1 0 2\n')
            c = read_ply(p, max_preview=1)
            self.assertEqual(c['preview_stride'], 2)
            self.assertEqual(len(c['xyz_m']), 1)
            p.write_text(p.read_text().replace('1 0 2\n',''))
            with self.assertRaises(ValueError): read_ply(p)

    def test_exact_depth_mm_png_and_hash(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t); cache=root/'cache';cache.mkdir()
            f = path_for(cache, 0)
            raw = bytearray(FRAME_BYTES)
            struct.pack_into('<f', raw, 0, 1000.)
            struct.pack_into('<f', raw, 4, 2000.)
            struct.pack_into('<f', raw, 8, float('nan'))
            f.write_bytes(raw)
            doc={'pair_index':0,'depth_timestamp_ticks':123,'source_recording':'/evidence',
                 'format':'kinect_v2_replay_float32_le_mm_512x424', 'depth_sha256':sha(f)}
            manifest_for(cache,0).write_text(json.dumps(doc))
            self.assertEqual(get_cached(cache,0,123,'/evidence'),doc)
            png,stats=render_depth(f)
            self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))
            self.assertEqual(stats['valid_depth_pixels'],2)
            self.assertEqual(sample(f, 0, 0),1000.)
            self.assertEqual(sample(f, 1, 0),2000.)
            self.assertIsNone(sample(f, 2, 0))
            with self.assertRaises(IndexError):sample(f,512,0)
            with self.assertRaises(ValueError):get_cached(cache,0,124,'/evidence')
            f.write_bytes(bytes(FRAME_BYTES))
            with self.assertRaises(ValueError):get_cached(cache,0,123,'/evidence')


    def test_export_once_reuse_and_detect_modified_cache(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);rec=root/'rec';rec.mkdir();cache=root/'cache'
            helper=root/'fake_native_helper.py'
            # Deterministic fake native helper for testing the Python integration
            # contract; NOT a substitute for testing actual libfreenect2 replay.
            helper.write_text('#!/usr/bin/env python3\n'
                              'import pathlib,struct,sys\n'
                              'out=pathlib.Path(sys.argv[3])\n'
                              'out.write_bytes(struct.pack("<f",1567.)+bytes(512*424*4-4))\n')
            helper.chmod(helper.stat().st_mode | stat.S_IXUSR)
            d=export_depth(helper,rec,7,188,cache)
            self.assertEqual(d['depth_timestamp_ticks'],188)
            self.assertEqual(sample(path_for(cache,7),0,0),1567.)
            self.assertEqual(get_cached(cache,7,188,rec),d)
            # Identical request must reuse cache even if helper removed.
            helper.unlink()
            self.assertEqual(export_depth(helper,rec,7,188,cache),d)
            self.assertFalse((rec/'pair_000007.f32').exists())
            with path_for(cache,7).open('r+b') as f:
                f.write(b'xxxx')
            with self.assertRaises(ValueError):
                get_cached(cache,7,188,rec)


class HttpIntegration(unittest.TestCase):
    def test_saved_pair_cloud_depth_and_absence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);rec=root/'recording';rec.mkdir();folder=root/'measurements';folder.mkdir()
            cache=root/'cache';cache.mkdir()
            (rec/'frame.png').write_bytes(base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Xz3kAAAAASUVORK5CYII='))
            dets=[{'index':i,'sequence':100+i,'device_timestamp':200+i,
                   'people':1,'keypoints':[[[0,0,.9]]*17]} for i in range(2)]
            (folder/'pose_report.json').write_text(json.dumps({'detections':dets}))
            pairs=[{'color_index':i,'color_path':'frame.png','depth_index':i,
                    'color_timestamp':200+i,'depth_timestamp':300+i} for i in range(2)]
            (folder/'pairing_report.json').write_text(json.dumps({
                'source_recording':str(rec), 'pose_report_sha256':sha256(folder/'pose_report.json'),
                'pairs':pairs}))
            with (folder/'native_xyz.csv').open('w',newline='') as f:
                w=csv.DictWriter(f,fieldnames=['pair_index','joint','valid','match_distance_px','x_depth_m','y_depth_m','z_depth_m']);w.writeheader()
                for i in range(2):
                    for joint in ('left_hip','left_knee','left_ankle','right_hip','right_knee','right_ankle'):
                        w.writerow(dict(pair_index=i,joint=joint,valid='1',match_distance_px=1,
                                        x_depth_m=.2,y_depth_m=.3,z_depth_m=2))
            ply=folder/'native_xyz.csv_pair_0000.ply'
            ply.write_text('ply\nformat ascii 1.0\nelement vertex 1\nproperty float x\nproperty float y\nproperty float z\nend_header\n0 1 2\n')
            raw=bytearray(FRAME_BYTES);struct.pack_into('<f',raw,0,1234.)
            path_for(cache,0).write_bytes(raw)
            manifest_for(cache,0).write_text(json.dumps({'pair_index':0,'depth_timestamp_ticks':300,
                'source_recording':str(rec),'format':'kinect_v2_replay_float32_le_mm_512x424',
                'depth_sha256':sha(path_for(cache,0))}))
            ev=Evidence(folder)
            self.assertTrue(ev.frame(0)['point_cloud_available'])
            self.assertFalse(ev.frame(1)['point_cloud_available'])
            self.assertEqual(ev.cloud(0)['total_vertices'],1)
            server=ThreadingHTTPServer(('127.0.0.1',0),handler_for(ev,depth_cache=cache))
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            base=f'http://127.0.0.1:{server.server_port}'
            try:
                def get(url):return json.load(urllib.request.urlopen(base+url))
                self.assertEqual(get('/api/manifest')['ply_pairs'],[0])
                self.assertEqual(get('/api/cloud?i=0')['xyz_m'],[[0.,1.,2.]])
                with self.assertRaises(urllib.error.HTTPError) as c:
                    urllib.request.urlopen(base+'/api/cloud?i=1')
                self.assertEqual(c.exception.code,404)
                self.assertTrue(get('/api/depth/status?i=0')['available'])
                self.assertFalse(get('/api/depth/status?i=1')['available'])
                self.assertEqual(get('/api/depth/sample?i=0&x=0&y=0')['raw_depth_mm'],1234.)
                self.assertTrue(urllib.request.urlopen(base+'/depth/preview?i=0').read().startswith(b'\x89PNG'))
                request=urllib.request.Request(base+'/api/depth/export?i=0',data=b'',method='POST')
                with self.assertRaises(urllib.error.HTTPError) as c:
                    urllib.request.urlopen(request)
                self.assertEqual(c.exception.code,409)
                self.assertEqual(sha(ply),sha256(ply))
                self.assertEqual(ev.frame(0)['source_image_relative'],'frame.png')
            finally:
                server.shutdown();server.server_close();thread.join(timeout=3)


if __name__=='__main__':unittest.main()
