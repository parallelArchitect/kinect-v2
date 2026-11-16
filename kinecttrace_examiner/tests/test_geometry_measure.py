"""Full-original-vertex geometry accuracy and evidence-integrity tests."""
import hashlib
import json
import math
import struct
import tempfile
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from kinecttrace_examiner.geometry_measure import measure, read_original_xyz
from kinecttrace_examiner.server import handler_for


def make_ply(path, *, binary=True):
    # 101 vertices; preview limit 10 means original index 11 is skipped.
    points = [(float(i%10)*.01,float(i//10)*.01,2.) for i in range(100)]
    points.append((.05,.05,2.08))
    head = ('ply\nformat '+('binary_little_endian' if binary else 'ascii')+' 1.0\n'
            'element vertex 101\nproperty float x\nproperty float y\nproperty float z\nend_header\n')
    if binary:
        path.write_bytes(head.encode()+b''.join(struct.pack('<fff',*p) for p in points))
    else:
        path.write_text(head+''.join('%r %r %r\n'%p for p in points))
    return points


class GeometryMeasurements(unittest.TestCase):
    def test_full_resolution_distance_and_provenance(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'evidence.ply'; make_ply(p)
            digest=hashlib.sha256(p.read_bytes()).hexdigest()
            result=measure(p,method='distance',indices=[0,11],expected_sha256=digest)
            self.assertEqual(result['original_vertex_indices'],[0,11])
            self.assertEqual(result['valid_original_vertices'],101)
            self.assertAlmostEqual(result['distance_mm'],math.sqrt(2)*10,places=5)
            self.assertEqual(digest,hashlib.sha256(p.read_bytes()).hexdigest())
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                measure(p,method='distance',indices=[0,11],expected_sha256='0'*64)
            with self.assertRaises(ValueError):
                measure(p,method='distance',indices=[100000,11],expected_sha256=digest)

    def test_plane_tilt_residual_and_surface_spacing(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'evidence.ply'; make_ply(p, binary=False)
            digest=hashlib.sha256(p.read_bytes()).hexdigest()
            plane=measure(p,method='plane',indices=[55],expected_sha256=digest,radius_m=.3)
            self.assertEqual(plane['neighborhood_vertices'],101)
            self.assertLess(plane['rms_orthogonal_residual_m'],.01)
            self.assertAlmostEqual(abs(plane['normal_xyz'][2]),1,delta=.1)
            surface=measure(p,method='surface',indices=[55],expected_sha256=digest,radius_m=.3)
            self.assertEqual(surface['neighborhood_vertices'],101)
            self.assertGreater(surface['nearest_neighbor_m']['median'],0)
            self.assertLess(surface['nearest_neighbor_m']['median'],.02)
            with self.assertRaises(ValueError):
                measure(p,method='surface',indices=[55],expected_sha256=digest,radius_m=-1)

    def test_rejected_nonfinite_and_negative_z(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'evidence.ply'
            head='ply\nformat ascii 1.0\nelement vertex 4\nproperty float x\nproperty float y\nproperty float z\nend_header\n'
            p.write_text(head+'0 0 1\n1 0 1\nnan 0 1\n1 1 -1\n')
            xyz,ind,_=read_original_xyz(p)
            self.assertEqual(ind.tolist(),[0,1])
            digest=hashlib.sha256(p.read_bytes()).hexdigest()
            with self.assertRaisesRegex(ValueError, 'valid'):
                measure(p,method='distance',indices=[0,2],expected_sha256=digest)

    def test_http_exact_pair_and_stale_hash(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'evidence.ply'; make_ply(p)
            digest=hashlib.sha256(p.read_bytes()).hexdigest()
            class Evidence:
                recording=Path(t)
                pairs=[{'depth_timestamp':123}]
                cloud_paths={0:p}
            server=ThreadingHTTPServer(('127.0.0.1',0),handler_for(Evidence()))
            worker=Thread(target=server.serve_forever,daemon=True);worker.start()
            base='http://127.0.0.1:'+str(server.server_port)
            try:
                u=base+'/api/geometry/measure?i=0&method=distance&vertices=0,11&sha256='+digest
                result=json.load(urllib.request.urlopen(u,timeout=10))
                self.assertEqual(result['pair_index'],0)
                self.assertEqual(result['source_sha256'],digest)
                for bad in [u.replace('i=0','i=1'),u.replace(digest,'0'*64)]:
                    with self.assertRaises(urllib.error.HTTPError):
                        urllib.request.urlopen(bad,timeout=10)
            finally:
                server.shutdown();server.server_close();worker.join(timeout=5)

if __name__=='__main__':unittest.main()
