"""Read-only, integrity-checked adapter for KinectTrace recording forensic reports.

Diagnostic capture and examiner pose recordings may be unrelated. Never imply
frame-to-finding correspondence without validated recording identity and sequence map.
"""
from __future__ import annotations
import json
from pathlib import Path
from .evidence import sha256


class ForensicReport:
    def __init__(self, report_path, examiner_recording):
        path = Path(report_path).expanduser().resolve(strict=True)
        if not path.is_file() or path.is_symlink():
            raise ValueError('Forensic report must be a regular file')
        raw = path.read_bytes()
        obj = json.loads(raw)
        if obj.get('schema') != 'kinecttrace.recording_forensics.v1':
            raise ValueError('Unsupported forensic report schema')
        if not isinstance(obj.get('summary'), dict) or not isinstance(obj.get('sources'), list):
            raise ValueError('Incomplete forensic report')
        findings = obj.get('findings')
        if not isinstance(findings, dict):
            raise ValueError('Missing forensic findings')
        sources = {}
        for src in obj['sources']:
            file = Path(src['path']).expanduser().resolve(strict=True)
            if not file.is_file() or file in sources:
                raise ValueError('Invalid or duplicate source path')
            if sha256(file) != src['sha256'] or file.stat().st_size != src['bytes']:
                raise ValueError(f'Forensic source hash/size mismatch: {file}')
            sources[file] = src
        log = path.parent / 'native.log'
        log = log.resolve(strict=True)
        if log not in sources:
            raise ValueError('Native log not identified as hashed report source')
        self.native_log = log
        self.report_sha256 = sha256(path)
        self.summary = obj['summary']
        self.diagnostic_assessment = obj.get('diagnostic_assessment')
        self.limitations = obj.get('limitations', [])
        self.boundaries = (findings.get('boundary_evidence') or {}).get('missing_ranges', [])
        self.gaps = (((findings.get('frame_index') or {}).get('streams') or {}).get('depth') or {}).get('gaps', [])
        self.events = (findings.get('parser_reports') or {}).get('events', [])
        self.report_path = path
        # Explicitly establish whether the examiner is viewing the same recording.
        self.same_recording = (path.parent / 'recording').resolve() == Path(examiner_recording).resolve()
        # Even if same recording, pair indices are not frame sequences. Do not guess mapping.

    def overview(self):
        return {'schema':'kinecttrace.examiner.diagnostics.v1', 'report_sha256':self.report_sha256,
                'report_path':str(self.report_path), 'summary':self.summary,
                'diagnostic_assessment':self.diagnostic_assessment,
                'limitations':self.limitations, 'same_recording':self.same_recording,
                'automatic_pair_mapping':False,
                'mapping_note': 'Parser sequence and examiner paired RGB/depth frames have no verified direct pair mapping; no automatic jump.',
                'parser_events':[{'source_line':e.get('source_line'),
                                  'previous_sequence':e.get('previous_sequence'),
                                  'reported_lost_packets':e.get('reported_lost_packets'),
                                  'event_detection_monotonic_us':e.get('event_detection_monotonic_us')}
                                 for e in self.events],
                'depth_gaps':[{'previous_sequence':g.get('previous_sequence'),
                               'next_sequence':g.get('next_sequence'),
                               'missing':g.get('missing'),
                               'previous_index_line':g.get('previous_index_line'),
                               'next_index_line':g.get('next_index_line')}
                              for g in self.gaps],
                'unreconciled_ranges':self.boundaries}

    def source_line(self, number):
        """Return original native-log line with bounded context. Never arbitrary paths."""
        if not isinstance(number,int) or number < 1:
            raise ValueError('Invalid native log line')
        # Verify evidence again before serving original bytes; reject post-load mutation.
        expected = next(src for f,src in self._sources() if f == self.native_log)
        if sha256(self.native_log) != expected['sha256']:
            raise ValueError('Native log changed since report validation')
        lines = []
        with self.native_log.open('r',encoding='utf-8',errors='replace') as stream:
            for i,text in enumerate(stream,1):
                if i > number+2: break
                if number-2 <= i <= number+2:
                    lines.append({'line':i,'text':text.rstrip('\n')})
        if not any(x['line'] == number for x in lines):
            raise IndexError('Native log line out of range')
        return {'source_path':str(self.native_log),'sha256':expected['sha256'],
                'requested_line':number,'context':lines}

    def _sources(self):
        # Re-open report to retrieve previously validated source descriptors.
        doc=json.loads(self.report_path.read_text())
        if sha256(self.report_path)!=self.report_sha256:
            raise ValueError('Forensic report changed since validation')
        return [(Path(s['path']).resolve(),s) for s in doc['sources']]
