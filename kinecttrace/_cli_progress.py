"""Presentation-only progress based on existing optical events; no capture hooks."""
import json
import subprocess
import sys
import time


def _bar(done, total):
    fraction = min(1., max(0., done / total))
    n = int(20 * fraction)
    return '[' + '#' * n + '-' * (20 - n) + ']'


def verification_progress(stream, done, total):
    print(f'  Archive {_bar(done, total)} {done}/{total} streams | {stream}', flush=True)


def wait_with_progress(process, case, duration, *, timeout):
    deadline = time.monotonic() + timeout
    start = last = None
    offset = 0
    previous = None
    last_message = None
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(process.args, timeout)
        try:
            return process.wait(timeout=min(1., remaining))
        except subprocess.TimeoutExpired:
            pass
        # Only read new complete lines from the existing buffered optical log.
        try:
            logs = list(case.glob('joint_*/kinect/heart_rgb_*.jsonl'))
            if len(logs) == 1:
                if logs[0] != previous:
                    previous, offset, start, last = logs[0], 0, None, None
                with logs[0].open('rb') as f:
                    f.seek(offset)
                    while True:
                        line = f.readline()
                        if not line.endswith(b'\n'):
                            break
                        offset = f.tell()
                        try:
                            event = json.loads(line)
                            t = event.get('monotonic_s')
                            if isinstance(t, (int, float)) and 'color_seq' in event:
                                if start is None:
                                    start = t
                                last = max(t, last if last is not None else t)
                        except (ValueError, AttributeError):
                            continue
        except OSError:
            pass  # Progress cannot affect capture acceptance.
        if start is not None:
            elapsed = min(duration, max(0., last-start))
            message = f'  Recording {_bar(elapsed, duration)} {elapsed:.1f}/{duration:g}s (observed)'
        else:
            message = '  Waiting for first recorded frame...'
        if message != last_message:
            print(message, flush=True)
            last_message = message
