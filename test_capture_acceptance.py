from pathlib import Path
import json
from kinecttrace import _capture_acceptance as ca
from kinecttrace import acquisition as ac
from kinecttrace._full_capture_contract import audit


def test_missing_joint_fails(tmp_path):
    assert ca.finalize(tmp_path, 0) is False
    assert not (tmp_path/'kinecttrace_acceptance.json').exists()


def test_nonzero_supervisor_fails(tmp_path):
    assert ca.finalize(tmp_path, 2) is False


def test_gap_contract_fails(tmp_path):
    session = tmp_path/'joint_test'
    root = session/'kinect/rgb_evidence'
    root.mkdir(parents=True)
    journal = tmp_path/'journals'; journal.mkdir()
    (root/'manifest.json').write_text(json.dumps({'status':'COMPLETE','frames':2,'calibration':{}}))
    (root/'frames.ndjson').write_text('\n'.join(json.dumps(dict(color_seq=i,depth_seq=i,ir_seq=i)) for i in (1,3)))
    report = audit(session, journal, archive_result=({},False))
    assert report['status']=='FAIL'
    assert report['source_sequence_holes']==dict(color_seq=1,depth_seq=1,ir_seq=1)


def test_summary_never_accepts_unverified(tmp_path, monkeypatch):
    from kinecttrace import hardware_core
    session = tmp_path/'joint_test'; session.mkdir()
    log = session/'capture.jsonl'; log.touch()
    (session/'manifest.json').write_text(json.dumps(dict(kinect_exit_code=0, s5w_valid_packets_observed=1,serial_errors=[],kinect_logs=[str(log)])))
    monkeypatch.setattr(hardware_core,'examine_hardware_session',lambda _: {'status':'ACQUISITION_UNVERIFIED'})
    assert ac._kinecttrace_record_summary(tmp_path,0,[session]) is False
    monkeypatch.setattr(hardware_core,'examine_hardware_session',lambda _: {'status':'EVIDENCE_VALIDATED'})
    assert ac._kinecttrace_record_summary(tmp_path,0,[session]) is False
    assert ac._kinecttrace_record_summary(tmp_path,0,[session],accepted=True) is True
    monkeypatch.setattr(hardware_core,'examine_hardware_session',lambda _: {'status':'ACQUISITION_UNVERIFIED'})
    assert ac._kinecttrace_record_summary(tmp_path,0,[session],accepted=True) is False
