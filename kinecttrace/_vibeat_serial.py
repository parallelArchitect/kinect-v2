"""Synchronized Vibeat serial evidence. Original bytes and host receive times preserved."""
from __future__ import annotations
from collections import Counter
import json
import os
import re
import select
import termios
import time
DATA = re.compile(rb'^DATA\s+ms=(\d+)\s+uuid=([^ ]+)\s+kind=([^ ]+)\s+raw=([0-9a-fA-F]+)\s*$')
UUID = b'6e400003-b5a3-f393-e0a9-e50e24dcca9e'
def crc8_maxim(buf):
    crc = 0
    for b in buf:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ (0x8c if crc & 1 else 0)
    return crc


def decode_line(raw):
    match = DATA.fullmatch(raw.strip())
    if not match:
        return None
    ms, uuid, kind, hexdata = match.groups()
    item = {'esp32_ms': int(ms), 'characteristic_uuid': uuid.decode('ascii'),
            'kind': kind.decode('ascii'), 'raw_hex': hexdata.decode('ascii').lower(),
            'decoded': []}
    if uuid.lower() != UUID:
        item['parse_status'] = 'other_characteristic'
        return item
    try:
        blob = bytes.fromhex(hexdata.decode('ascii'))
    except ValueError:
        item['parse_status'] = 'malformed_hex'
        return item
    i = 0
    while i < len(blob):
        if i + 4 > len(blob) or blob[i:i+2] != b'\xaa\x55':
            item['parse_status'] = 'incomplete_or_unframed'
            return item
        end = i + 4 + blob[i + 3]
        if end > len(blob):
            item['parse_status'] = 'truncated'
            return item
        frame = blob[i:end]
        valid = (crc8_maxim(frame) == 0)
        record = {'type': frame[2:5].hex(), 'crc_valid': valid,
                  'frame_hex': frame.hex()}
        if valid and frame[2:5] == b'\x0f\x08\x01' and len(frame) == 12:
            spo2, bpm, pi = frame[5], frame[6], frame[8] / 10.0
            record.update({'spo2_pct_candidate': spo2, 'bpm_candidate': bpm,
                           'pi_pct_candidate': pi,
                           'nonzero': bool(1 <= spo2 <= 100 and 1 <= bpm <= 255)})
        item['decoded'].append(record)
        i = end
    item['parse_status'] = 'complete'
    return item


def open_serial(device):
    fd = os.open(device, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        attr = termios.tcgetattr(fd)
        attr[0] = 0
        attr[1] = 0
        attr[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        attr[3] = 0
        attr[4] = termios.B115200
        attr[5] = termios.B115200
        attr[6][termios.VMIN] = 0
        attr[6][termios.VTIME] = 0
        termios.tcsetattr(fd, termios.TCSANOW, attr)
        return fd
    except Exception:
        os.close(fd)
        raise


def serial_worker(fd, stop, raw_path, events_path, errors, pulse_ready, pulse_counts):
    pending = bytearray()
    try:
        with raw_path.open('wb', buffering=0) as raw_out, events_path.open('w', buffering=1) as ev_out:
            while not stop.is_set():
                ready, _, _ = select.select([fd], [], [], .15)
                if not ready:
                    continue
                try:
                    data = os.read(fd, 16384)
                except BlockingIOError:
                    continue
                if not data:
                    errors.append('USB serial EOF / disconnected')
                    return
                # Preserve received bytes, including incomplete lines and boot messages.
                raw_out.write(data)
                receive_ns = time.monotonic_ns()
                pending.extend(data)
                while b'\n' in pending:
                    line, _, remaining = pending.partition(b'\n')
                    pending = bytearray(remaining)
                    event = {'event': 'serial_line', 'host_monotonic_ns': receive_ns,
                             'line_hex': line.hex(), 'line_text': line.decode('utf-8', 'replace').strip()}
                    parsed = decode_line(line)
                    if parsed is not None:
                        event.update({'event': 's5w_indication', **parsed})
                        for pkt in parsed.get('decoded', []):
                            if pkt.get('crc_valid') and pkt.get('nonzero') and 'bpm_candidate' in pkt:
                                pulse_counts['crc_valid_nonzero'] += 1
                                pulse_ready.set()
                    ev_out.write(json.dumps(event, separators=(',', ':')) + '\n')
                if len(pending) > 65536:
                    errors.append('Oversized non-newline serial input')
                    ev_out.write(json.dumps({'event': 'serial_unframed_overflow',
                                             'host_monotonic_ns': receive_ns, 'bytes': len(pending)})+'\n')
                    pending.clear()
            if pending:
                ev_out.write(json.dumps({'event': 'serial_unterminated_line',
                                         'host_monotonic_ns': time.monotonic_ns(),
                                         'line_hex': pending.hex()})+'\n')
    except Exception as exc:
        errors.append(repr(exc))

