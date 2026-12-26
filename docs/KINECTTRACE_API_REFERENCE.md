# KinectTrace — Developer API Reference

**Version:** 0.3.0 integration baseline · **Status:** Reviewed entry points; not a certification of every Python symbol.

KinectTrace reads and reconciles **preserved** Kinect v2 evidence. Individual instruments are callable independently; Core coordinates analyses and Governor checks evidence contracts. Original recordings remain read-only.

**Start here:** [Main README](../README.md) · [Hardware and tools](../tools/HARDWARE_SETUP.md)

## Install and discover

Python **3.10+**. Run from the repository root in a virtual environment:

```bash
python -m pip install .
kinecttrace --help
kinecttrace instruments
kinecttrace api Core
kinecttrace examples
```

The packaged command also exposes the existing LightingTrace examiner: `kinecttrace gui --help`, `kinecttrace analyze --help`, and `kinecttrace verify --help`. **Live camera capture and local reconciliation wrappers are not yet guaranteed portable CLI commands.**

## Primary Python interfaces

| Instrument | Import / entry point | Purpose | Evidence status |
|---|---|---|---|
| Recording | `kinecttrace.recording.NativeRecording` | Native RGB, depth, infrared, metadata, calibration, verified frames | Sampled preserved-session PASS |
| USBTrace | `kinecttrace.usbtrace.examine_usb_session` | Inspect USB command outcomes, timeouts, streams, and source hashes | Preserved-session PASS |
| PulseTrace | `kinecttrace.pulsetrace.PulseTrace` | Examine optical pulse and Vibeat comparison evidence | Bounded preserved-session PASS |
| FrameTrace | `kinecttrace.frametrace_handoff.reconcile` | Reconcile handoff/sequence evidence when available | Archive PASS; handoff not acquired in accepted case |
| Core | `kinecttrace.core.examine_case` | Orchestrate two-run analysis and governed publication | Regression tested |
| Governor | `kinecttrace.governor.independently_reconcile` | Validate provenance and conflicting source metrics | Regression tested |
| HardwareCore | `kinecttrace.core.examine_native_hardware` | Examine an explicit preserved hardware session | Public contract review ongoing |
| LightingTrace | `kinecttrace.lighting.examine_lighting` | Inspect one preserved image / mapped ROI | Optional requirements; not fully certified here |

### 1. Read native RGB, depth, and infrared

```python
from kinecttrace.recording import NativeRecording

with NativeRecording("/path/to/preserved/recording") as rec:
    print(rec.calibration_report())
    print(rec.verify(indices=(0,)))  # selected frame only
    frame = rec.synchronized_frame(0)
    print(frame["color"].shape, frame["depth"].shape, frame["infrared"].shape)
    print(rec.frame_metadata(0, format="pretty"))
```

`NativeRecording` accepts a recording directory or its native `kinect/rgb_evidence` directory. Color is a read-only `1080×1920×4` uint8 BGRA/BGRX array; depth and IR are `424×512` float32 arrays (depth in **millimeters**). `rec.depth_to_xyz(index)` computes depth-camera XYZ in **meters** when usable calibration and geometry support are available. `synchronized_frame()` associates streams by recorded archive index, **not proof of simultaneous exposure**. Missing or incompatible data raises an exception; `verify(indices=...)` is a bounded check, not whole-run certification.

### 2. Examine USB evidence

```python
from kinecttrace.usbtrace import examine_usb_session

report = examine_usb_session("/path/to/preserved/usb-session")
print("USBTrace:", report["status"])
print("Findings:", len(report["issues"]))
print("Command events:", report["usb_commands"]["event_count"])
```

Returns a structured report, **without writing source files**. `EVIDENCE_VALIDATED` means the observed records are internally consistent; it **does not mean every transfer succeeded**. A genuine `RESPONSE_DATA_FAILED` with libusb `-7` remains a recorded timeout. Distinct evidence copies should be identified by content hash before association with a case.

### 3. Examine pulse / Vibeat evidence

```python
from kinecttrace.pulsetrace import PulseTrace

session = PulseTrace().examine("/path/to/preserved/recording")
print(session.transition_count)  # evidence-scoped measurement
```

For comparisons, `PulseTrace.compare([recording_a, recording_b], reference="vibeat")` returns a `PulseComparison`. Supported metric selections are `bpm_accuracy`, `spectral_stability`, and `frame_timing`. Transition counts are **not** BPM accuracy, and abrupt changes do not establish a physical cause.

### 4. Run Core and Governor

```python
from kinecttrace.core import instrument_registry, examine_case

for instrument in instrument_registry():
    print(instrument.name)

# Requires two distinct, preserved recording directories.
# Result files must be new and outside both source directories.
result = examine_case(
    "/path/to/run_A", "/path/to/run_B",
    output="/path/to/new/reports/case.json",
)
```

`examine_case()` validates source identity, invokes existing PulseTrace/FrameTrace workflows, and publishes only governed results. `independently_reconcile(run, pulse_report, frame_report, ...)` validates the original index and optical evidence before reconciling metrics. Archive-index gaps and camera sequence discontinuities have **different meanings**. Do not equate either with USB packet loss without supporting evidence.

### 5. FrameTrace handoff (advanced)

```python
from pathlib import Path
from kinecttrace.frametrace_handoff import reconcile

result = reconcile(Path("/path/to/case"))
# Review result and its evidence coverage before Governor publication.
```

Optional callback/handoff traces cannot be inferred if they were not recorded. The accepted session had **901 archived frames and zero reported sequence gaps**, but the separate handoff trace was **not acquired**. This API does not publish governed reports by itself.

## Error handling and evidence rules

- Use `CoreError`, `EvidenceContractError`, `USBTraceError`, and `PulseTraceError` to distinguish module-specific failures; Python file and decoding errors may also propagate.
- Do not write derived reports into source recording directories. Governor publication is fail-closed on provenance conflicts and existing protected outputs.
- Preserve SHA-256, source identity, archive index, device timestamps, host timing, and calibration. Optional missing evidence must remain **NOT ACQUIRED**, never a fabricated PASS.
- Use local time **America/New_York** for readable session dates while retaining original UTC identifiers and timestamps. Example: `case_20261226T030344578069Z` occurred **December 25, 2026 at 10:03 PM EST**.

## Validated scope and outstanding work

**Verified integration milestone:** commit `a3c6cf6`; **90 automated tests** passed at the subsequent local validation, with both matching preserved USB evidence copies accepted after the USBTrace fix. NativeRecording, PulseTrace, and FrameTrace passed bounded checks. These claims apply to the reviewed workflow, **not all 106 automatically discovered callables**.

**Outstanding:** Complete public/export classification; document remaining helpers and compatibility APIs; expand full-recording and exceptional-path tests; certify FrameTrace handoff when actual trace evidence exists. The frozen acquisition baseline is outside this documentation review.

For exhaustive signatures and pending contract classifications, keep the long generated inventory **internal**, rather than presenting it as the user-facing API manual.
