import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from kinecttrace.evidence_coverage import classify_session, FRAME_BYTES_BGRA_1080P


def session(root, paired=True):
    p = root / 'results' / 'kinect_vibeat_sync' / 'joint_example'
    p.mkdir(parents=True)
    return {'path': str(p), 'reference_status':'REFERENCE_VALID' if paired else 'NOT_AVAILABLE',
      'method_results':[{'region':'forehead','method':'baseline_green','reference_valid_windows':3}] if paired else [],
      'kinect_logs':[{'events':{}}]}


def archive(p, *, manifest_change=None):
    folder=p/'kinect'/'rgb_evidence';folder.mkdir(parents=True)
    index=folder/'frames.ndjson';index.write_text(json.dumps({'index':0,'byte_offset':0,'bytes':FRAME_BYTES_BGRA_1080P,
      'color_seq':23,'capture_return_monotonic_ns':1234,'sha256_bgra':'0'*64})+'\n')
    raw=folder/'color_bgra.frames'
    with raw.open('wb') as f:f.truncate(FRAME_BYTES_BGRA_1080P)
    meta={'status':'COMPLETE','failed_writes':0,'frames':1,'bytes_per_frame':FRAME_BYTES_BGRA_1080P,
         'index_sha256':hashlib.sha256(index.read_bytes()).hexdigest()}
    if manifest_change:meta.update(manifest_change)
    (folder/'manifest.json').write_text(json.dumps(meta))
    return folder


class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)

    def test_scored_no_rgb_is_optical_only(self):
        s=session(self.root)
        r=classify_session(s)
        self.assertEqual(r['category'],'OPTICAL_AND_REFERENCE_ONLY')
        self.assertEqual(r['camera']['rgb']['status'],'NOT_PRESERVED')

    def test_missing_reference_incomplete(self):
        s=session(self.root,False)
        self.assertEqual(classify_session(s)['category'],'INCOMPLETE_FOR_REFERENCE_ACCURACY')

    def test_complete_archive_index_not_claim_full_hash(self):
        s=session(self.root); archive(Path(s['path']))
        r=classify_session(s)
        self.assertEqual(r['category'],'CAMERA_AND_REFERENCE_EVIDENCE')
        self.assertEqual(r['camera']['rgb']['status'],'INDEX_AND_SIZE_VERIFIED_RAW_BYTES_NOT_REHASHED')
        self.assertEqual(r['camera']['depth']['status'],'NOT_PRESERVED')
        self.assertEqual(r['camera']['ir']['status'],'NOT_PRESERVED')
        self.assertEqual(r['camera']['metadata']['exposure'],'NOT_ESTABLISHED')
        self.assertEqual(r['camera']['metadata']['camera_color_sequences'],'PRESENT')
        self.assertIsNone(r['camera']['rgb']['sources'][2]['sha256'])

    def test_bad_manifest_prevents_camera_classification(self):
        s=session(self.root);archive(Path(s['path']),manifest_change={'index_sha256':'0'*64})
        r=classify_session(s)
        self.assertEqual(r['category'],'OPTICAL_AND_REFERENCE_ONLY')
        self.assertEqual(r['camera']['rgb']['status'],'ARCHIVE_VALIDATION_FAILED')

    def test_missing_archive_member_not_full(self):
        s=session(self.root);folder=archive(Path(s['path']))
        (folder/'color_bgra.frames').unlink()
        r=classify_session(s)
        self.assertEqual(r['category'],'OPTICAL_AND_REFERENCE_ONLY')
        self.assertEqual(r['camera']['rgb']['status'],'PARTIAL_ARCHIVE')

    def test_unreferenced_archive_still_incomplete_for_accuracy(self):
        s=session(self.root,False);archive(Path(s['path']))
        r=classify_session(s)
        self.assertEqual(r['category'],'INCOMPLETE_FOR_REFERENCE_ACCURACY')
        self.assertTrue(r['camera']['rgb']['status'].startswith('INDEX_AND_SIZE'))

    def test_symlink_rejected(self):
        s=session(self.root);folder=archive(Path(s['path']))
        idx=folder/'frames.ndjson';idx.unlink();idx.symlink_to(folder/'manifest.json')
        with self.assertRaises(ValueError): classify_session(s)

if __name__=='__main__': unittest.main()
