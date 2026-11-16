"""Forensic report adapter and examiner HTTP regression tests (synthetic fixtures)."""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock
from kinecttrace_examiner.evidence import sha256
from kinecttrace_examiner.forensic_report import ForensicReport
from kinecttrace_examiner.server import handler_for


def fixture(root):
    root = Path(root)
    (root/'recording').mkdir()
    other = root/'other_recording';other.mkdir()
    log=root/'native.log'
    log.write_text('capture started\n[Info] KINECTTRACE_USB_LOSS_REPORT report=one\ncapture stopped\n')
    idx=root/'recording'/'frames.ndjson'
    idx.write_text('{"type":"depth","sequence":1}\n')
    sources=[{'path':str(f),'sha256':sha256(f),'bytes':f.stat().st_size} for f in (log,idx)]
    obj={'schema':'kinecttrace.recording_forensics.v1','sources':sources,
         'summary':{'report_status':'INTERVAL_COUNTS_RECONCILED','complete_intervals':1},
         'findings':{'parser_reports':{'events':[{'source_line':2,'previous_sequence':30,'reported_lost_packets':1}]},
                     'frame_index':{'streams':{'depth':{'gaps':[{'previous_sequence':30,'next_sequence':32,'missing':1,'previous_index_line':4,'next_index_line':7}]}}},
                     'boundary_evidence':{'missing_ranges':[{'first_missing_sequence':31,'last_missing_sequence':31,'missing_count':1}]}},
         'limitations':['synthetic case; not proof of sensor behavior']}
    report=root/'kinecttrace_integrated_report.json';report.write_text(json.dumps(obj))
    return report,log,idx,other


class ForensicLinkTests(unittest.TestCase):
    def test_report_and_line_source(self):
        with tempfile.TemporaryDirectory() as t:
            p,log,idx,other=fixture(t)
            f=ForensicReport(p,other)
            summary=f.overview()
            self.assertFalse(summary['same_recording'])
            self.assertFalse(summary['automatic_pair_mapping'])
            self.assertEqual(summary['parser_events'][0]['source_line'],2)
            self.assertEqual(summary['depth_gaps'][0]['missing'],1)
            self.assertEqual(summary['unreconciled_ranges'][0]['first_missing_sequence'],31)
            data=f.source_line(2)
            self.assertEqual(data['context'][1]['text'],log.read_text().splitlines()[1])
            self.assertEqual(data['sha256'],sha256(log))
            with self.assertRaises(IndexError):f.source_line(999)
            with self.assertRaises(ValueError):f.source_line(-1)

    def test_tampering_rejected_before_or_after_load(self):
        with tempfile.TemporaryDirectory() as t:
            p,log,idx,other=fixture(t)
            f=ForensicReport(p,other)
            log.write_text(log.read_text()+'unexpected change\n')
            with self.assertRaises(ValueError): f.source_line(2)
            with self.assertRaises(ValueError): ForensicReport(p,other)

    def test_report_change_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            p,log,idx,other=fixture(t)
            f=ForensicReport(p,other)
            p.write_text(p.read_text()+' ')
            with self.assertRaises(ValueError): f.source_line(2)

    def test_http_routes_and_no_report_behavior(self):
        with tempfile.TemporaryDirectory() as t:
            p,log,idx,other=fixture(t)
            e=Mock();e.recording=other
            report=ForensicReport(p,other)
            server=ThreadingHTTPServer(('127.0.0.1',0),handler_for(e,forensic_report=report))
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            base=f'http://127.0.0.1:{server.server_port}'
            try:
                def get(url):return json.load(urllib.request.urlopen(base+url))
                self.assertEqual(get('/api/diagnostics')['summary']['complete_intervals'],1)
                self.assertEqual(get('/api/diagnostics/native-line?line=2')['requested_line'],2)
                for url,expected in [('/api/diagnostics/native-line?line=../../etc/passwd',400),
                                     ('/api/diagnostics/native-line?line=0',400),
                                     ('/api/diagnostics/native-line?line=1000',404)]:
                    with self.assertRaises(urllib.error.HTTPError) as err:
                        urllib.request.urlopen(base+url)
                    self.assertEqual(err.exception.code,expected)
            finally:
                server.shutdown();server.server_close();thread.join(timeout=3)
            server=ThreadingHTTPServer(('127.0.0.1',0),handler_for(e))
            th=threading.Thread(target=server.serve_forever,daemon=True);th.start()
            try:
                with self.assertRaises(urllib.error.HTTPError) as err:
                    urllib.request.urlopen(f'http://127.0.0.1:{server.server_port}/api/diagnostics')
                self.assertEqual(err.exception.code,404)
            finally:
                server.shutdown();server.server_close();th.join(timeout=3)

if __name__=='__main__':unittest.main()
