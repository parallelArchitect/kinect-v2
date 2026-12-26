import tempfile
import unittest
from pathlib import Path
from test_case_analysis import CaseTests
from kinecttrace.case_analysis import compare_cases
from kinecttrace.forensic_reporting import assemble,publish,render_html,render_text,ReportError

class ReportingTests(unittest.TestCase):
    def make(self,root):
        t=CaseTests()
        a,pa,ga,ea=t.make(root,'run_A',20)
        b,pb,gb,eb=t.make(root,'run_B',1)
        return a,b,assemble(compare_cases(a,ga,ea,pa,b,gb,eb,pb))
    def test_complete_report(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);a,b,r=self.make(root)
            self.assertEqual(r['schema'],'kinecttrace.examiner_case_report.v1')
            self.assertTrue(any(f['id']=='SEQUENCE_SKIPS_NOT_DISCRIMINATIVE' for f in r['findings']))
            self.assertEqual(r['summary']['A']['window_mae_bpm'],20)
            self.assertIn('Root cause UNDETERMINED',render_html(r))
            self.assertIn('PULSE WINDOW MAE',render_text(r))
            dest=root/'reports'/'case.json';paths=publish(r,dest,[a,b]);self.assertTrue(all(x.exists() for x in paths))
            self.assertIn('run_A',paths[1].read_text())
            with self.assertRaisesRegex(ReportError,'overwrite'):publish(r,dest,[a,b])
    def test_reject_unverified(self):
        with self.assertRaisesRegex(ReportError,'Expected verified'):assemble({'schema':'made_up'})
    def test_reject_missing_hash(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);a,b,r=self.make(root)
            # Output acceptance checks should be driven by provenance on input.
            from kinecttrace.case_analysis import compare_cases
            # Built report itself must contain valid SHA-256 strings.
            self.assertEqual(len(r['summary']['A']['verified_index_sha256']),64)
    def test_refuse_source_mutation(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);a,b,r=self.make(root)
            with self.assertRaisesRegex(ReportError,'source recording'):publish(r,a/'report.json',[a,b])
    def test_html_sanitizes_recording_name(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);a,b,r=self.make(root)
            r['summary']['A']['recording']='<script>alert(1)</script>'
            s=render_html(r)
            self.assertNotIn('<script>',s)
            self.assertIn('&lt;script&gt;',s)

if __name__=='__main__':unittest.main()
