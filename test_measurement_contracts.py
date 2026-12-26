import hashlib,json,tempfile,unittest
from dataclasses import replace
from pathlib import Path
from kinecttrace.governor import independently_reconcile
from kinecttrace.measurement_contracts import (Measurement,ContractError,from_governor,evaluate_claims,audit_governor_report,save_audit)
from test_governor import fixture

class ContractTests(unittest.TestCase):
    def test_typed_metrics_resolve_apparent_disagreement(self):
        with tempfile.TemporaryDirectory() as d:
            run,p,f=fixture(Path(d));a=audit_governor_report(independently_reconcile(run,p,f))
            self.assertEqual(a['status'],'MEASUREMENT_CONTRACT_PASS')
            metrics=a['examiner_measurements']
            self.assertTrue(any(m['metric_id']=='camera_color_sequence_discontinuity_events' and m['value']==2 for m in metrics))
            self.assertTrue(any(m['metric_id']=='optical_archive_index_nonadjacency_events' and m['value']==0 for m in metrics))
    def test_unqualified_gap_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            run,p,f=fixture(Path(d));claims=from_governor(independently_reconcile(run,p,f))
            with self.assertRaisesRegex(ContractError,'Unregistered'):replace(claims[0],metric_id='gaps').validate()
    def test_false_usb_interpretation_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            run,p,f=fixture(Path(d));claims=from_governor(independently_reconcile(run,p,f))
            with self.assertRaisesRegex(ContractError,'Unregistered'):replace(claims[0],metric_id='usb_packet_loss').validate()
    def test_wrong_population_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            run,p,f=fixture(Path(d));claims=from_governor(independently_reconcile(run,p,f))
            with self.assertRaisesRegex(ContractError,'Incorrect domain'):replace(claims[0],population='CONSECUTIVE_OPTICAL_ROI_SAMPLES').validate()
    def test_real_same_metric_conflict_blocks(self):
        with tempfile.TemporaryDirectory() as d:
            run,p,f=fixture(Path(d));claims=from_governor(independently_reconcile(run,p,f))
            altered=replace(claims[0],value=claims[0].value+1,instrument='ExternalFrameTrace')
            result=evaluate_claims([*claims,altered]);self.assertEqual(result['status'],'BLOCK_EXAMINER_PUBLICATION')
    def test_source_tampering_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            run,p,f=fixture(Path(d));r=independently_reconcile(run,p,f)
            path=run/'kinect/rgb_evidence/frames.ndjson';path.write_bytes(path.read_bytes()+b' ')
            with self.assertRaisesRegex(ContractError,'SOURCE_INDEX_SHA256_MISMATCH'):audit_governor_report(r)
    def test_governor_contradiction_blocks(self):
        with tempfile.TemporaryDirectory() as d:
            run,p,f=fixture(Path(d));p['window_measurements'][0]['temporal_forehead']['archived_delivered_frame_gap_count']=99
            r=independently_reconcile(run,p,f)
            with self.assertRaisesRegex(ContractError,'not cleared'):from_governor(r)
    def test_read_only_output_gate(self):
        with tempfile.TemporaryDirectory() as d:
            run,p,f=fixture(Path(d));a=audit_governor_report(independently_reconcile(run,p,f))
            with self.assertRaises(ContractError):save_audit(a,run/'out.json',evidence_root=run)
            output=Path(d)/'report.json';save_audit(a,output,evidence_root=run)
            with self.assertRaises(ContractError):save_audit(a,output,evidence_root=run)
    def test_wrong_clock_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            run,p,f=fixture(Path(d));claims=from_governor(independently_reconcile(run,p,f))
            with self.assertRaisesRegex(ContractError,'clock'):replace(claims[0],clock_domain='SENSOR_EXPOSURE').validate()
if __name__=='__main__':unittest.main(verbosity=2)
