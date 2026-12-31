# KinectTrace Linux Developer API Reference

**Python SDK · API reference · Version 0.3.2**

KinectTrace provides modular interfaces for examining preserved Kinect v2 recordings. Applications can read native sensor data, run independent forensic instruments, and reconcile evidence through Core and Governor. Source recordings remain unchanged during examination.

For project setup and hardware requirements, see the [README](../README.md) and [hardware setup guide](../tools/HARDWARE_SETUP.md).

## Getting started

**Runtime:** Python 3.10 or later.

Install KinectTrace in your Python environment:

```bash
python -m pip install .
```

Explore the installed command-line interfaces and Python API catalog:

```bash
kinecttrace --help
kinecttrace instruments
kinecttrace api Core
kinecttrace examples
```

The command-line interface also provides `record`, `compare`, `reconcile`, `timing`, `xyz`, `examine`, `analyze`, `verify`, and `gui`. Use `kinecttrace <command> --help` to inspect supported options. With the native runtime and Vibeat reference configured, `kinecttrace record --duration 30` starts live synchronized acquisition. Prepare the subject and reference device before starting. The offline examination commands do not require opening the camera.

## API overview

| Component | Python interface | Description |
|---|---|---|
| NativeRecording | `kinecttrace.recording.NativeRecording` | Access recorded color, depth, infrared, calibration, and frame metadata. |
| USBTrace | `kinecttrace.usbtrace.examine_usb_session` | Examine preserved USB command and stream evidence. |
| PulseTrace | `kinecttrace.pulsetrace.PulseTrace` | Examine preserved optical pulse logs and pulse-related findings. |
| FrameTrace | `kinecttrace.frametrace_handoff.reconcile` | Reconcile archived frame sequences and available handoff traces. |
| LightingTrace | `kinecttrace.lighting.examine_lighting` | Examine illumination in a preserved image or region of interest. |
| Core | `kinecttrace.core.instrument_registry`, `examine_case`, `examine_native_hardware` | Discover instruments and coordinate recording examinations. |
| Governor | `kinecttrace.governor.independently_reconcile` | Independently verify source provenance and reconcile instrument measurements. |

**Input conventions:** Examples use placeholder paths. Provide the actual path to your preserved recording or evidence session. Functions validate the expected directory structure and raise errors when required evidence is absent or incompatible.

## Recording access

### `NativeRecording(recording)`

Open a native recording and read its associated RGB, depth, and infrared frames.

```python
from kinecttrace.recording import NativeRecording

recording_path = "/path/to/recording/kinect/rgb_evidence"

with NativeRecording(recording_path) as recording:
    frame = recording.synchronized_frame(0)
    print(frame["color"].shape)
    print(frame["depth"].shape)
    print(frame["infrared"].shape)
    print(recording.frame_metadata(0, format="pretty"))
    print(recording.calibration_report())
```

**Data representation**

| Stream | Array shape | Data type | Units / representation |
|---|---|---|---|
| Color | `1080 × 1920 × 4` | `uint8` | BGRA/BGRX |
| Depth | `424 × 512` | `float32` | Millimeters |
| Infrared | `424 × 512` | `float32` | Recorded IR values |

`recording.verify(indices=(0,))` verifies the selected frame indices. `recording.depth_to_xyz(index, *, calibration=None)` produces depth-camera coordinates in meters when the optional native geometry bridge and complete factory calibration are available. For an intrinsics-only recording, pass an original calibration manifest from the same camera. The SDK validates the serial, matching intrinsics and required factory coefficients; it does not infer missing coefficients.

```python
with NativeRecording(recording_path) as recording:
    xyz = recording.depth_to_xyz(100, calibration="/path/to/original/calibration/manifest.json")
```

The optional offline CLI uses the same API:

```bash
kinecttrace xyz /path/to/joint-session --frame 100 --calibration /path/to/original/calibration/manifest.json
```

The Linux x86-64 native runtime release includes the optional native geometry bridge. Install the native runtime and the Python geometry extra before using XYZ reconstruction.

For custom installations, the native geometry bridge can also be built locally. It is not a binary supplied by the Python wheel. With matching libfreenect2 development headers and a compatible installed library, build the existing `_geometry_native.cpp` using a C++ compiler. For example, in the activated SDK environment:

```bash
PKG=$(python -c 'from pathlib import Path; import kinecttrace; print(Path(kinecttrace.__file__).parent)')
g++ -std=c++11 -O2 -shared -fPIC -I"$FREENECT2_INCLUDE" \
    "$PKG/_geometry_native.cpp" "$FREENECT2_LIBRARY" \
    -o "$PKG/_kinecttrace_geometry.so"
```

Set `FREENECT2_INCLUDE` and `FREENECT2_LIBRARY` to the matching headers directory and shared library file before building. Use the installed native runtime or configure `KINECTTRACE_FREENECT2_LIBRARY` for a nonstandard installation. No camera acquisition is required. Geometry is depth-camera XYZ, not a claim of RGB registration. Frame association uses recorded archive indices; it does not establish identical exposure times across streams.

## USBTrace

### `examine_usb_session(session)`

Read the USB evidence supplied with a preserved session.

```python
from kinecttrace.usbtrace import examine_usb_session

report = examine_usb_session("/path/to/usb/session")
print(report["status"])
print(report["usb_commands"]["event_count"])
print(report["issues"])
```

The result contains the evidence-validation status, command/event measurements, and recorded issues. `EVIDENCE_VALIDATED` indicates that the inspected evidence satisfies the instrument's validation checks; it does not assert that every USB operation succeeded. Transfer errors and timeouts remain part of the report.

## PulseTrace

### `PulseTrace.examine(recording)`

Examine a preserved Kinect optical pulse session.

```python
from kinecttrace.pulsetrace import PulseTrace

session = PulseTrace().examine("/path/to/preserved/joint-session")
print(session.transition_count)
print(len(session.findings))
```

The input session must contain the optical evidence expected by PulseTrace. Transition counts describe detected signal behavior; they are not heart-rate accuracy measurements or causal diagnoses.

Compare optical BPM against preserved Vibeat reference evidence:

```python
from pathlib import Path

comparison = PulseTrace().compare(
    [Path("/path/to/preserved/joint-session")],
    metrics=["bpm_accuracy"],
    reference="vibeat",
)
```

The measured comparison requires paired reference windows. See the installed API catalog for other supported options.

## FrameTrace

### `reconcile(case, *, trace=None, assembly=None, require_writer_coverage=False)`

Reconcile preserved frame-sequence evidence and, when supplied, callback, consumer, or writer-handoff measurements.

```python
from pathlib import Path
from kinecttrace.frametrace_handoff import reconcile

report = reconcile(Path("/path/to/preserved/case"))
print(report)
```

FrameTrace distinguishes observed sequence discontinuities from boundaries without recorded traces. The function does not infer missing callback events, assign USB fault causation, or publish a Governor report.

**Report compatibility:** The handoff report and the delivered-frame measurement report used by Governor are separate contracts. Do not pass one as the other. See [Cross-instrument reconciliation](#cross-instrument-reconciliation).

### Host timing

```python
from kinecttrace.governor import govern_host_timing

report = govern_host_timing("/path/to/preserved/case")
print(report["status"])
```

The equivalent CLI is `kinecttrace timing /path/to/preserved/case`. This requires recorded host timing evidence and reconciles timing rows against archive rows. Host intervals are not GPU kernel execution times; absent timing evidence must not be inferred.

## LightingTrace

### `examine_lighting(recording, frame, *, regions=None, evidence_dir=None, tile_size=64, config=None)`

Analyze illumination for a specified preserved image or frame using supported region configuration.

```python
from kinecttrace.lighting import examine_lighting

result = examine_lighting("/path/to/supported/image-or-recording", frame=0)
```

Input support and optional settings depend on the installed implementation; consult `kinecttrace api LightingTrace` and the instrument help before selecting an image or recording format. Lighting measurements do not, by themselves, establish pulse-estimation accuracy.

## Core

Core coordinates the applicable instruments while preserving their independent measurement responsibilities.

### `instrument_registry()`

```python
from kinecttrace.core import instrument_registry

for instrument in instrument_registry():
    print(instrument.name)
```

### `examine_case(run_a, run_b, *, output)`

Compare two distinct preserved recordings and write derived results to a new path **outside both source directories**.

```python
from kinecttrace.core import examine_case

result = examine_case(
    "/path/to/recording-a",
    "/path/to/recording-b",
    output="/path/to/reports/comparison.json",
)
```

### `examine_native_hardware(session, *, output=None)`

Examine one preserved hardware session with the installed implementation's supported recording contract.

```python
from kinecttrace.core import examine_native_hardware

report = examine_native_hardware("/path/to/preserved/hardware-session")
```

This interface enforces required evidence and acquisition-acceptance conditions. A complete archive manifest alone does not override a failed full-camera contract. Recording-format support is determined by the installed SDK and its available evidence adapters.

## Cross-instrument reconciliation

### `independently_reconcile(run, pulse_report, frame_report, *, window_duration_s=20.0, prior_correlation=None)`

Governor independently checks instrument reports against the original optical and RGB evidence. It verifies recording identity, source index SHA-256, archived-frame counts, color-sequence discontinuities, host interarrival timing, and optical measurement windows.

**Required inputs**

| Argument | Requirement |
|---|---|
| `run` | Preserved joint-session directory containing original RGB index and optical log. |
| `pulse_report` | Measured PulseTrace report with original recording identity and `window_measurements`. |
| `frame_report` | Delivered-frame measurement report with recording identity, frame-index SHA-256, counts, gap metrics, and timing. |
| `window_duration_s` | Positive analysis window duration; default `20.0`. |
| `prior_correlation` | Optional earlier correlation report for an additional comparison. |

**Delivered-frame report fields:** `recording`, `source_frame_index_sha256`, `rgb_frames_archived`, `color_sequence_gap_count`, `color_sequence_ids_skipped`, and `host_interarrival_ms_max`.

The installed `kinecttrace_pulse_api` module provides the measurement APIs `examine_frame_recording(run)` and `examine_pulse_recording(run)`. These are packaged SDK entry points, not exports from `kinecttrace.frametrace_handoff`. No research checkout is required. Configure the authorized RGB evidence provider as described below before running the example.

```python
from kinecttrace_pulse_api import (
    examine_frame_recording,
    examine_pulse_recording,
)
from kinecttrace.governor import independently_reconcile

run = "/path/to/preserved/joint-session"
frame_report = examine_frame_recording(run)
pulse_report = examine_pulse_recording(run)
report = independently_reconcile(run, pulse_report, frame_report)

print(report["status"])
print(report["counts"]["archived_rgb_frames"])
print(len(report["same_metric_contradictions"]))
```

**Result interpretation:** `SOURCE_RECONCILIATION_PASS` indicates that the reconciled source measurements are consistent under the Governor contract. It is distinct from acquisition acceptance, hardware readiness, and scientific validation of a physiological measurement.

### Evidence-provider configuration

Some native RGB archives use ZSTD compression. The evidence contract requires an installed and explicitly authorized RGB decoder. For environments using the existing compatibility provider:

```bash
export KINECTTRACE_RGB_EVIDENCE_PLUGIN=kinecttrace_native_rgb_compat
```

The packaged pulse-analysis workflow also requires its `pulsetrace_reconcile_v2` backend to be importable. Install or configure these components through the supported deployment environment. Never embed a workstation-specific path in SDK source, and never bypass provider authorization or original evidence verification.

### Source and clock semantics

- **Color sequence discontinuity:** A gap between consecutive delivered color sequence identifiers.
- **Archive-index nonadjacency:** Optical samples correspond to nonadjacent positions in the preserved RGB archive.
- **Host monotonic timing:** Capture-return and optical sample timing on the host clock; not a direct sensor-exposure timestamp.

These measurements are not interchangeable. None independently establishes USB packet loss, a GPU bottleneck, or the cause of a pulse-estimation anomaly.

## Errors and evidence integrity

Interfaces may raise module-specific contract exceptions, including `CoreError`, `EvidenceContractError`, `USBTraceError`, and `PulseTraceError`, as well as file, decoder, or unsupported-format errors.

- Treat source recording directories as immutable.
- Write derived reports outside the source evidence directory; do not overwrite protected outputs.
- Verify source identifiers, manifests, indexes, hashes, timing, and calibration when required by the instrument.
- Report absent optional traces as unavailable rather than inferring their contents.
- Preserve original timestamps; local-time display is a presentation concern, not an evidence transformation.

## Related reference material

- [Project README](../README.md) — setup, project layout, and command-line entry points.
- [Hardware setup](../tools/HARDWARE_SETUP.md) — device and platform prerequisites.
- `kinecttrace api <Component>` — installed callable signatures and current API discovery.

For research reproducibility, keep recording-specific test outcomes, audit logs, and experimental acceptance records in separate validation reports rather than in the developer API contract.
