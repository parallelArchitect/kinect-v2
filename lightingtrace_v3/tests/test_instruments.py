import json
import tempfile
import unittest
from pathlib import Path
import numpy as np
import cv2
from lightingtrace.instruments import measure_rgb,spatial_tiles,measure_ir,measure_timeline,evaluate_rgb
from lightingtrace.evidence_api import examine_image,examiner_selection,render_professional_report
from lightingtrace.pro import main

class IndependentInstruments(unittest.TestCase):
    def test_pixel_evidence_and_region(self):
        a=np.array([[[0,255,12],[255,255,255]],[[10,20,30],[2,3,4]]],dtype=np.uint8)
        x=measure_rgb(a,{'bright':(1,0,1,1)})
        self.assertEqual(x['whole_image']['any_channel_255_pixels'],2)
        self.assertEqual(x['whole_image']['all_channels_255_pixels'],1)
        self.assertEqual(x['whole_image']['any_channel_zero_pixels'],1)
        self.assertEqual(sum(x['whole_image']['luma_histogram_256']),4)
        self.assertEqual(x['regions']['bright']['pixels'],1)
        self.assertEqual(x['regions']['bright']['all_channels_255_pixels'],1)
    def test_tiles_cover_edges_without_made_up_values(self):
        a=np.zeros((3,5,3),dtype=np.uint8)
        a[:,4,:]=255
        t=spatial_tiles(a,2)
        self.assertEqual(t['grid_wh'],[3,2])
        self.assertEqual(t['coverage_pixels'],15)
        self.assertEqual(sum(q['pixels'] for q in t['tiles']),15)
        self.assertEqual(t['tiles'][2]['mean'],255)
    def test_no_threshold_no_warn(self):
        a=np.full((4,4,3),255,dtype=np.uint8)
        m=measure_rgb(a)
        v=evaluate_rgb(m)
        self.assertEqual(v['verdict'],'INFO')
        self.assertTrue(all(r['level']=='INFO' for r in v['rules']))
        v=evaluate_rgb(m,config={'max_clipped_fraction':.5})
        self.assertEqual(v['verdict'],'WARN')
    def test_ir_native_and_independent_coordinates(self):
        ir=np.array([[0,1024],[65535,222]],dtype=np.uint16)
        r=measure_ir(ir)
        self.assertEqual(r['whole_image']['max'],65535)
        self.assertEqual(r['dtype'],'uint16')
        self.assertIn('UNDETERMINED',r['saturation'])
        with self.assertRaises(ValueError):
            measure_ir(np.array([[-1]]))
    def test_timing_no_invention(self):
        t=measure_timeline([(1,12),(1.2,14),(1.5,16)])
        self.assertEqual(t['sample_count'],3)
        self.assertAlmostEqual(t['intervals_s']['max'],.3)
        with self.assertRaises(ValueError):
            measure_timeline([(1,2),(1,3)])
    def test_invalid_roi_rejected(self):
        with self.assertRaises(ValueError):
            measure_rgb(np.zeros((5,5,3),dtype=np.uint8),{'bad':(4,4,2,2)})
    def test_end_to_end_and_source_unchanged(self):
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'source.png'
            rgb=np.zeros((8,8,3),dtype=np.uint8);rgb[:4,:,:]=230
            cv2.imwrite(str(p),cv2.cvtColor(rgb,cv2.COLOR_RGB2BGR))
            b=p.read_bytes()
            r=examine_image(p,regions={'wall':(0,0,8,4)},tile_size=3)
            self.assertEqual(r['source']['sha256'],hashlib.sha256(b).hexdigest())
            self.assertEqual(r['spatial']['coverage_pixels'],64)
            self.assertEqual(r['rgb']['regions']['wall']['pixels'],32)
            self.assertIn('OBSERVATIONAL',render_professional_report(r))
            self.assertEqual(p.read_bytes(),b)
            e=examiner_selection(p,{'panel':[0,4,8,4]})
            self.assertEqual(e['regions']['panel']['luma_mean'],0)
            out=Path(d)/'derived'
            self.assertEqual(main(['--image',str(p),'--roi','panel=0,4,8,4',
                '--output-dir',str(out),'--tile-size','3']),0)
            for name in ('lighting_report.txt','lighting_report.json','spatial_map.png','histogram.png'):
                self.assertTrue((out/name).is_file(),name)
            report=json.loads((out/'lighting_report.json').read_text())
            self.assertEqual(report['rgb']['whole_image']['pixels'],64)
            self.assertEqual(p.read_bytes(),b)
    def test_explicit_ir_file(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'rgb.png'; ir=Path(d)/'ir.png'
            cv2.imwrite(str(p),np.zeros((4,4,3),dtype=np.uint8))
            cv2.imwrite(str(ir),np.array([[123,2048],[0,65535]],dtype=np.uint16))
            x=examine_image(p,ir_path=ir)
            self.assertEqual(x['ir']['measurements']['dtype'],'uint16')
            self.assertEqual(x['ir']['measurements']['whole_image']['max'],65535)

if __name__=='__main__':unittest.main()
