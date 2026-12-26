import json
import tempfile
import unittest
from pathlib import Path

from test_governor import fixture
from kinecttrace.workflow import examine_and_publish
from kinecttrace.measurement_contracts import ContractError
from kinecttrace.governor import EvidenceContractError


class WorkflowTests(unittest.TestCase):
    def test_acceptance_and_source_immutability(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);run,p,f=fixture(root)
            snapshot={str(x):x.read_bytes() for x in run.rglob('*') if x.is_file()}
            out=root/'reports/governed.json'
            result=examine_and_publish(run,p,f,output=out)
            self.assertEqual(result['status'],'CORE_EXAMINER_PUBLICATION_PASS')
            accepted=json.loads(out.with_name('governed.examiner.json').read_text())
            self.assertEqual(accepted['status'],'ACCEPTED_MEASUREMENTS_ONLY')
            self.assertEqual(accepted['claim_count'],result['verified_claims'])
            self.assertEqual(snapshot,{str(x):x.read_bytes() for x in run.rglob('*') if x.is_file()})
            self.assertEqual(accepted['same_metric_contradictions'],[])
            self.assertFalse(any('usb_packet_loss' in x['metric_id'] for x in accepted['measurements']))
    def test_genuine_disagreement_prevents_publication(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);run,p,f=fixture(root)
            p['window_measurements'][0]['temporal_forehead']['archived_delivered_frame_gap_count']=99
            out=root/'reported.json'
            with self.assertRaisesRegex(ContractError,'CORE_RECONCILIATION_BLOCKED'):
                examine_and_publish(run,p,f,output=out)
            self.assertFalse(out.exists());self.assertFalse((root/'reported.examiner.json').exists())
    def test_corruption_prevents_publication(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);run,p,f=fixture(root)
            idx=run/'kinect/rgb_evidence/frames.ndjson';idx.write_bytes(idx.read_bytes()+b' ')
            with self.assertRaises(EvidenceContractError):
                examine_and_publish(run,p,f,output=root/'report.json')
            self.assertFalse((root/'report.examiner.json').exists())
    def test_source_directory_protected(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);run,p,f=fixture(root)
            with self.assertRaisesRegex(ContractError,'OUTPUT_WITHIN_ORIGINAL_EVIDENCE'):
                examine_and_publish(run,p,f,output=run/'report.json')
    def test_existing_report_not_replaced(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);run,p,f=fixture(root)
            out=root/'report.json';out.write_text('KEEP')
            with self.assertRaisesRegex(ContractError,'REFUSING_TO_OVERWRITE'):
                examine_and_publish(run,p,f,output=out)
            self.assertEqual(out.read_text(),'KEEP')
    def test_prior_correlation_mismatch_blocks(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);run,p,f=fixture(root)
            prior={'recording':run.name,'pulse_windows':[{'window':1,'delivered_rgb_sequence_discontinuities_in_window':100}]}
            with self.assertRaisesRegex(ContractError,'CORE_RECONCILIATION_BLOCKED'):
                examine_and_publish(run,p,f,output=root/'report.json',prior_correlation=prior)

if __name__=='__main__': unittest.main(verbosity=2)
