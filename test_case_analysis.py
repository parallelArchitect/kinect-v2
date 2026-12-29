import json
import tempfile
import unittest
from pathlib import Path
from test_governor import fixture
from kinecttrace.workflow import examine_and_publish
from kinecttrace.case_analysis import compare_cases, render_text, publish, CaseError

class CaseTests(unittest.TestCase):
    def make(self,root,label,err):
        path=root/label;path.mkdir()
        run,pulse,frame=fixture(path)
        run.rename(path/label)
        run=path/label
        pulse['run']=label;frame['recording']=label
        pulse['window_measurements'][0].update({'abs_error_bpm':err,'kinect_bpm':88+err,'vibeat_window_mean_bpm':88})
        out=root/(label+'_gov.json')
        examine_and_publish(run,pulse,frame,output=out)
        return run,pulse,out,out.with_name(out.stem+'.examiner.json')

    def test_comparison_and_findings(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);a,pa,ga,ea=self.make(root,'A',20);b,pb,gb,eb=self.make(root,'B',1)
            report=compare_cases(a,ga,ea,pa,b,gb,eb,pb)
            self.assertEqual(report['recordings']['A']['pulse']['window_mean_absolute_error_bpm'],20)
            self.assertTrue(any(x['id']=='SEQUENCE_EQUAL' for x in report['findings']))
            self.assertTrue(any(x['id']=='ROOT_CAUSE' and x['classification']=='UNDETERMINED' for x in report['findings']))
            self.assertEqual(report['instrument_coverage']['native_usb_transfers'],'NOT_OBSERVED')
            self.assertIn('20.000 vs B 1.000',render_text(report))
            dest=publish(report,root/'case.json',[a,b]);self.assertTrue(dest.exists());self.assertTrue(dest.with_suffix('.txt').exists())
    def test_tampered_examiner_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);a,pa,ga,ea=self.make(root,'A',20);b,pb,gb,eb=self.make(root,'B',1)
            obj=json.loads(ea.read_text());obj['measurements'][0]['value']=999;ea.write_text(json.dumps(obj))
            with self.assertRaisesRegex(CaseError,'Published measurements differ'):
                compare_cases(a,ga,ea,pa,b,gb,eb,pb)
    def test_tampered_governor_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);a,pa,ga,ea=self.make(root,'A',20);b,pb,gb,eb=self.make(root,'B',1)
            ga.write_text(ga.read_text()+' ')
            with self.assertRaisesRegex(CaseError,'hash mismatch'):
                compare_cases(a,ga,ea,pa,b,gb,eb,pb)
    def test_pulse_window_mismatch_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);a,pa,ga,ea=self.make(root,'A',20);b,pb,gb,eb=self.make(root,'B',1)
            pb['window_measurements'][0]['source_window_end_monotonic_ns']+=1
            with self.assertRaisesRegex(CaseError,'clock mismatch'):
                compare_cases(a,ga,ea,pa,b,gb,eb,pb)
    def test_no_overwrite_or_original_writes(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);a,pa,ga,ea=self.make(root,'A',20);b,pb,gb,eb=self.make(root,'B',1)
            report=compare_cases(a,ga,ea,pa,b,gb,eb,pb)
            with self.assertRaisesRegex(CaseError,'original evidence'):publish(report,a/'bad.json',[a,b])
            out=root/'result.json';publish(report,out,[a,b])
            with self.assertRaisesRegex(CaseError,'overwrite'):publish(report,out,[a,b])
    def test_no_reference_does_not_invent_accuracy(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);a,pa,ga,ea=self.make(root,'A',20);b,pb,gb,eb=self.make(root,'B',1)
            pa['window_measurements'][0].pop('abs_error_bpm')
            report=compare_cases(a,ga,ea,pa,b,gb,eb,pb)
            self.assertIsNone(report['recordings']['A']['pulse']['window_mean_absolute_error_bpm'])
            self.assertEqual(report['recordings']['A']['pulse']['reference_missing_windows'],1)

if __name__=='__main__':unittest.main()
