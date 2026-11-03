#!/usr/bin/env python3
"""Bounded hands-free Kinect squat capture; verifies native completion evidence."""
import argparse
import json
import os
import re
import select
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


def heard_done(phrase):
    return bool(re.search(r'\bdone\b', phrase.lower()))


def pcm_from_kinect(raw):
    import numpy as np
    n = len(raw) // 16
    if not n:
        return b''
    # Four interleaved signed 32-bit samples; channel 3 was live-validated.
    a = np.frombuffer(raw[:n * 16], dtype='<i4').reshape(-1, 4)
    return np.clip(a[:, 3].astype('int64') >> 12, -32768, 32767).astype('<i2').tobytes()


def speak(text):
    try:
        subprocess.Popen(['spd-say', str(text)], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    except FileNotFoundError:
        pass


def stop_process(proc, reason, grace=12):
    if proc.poll() is not None:
        return proc.returncode
    print(f'REQUESTING RECORDER STOP: {reason} (SIGINT)', flush=True)
    proc.send_signal(signal.SIGINT)
    try:
        return proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        print('Recorder did not stop on SIGINT; terminating.', flush=True)
        proc.terminate()
        try:
            return proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            return proc.wait()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--orientation', choices=('front', 'left', 'right'), default='front')
    p.add_argument('--ready-seconds', type=int, default=10)
    p.add_argument('--capture-seconds', type=int, default=30)
    p.add_argument('--self-test', action='store_true')
    args = p.parse_args()
    if args.self_test:
        import numpy as np
        assert heard_done('I am done') and heard_done('done')
        assert not heard_done('undone') and not heard_done('doneness')
        test = (np.ones((25, 4), dtype='<i4') * (100 << 12)).tobytes()
        assert np.all(np.frombuffer(pcm_from_kinect(test), dtype='<i2') == 100)
        print('SELF-TEST: PASS (recognition parsing and PCM conversion; not live recorder)')
        return 0
    if not 0 <= args.ready_seconds <= 120 or not 1 <= args.capture_seconds <= 120:
        p.error('Ready must be 0..120; capture must be 1..120 seconds')

    from vosk import Model, KaldiRecognizer, SetLogLevel
    project = Path.home() / 'kinect_v2'
    binary = project / 'libfreenect2-metal/build/bin/KinectCapture'
    model_dir = project / 'models/vosk-model-small-en-us-0.15'
    if not binary.is_file() or not model_dir.is_dir():
        sys.exit(f'Missing KinectCapture ({binary}) or Vosk model ({model_dir})')
    SetLogLevel(-1)
    model = Model(str(model_dir))
    recognizer = KaldiRecognizer(model, 16000, json.dumps(['done', 'i am done', '[unk]']))
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    recording = project / 'evidence' / f'knee_{args.orientation}_voice_{stamp}'
    results = project / f'results/biomechanics/knee_{args.orientation}_voice'
    results.mkdir(parents=True, exist_ok=True)
    report = results / f'knee_front_voice_{stamp}.json'
    sheet = results / f'knee_front_voice_{stamp}.jpg'

    # Open audio before countdown so acquisition failures cannot waste a recording.
    audio_cmd = ['arecord', '-q', '-D', 'hw:1,0', '-t', 'raw',
                 '-f', 'S32_LE', '-r', '16000', '-c', '4']
    audio = subprocess.Popen(audio_cmd, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, bufsize=0)
    recorder = None
    reason = 'not_started'
    exit_code = None
    heard = None
    started = None
    try:
        time.sleep(0.3)
        if audio.poll() is not None:
            sys.exit('Kinect microphone did not open; no video recording started.')
        print(f'KNEE FLEXION — {args.orientation.upper()} VIEW\nEvidence: {recording}', flush=True)
        print('Stand on your mark. Prepare for five comfortable squats.', flush=True)
        for remaining in range(args.ready_seconds, 0, -1):
            print(f'  {remaining}', flush=True)
            if remaining <= 5:
                speak(remaining)
            time.sleep(1)
        print('START — complete five squats and say DONE.', flush=True)
        speak('Start five squats')
        recorder = subprocess.Popen(
            [str(binary), 'record', str(recording),
             '--duration-seconds', str(args.capture_seconds)],
            cwd=str(binary.parent.parent.parent))
        started = time.monotonic()
        # Recorder enforces the hard capture duration; the controller also has
        # an independent watchdog in case the recorder hangs.
        deadline = started + args.capture_seconds + 5
        while time.monotonic() < deadline:
            if recorder.poll() is not None:
                reason = 'native_duration_or_early_exit'
                break
            if audio.poll() is not None:
                reason = 'microphone_failed'
                print('Microphone ended; waiting for native capture completion.', flush=True)
                exit_code = recorder.wait(timeout=args.capture_seconds + 12)
                break
            ready, _, _ = select.select([audio.stdout], [], [], 0.25)
            if not ready:
                continue
            raw = os.read(audio.stdout.fileno(), 16384)
            if not raw:
                continue
            converted = pcm_from_kinect(raw)
            if not converted:
                continue
            if recognizer.AcceptWaveform(converted):
                phrase = json.loads(recognizer.Result()).get('text', '')
            else:
                phrase = json.loads(recognizer.PartialResult()).get('partial', '')
            if phrase and heard_done(phrase):
                heard = phrase
                print(f'HEARD: {heard}', flush=True)
                reason = 'spoken_done'
                exit_code = stop_process(recorder, 'spoken DONE')
                break
        if recorder.poll() is None:
            reason = reason if reason != 'not_started' else 'watchdog_timeout'
            exit_code = stop_process(recorder, reason)
        if exit_code is None:
            exit_code = recorder.wait()
    except KeyboardInterrupt:
        reason = 'keyboard_interrupt'
        if recorder is not None:
            exit_code = stop_process(recorder, reason)
    finally:
        if audio.poll() is None:
            audio.terminate()
        try:
            audio.wait(timeout=3)
        except subprocess.TimeoutExpired:
            audio.kill()
            audio.wait()

    marker = recording / 'recording.complete'
    complete = bool(marker.is_file() and exit_code == 0)
    data = dict(recording=str(recording), timestamp_utc=stamp,
                orientation=args.orientation, target_repetitions=5,
                requested_capture_seconds=args.capture_seconds,
                stop_reason=reason, recognized_phrase=heard,
                recorder_exit_code=exit_code, native_complete_marker=marker.is_file(),
                complete=complete, note='Voice command is not anatomical evidence.')
    if complete:
        try:
            # Reuse the existing positioning tool's proven contact-sheet builder.
            from kinect_position_check import make_contact_sheet
            data.update(make_contact_sheet(recording, sheet))
        except Exception as exc:
            data['contact_sheet_error'] = str(exc)
    report.write_text(json.dumps(data, indent=2) + '\n')
    print(f'\nRECORDER EXIT STATUS: {exit_code}', flush=True)
    print(f'VOICE STOP REASON: {reason}', flush=True)
    print(f'EVIDENCE: {recording}', flush=True)
    print(f'REPORT: {report}', flush=True)
    if not complete:
        print('INCOMPLETE — preserve evidence; native graceful stop not verified.', flush=True)
        return 2
    print('=== CAPTURE COMPLETE ===', flush=True)
    if 'contact_sheet' in data:
        print('CONTACT SHEET:', sheet, flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
