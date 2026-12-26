import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kinecttrace.core import CoreError, INSTRUMENTS, _validate_sources, examine_case


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.a = self.root / 'sourceA'; self.b = self.root / 'sourceB'
        self.a.mkdir(); self.b.mkdir()
        self.out = self.root / 'out' / 'report.json'

    def test_existing_output_blocks(self):
        self.out.parent.mkdir()
        self.out.write_text('original')
        with self.assertRaises(CoreError):
            _validate_sources(self.a, self.b, self.out)
        self.assertEqual(self.out.read_text(), 'original')

    def test_source_output_blocks(self):
        with self.assertRaises(CoreError):
            _validate_sources(self.a, self.b, self.a / 'result.json')

    def test_distinct_recordings_required(self):
        with self.assertRaises(CoreError):
            _validate_sources(self.a, self.a, self.out)

    def test_registry_is_explicit(self):
        self.assertEqual([x.name for x in INSTRUMENTS][:2], ['PulseTrace', 'FrameTrace'])
        self.assertTrue(all(x.required for x in INSTRUMENTS))

    def test_failed_instrument_does_not_publish(self):
        with patch('kinecttrace_pulse_api.examine_pulse_recording', side_effect=ValueError('bad source')):
            with self.assertRaises(ValueError):
                examine_case(self.a, self.b, output=self.out)
        self.assertFalse(self.out.exists())

    def test_successful_guarded_pipeline(self):
        import kinecttrace.core as c
        import kinecttrace_pulse_api
        with patch.object(kinecttrace_pulse_api, 'examine_pulse_recording', side_effect=[{'run':'sourceA'}, {'run':'sourceB'}]), \
             patch.object(kinecttrace_pulse_api, 'examine_frame_recording', side_effect=[{'recording':'sourceA'}, {'recording':'sourceB'}]), \
             patch.object(c, 'examine_and_publish', side_effect=lambda run,p,f,output,**k: self._mock_governed(run,output)), \
             patch.object(c, 'compare_cases', return_value={'schema':'case'}), \
             patch.object(c, 'assemble', return_value={'findings':[{'id':'F1'}], 'summary':{'A':{'verified_claims':7},'B':{'verified_claims':9}}, 'status':'CAUSE_UNDETERMINED'}), \
             patch.object(c, 'publish', side_effect=self._mock_publish):
            result=examine_case(self.a, self.b, output=self.out)
        self.assertEqual(result['verified_claims'],16)
        self.assertEqual(result['findings'],1)
        self.assertTrue(self.out.exists())
        self.assertEqual(json.loads(self.out.read_text())['core_execution']['source_write_policy'],'READ_ONLY')

    def _mock_governed(self,run,output):
        output.write_text('{}')
        exam=output.with_name(output.stem+'.examiner.json');exam.write_text('{}')
        return {'status':'CORE_EXAMINER_PUBLICATION_PASS','governor_report':str(output),'examiner_report':str(exam)}

    def _mock_publish(self,report,dest,runs):
        dest.parent.mkdir(exist_ok=True,parents=True)
        dest.write_text(json.dumps(report))
        dest.with_suffix('.html').write_text('report')
        dest.with_suffix('.txt').write_text('report')
        return [dest,dest.with_suffix('.html'),dest.with_suffix('.txt')]

if __name__ == '__main__':unittest.main()
