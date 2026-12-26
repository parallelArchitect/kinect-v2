import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from kinecttrace.governor import independently_reconcile, EvidenceContractError, write_report

BASE=1_000_000_000_000

def fixture(root):
    run=root/'synthetic_run'; base=run/'kinect/rgb_evidence';base.mkdir(parents=True)
    # Frames indices 0..3 are continuous. Camera color sequence IDs skip 101/102
    # and 104, so apparent sequence gaps are NOT archive-index gaps.
    seq=[100,103,105,106]
    times=[BASE,BASE+1_000_000_000,BASE+3_305_980_500,BASE+4_305_980_500]
    entries=[{'index':i,'byte_offset':i*4,'bytes':4,'color_seq':s,
              'capture_return_monotonic_ns':times[i],'sha256_bgra':hashlib.sha256(bytes([i])*4).hexdigest()}
             for i,s in enumerate(seq)]
    (base/'color_bgra.frames').write_bytes(b''.join(bytes([i])*4 for i in range(4)))
    idx=base/'frames.ndjson';idx.write_text(''.join(json.dumps(x)+'\n' for x in entries))
    (base/'manifest.json').write_text(json.dumps({'status':'COMPLETE','frames':4,'bytes_per_frame':4,
        'index_sha256':hashlib.sha256(idx.read_bytes()).hexdigest()}))
    opt=run/'kinect/heart_rgb_synthetic.jsonl'
    opt.write_text(''.join(json.dumps({'event':'roi_sample','color_seq':seq[i],
          'monotonic_s':times[i]/1e9,'regions':{'forehead':{'roi_xywh':[0,0,1,1]}}})+'\n' for i in range(4)))
    frame={'recording':run.name,'source_frame_index_sha256':hashlib.sha256(idx.read_bytes()).hexdigest(),
           'rgb_frames_archived':4,'color_sequence_gap_count':2,'color_sequence_ids_skipped':3,
           'host_interarrival_ms_max':2305.9805}
    end=times[-1]+50_000_000
    pulse={'run':run.name,'window_measurements':[
       {'window':1,'source_window_end_monotonic_ns':end,
        'temporal_forehead':{'archived_delivered_frame_gap_count':0}}],
       'pulse_trace_spectral_review':{'forehead_green_findings':[{'delta_bpm':-43.2,
          'after':{'time_s':end/1e9}}]}}
    return run,pulse,frame

class TestGovernor(unittest.TestCase):
    def test_different_domains_resolve_without_false_conflict(self):
        with tempfile.TemporaryDirectory() as d:
            run,p,f=fixture(Path(d))
            r=independently_reconcile(run,p,f)
            self.assertEqual(r['status'],'SOURCE_RECONCILIATION_PASS')
            self.assertEqual(r['counts']['color_sequence_discontinuities'],2)
            self.assertEqual(r['counts']['skipped_color_sequence_ids'],3)
            self.assertEqual(r['window_reconciliation'][0]['optical_sample_archive_index_nonadjacency_events'],0)
            self.assertEqual(r['window_reconciliation'][0]['color_sequence_discontinuity_events'],2)
            self.assertEqual(r['green_transitions'][0]['aligned_window'],1)
            self.assertAlmostEqual(r['counts']['largest_host_interarrival_ms'],2305.9805)
    def test_true_same_metric_contradiction(self):
        with tempfile.TemporaryDirectory() as d:
            run,p,f=fixture(Path(d));p['window_measurements'][0]['temporal_forehead']['archived_delivered_frame_gap_count']=255
            r=independently_reconcile(run,p,f)
            self.assertEqual(r['status'],'SOURCE_CONTRADICTION_DETECTED')
            self.assertEqual(r['same_metric_contradictions'][0]['reported'],255)
    def test_modified_index_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            run,p,f=fixture(Path(d)); idx=run/'kinect/rgb_evidence/frames.ndjson'
            idx.write_text(idx.read_text().replace('"color_seq": 100','"color_seq": 99'))
            with self.assertRaises(EvidenceContractError): independently_reconcile(run,p,f)
    def test_frame_count_claim_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            run,p,f=fixture(Path(d));f['color_sequence_gap_count']=1
            with self.assertRaises(EvidenceContractError):independently_reconcile(run,p,f)
    def test_prior_correlation_contract(self):
        with tempfile.TemporaryDirectory() as d:
            run,p,f=fixture(Path(d))
            old={'recording':run.name,'pulse_windows':[{'window':1,'delivered_rgb_sequence_discontinuities_in_window':2}]}
            self.assertEqual(independently_reconcile(run,p,f,prior_correlation=old)['status'],'SOURCE_RECONCILIATION_PASS')
            old['pulse_windows'][0]['delivered_rgb_sequence_discontinuities_in_window']=0
            self.assertEqual(independently_reconcile(run,p,f,prior_correlation=old)['status'],'SOURCE_CONTRADICTION_DETECTED')
    def test_reconciliation_uses_codec_aware_validator(self):
        """Protect the existing raw/ZSTD dispatch integration."""
        from kinecttrace import governor
        with tempfile.TemporaryDirectory() as d:
            run, pulse, frame = fixture(Path(d))
            with patch.object(governor, '_validate_recording_index',
                              wraps=governor._validate_recording_index) as validator:
                report = independently_reconcile(run, pulse, frame)
            self.assertEqual(report['status'], 'SOURCE_RECONCILIATION_PASS')
            validator.assert_called_once()

    def test_unsupported_storage_codec_fails_closed(self):
        """Do not silently treat an unsupported codec as raw RGB."""
        with tempfile.TemporaryDirectory() as d:
            run, pulse, frame = fixture(Path(d))
            manifest = run / 'kinect/rgb_evidence/manifest.json'
            metadata = json.loads(manifest.read_text())
            metadata['storage_codec'] = 'unknown-test-codec'
            manifest.write_text(json.dumps(metadata))
            with self.assertRaisesRegex(EvidenceContractError, 'Unsupported RGB storage codec'):
                independently_reconcile(run, pulse, frame)

    def test_originals_never_written(self):
        with tempfile.TemporaryDirectory() as d:
            run,p,f=fixture(Path(d));r=independently_reconcile(run,p,f)
            with self.assertRaises(EvidenceContractError):write_report(r,run/'derived.json',original_run=run)
            out=write_report(r,Path(d)/'new/report.json',original_run=run)
            self.assertTrue(out.is_file())
            with self.assertRaises(EvidenceContractError):write_report(r,out,original_run=run)

if __name__=='__main__':unittest.main(verbosity=2)
