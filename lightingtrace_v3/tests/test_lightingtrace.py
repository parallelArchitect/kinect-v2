import json
from pathlib import Path
import tempfile
import unittest
import numpy as np
import cv2
from lightingtrace import analyze_log, analyze_frame, compare_to_baseline

BASE = {'luma': {'forehead':[90,96], 'cheek_left':[75,80], 'cheek_right':[88,92]},'cheek_balance':[.85,.92], 'drift': {'forehead': 1.0}}

class LightingTraceTests(unittest.TestCase):
    def test_nested_v7_parsing_and_baseline_rules(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'log.jsonl'
            with p.open('w') as f:
                for i in range(30):
                    entry={'event':'roi_sample','monotonic_s': i/15,'color_seq':i,'regions':{
                        'forehead':{'rgb_mean':[70,50,40],'roi_xywh':[0,0,4,4]},
                        'cheek_left':{'rgb_mean':[55,35,30]},
                        'cheek_right':{'rgb_mean':[90,68,58]}}}
                    f.write(json.dumps(entry)+'\n')
            m=analyze_log(p)
            self.assertEqual(m['roi_events'],30)
            self.assertAlmostEqual(m['roi_sample_rate_hz'], 15, places=4)
            self.assertEqual(len(m['regions']),3)
            r=compare_to_baseline(m,BASE)
            self.assertEqual(r['verdict'],'WARN')
            self.assertTrue(any(x['rule']=='R5 brightness' and x['level']=='WARN' for x in r['rules']))
            self.assertTrue(any(x['rule']=='R4 cheek_balance' for x in r['rules']))
            self.assertTrue(any(x['rule']=='R6 temporal_variability' and x['level']=='INFO' for x in r['rules']))
    def test_good_cadence_does_not_mask_bad_balance(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'log.jsonl'
            p.write_text(''.join(json.dumps({'event':'roi_sample','monotonic_s':i/30,
                       'regions':{'forehead':{'rgb_mean':[70,50,40]},
                                  'cheek_left':{'rgb_mean':[55,35,30]},
                                  'cheek_right':{'rgb_mean':[90,68,58]}}})+'\n' for i in range(33)))
            r=compare_to_baseline(analyze_log(p),BASE)
            self.assertTrue(any(x['rule']=='R1 low_rgb_sample_rate' and x['level']=='OK' for x in r['rules']))
            self.assertEqual(r['verdict'],'WARN')
    def test_no_events_reports_bad(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'empty.jsonl'; p.write_text('{"event":"other"}\n')
            self.assertEqual(compare_to_baseline(analyze_log(p))['verdict'],'BAD')
    def test_image_histogram_counts_and_hash(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'img.png'
            a=np.full((20,20,3),128,np.uint8);a[0,0]=[0,0,0];a[0,1]=[255,255,255]
            self.assertTrue(cv2.imwrite(str(p),a))
            m=analyze_frame(p,{'forehead':(0,0,20,20)})
            self.assertEqual(sum(m['whole_image']['luma_histogram_256']),400)
            self.assertEqual(m['regions']['forehead']['luma_zero_count'],1)
            self.assertEqual(m['regions']['forehead']['luma_255_count'],1)
            self.assertEqual(compare_to_baseline(m)['verdict'],'WARN')
    def test_bad_roi_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'img.png'; cv2.imwrite(str(p),np.zeros((5,5,3),np.uint8))
            with self.assertRaises(ValueError): analyze_frame(p,{'x':(10,10,2,2)})
if __name__=='__main__': unittest.main()

class SpatialVisualizationTests(unittest.TestCase):
    def test_full_frame_map_has_exact_coverage_and_provenance(self):
        from lightingtrace.visual import render_spatial_map, render_histogram
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/'rgb.png'
            a=np.zeros((21,33,3),dtype=np.uint8)
            a[:,:11]=[0,0,0]
            a[:,11:]=[255,255,255]
            cv2.imwrite(str(src),a)
            digest_before=hashlib.sha256(src.read_bytes()).hexdigest()
            out=Path(d)/'map.png'
            evidence=render_spatial_map(src,out,{'examiner_1':(0,0,10,10)},tile_size=10)
            self.assertEqual(evidence['coverage_pixels'],21*33)
            self.assertEqual((evidence['grid_rows'], evidence['grid_cols']), (3,4))
            self.assertEqual(evidence['grid_luma_min'],0)
            self.assertEqual(evidence['grid_luma_max'],255)
            self.assertTrue(out.stat().st_size>0)
            self.assertEqual(digest_before,hashlib.sha256(src.read_bytes()).hexdigest())
            hist=Path(d)/'hist.png'
            render_histogram(analyze_frame(src,{'examiner_1':(0,0,10,10)}),hist)
            self.assertTrue(hist.stat().st_size>0)
