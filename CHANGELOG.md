# Changelog

Notable changes to KinectTrace are recorded here. Functional SDK validation,
hardware acceptance and scientific measurement accuracy are reported separately.

## [0.3.1]

KinectTrace SDK integration, native hardware validation, forensic API improvements,
and standalone installation support.

### Added

- Standalone `kinecttrace record` workflow for synchronized Kinect v2 and Vibeat acquisition, with configurable recording destinations.
- Native archive verification covering color, depth, infrared, frame metadata, calibration evidence and available hardware journals.
- Recording and verification progress reporting and concise, human-readable acceptance summaries.
- Restored `kinecttrace xyz` and documented the optional compatible factory calibration argument for `NativeRecording.depth_to_xyz()`.

### Fixed

- Standalone package imports and native runtime discovery.
- FrameTrace integration with depth-assembly evidence.
- LightingTrace access to native recorded-image measurements without requiring the legacy paired-evidence workflow.
- Governor measurement integration with the installed native archive verifier.
- Acquisition failure propagation and reporting of joint-session and forensic acceptance status.

### Validation

- The recovered hardware-validated SDK source passed all 63 automated regression tests.
- All 13 single-recording API acceptance checks passed across the subsequent validation runs, including the separate native XYZ restoration test.
- December 28, 2026: the independent installed SDK completed a 30-second synchronized hardware recording with 901 archived frame bundles, zero sequence gaps and 54 valid Vibeat packets. Native archive integrity, hardware acceptance, pulse evidence acceptance and the full camera contract passed.
- Subsequent preserved-evidence checks passed for NativeRecording, USBTrace, FrameTrace, PulseTrace examination and comparison, LightingTrace, Core hardware examination and Governor reconciliation. Governor reported `SOURCE_RECONCILIATION_PASS` with zero contradictions.
- Native XYZ reconstruction passed on frame 100 of the accepted recording using compatible factory calibration and a locally built native geometry extension: 185,433 valid depth-camera points, in meters.

### December 29, 2026 — Release acceptance

- Default standalone recording command completed a 30-second synchronized Kinect v2 and Vibeat session.
- Archived 901 synchronized frame bundles with zero sequence gaps and 52 valid Vibeat packets.
- Hardware, pulse evidence, USBTrace and full camera contract acceptance passed.
- HardwareCore reported `EVIDENCE_VALIDATED`.
- Recovered source passed all 63 regression tests.
- Resolved stale build artifacts and verified all 73 packaged Python files against the hardware-validated installation, with zero differences or missing SDK Python files.
- Documented API acceptance: 14 of 15 checks passed.
- Native XYZ was unavailable because the optional native geometry extension was not installed. Previous native XYZ validation remains documented separately.
- FrameTrace reconciled 901 of 901 host timing records from preserved experimental evidence.
- Core two-recording comparative examination passed.
- Governor reported `SOURCE_RECONCILIATION_PASS` with zero contradictions.
- PulseTrace measured an MAE of 6.27 BPM across 15 paired windows. Functional acceptance does not establish physiological accuracy.

### Architecture preservation

- Retained the modular Core/Governor architecture, independently reusable forensic instruments and existing public Core comparison API.
- Preserved the validated native acquisition runtime and original recording evidence during the API and geometry corrections.

### Validated environment

- The successful standalone hardware acceptance used PyTorch `2.10.0+cu126` and torchvision `0.25.0+cu126` on an NVIDIA RTX 3070 Ti. These versions describe the tested GPU environment, not universal SDK installation requirements.
- GPU-enabled installations require dependencies compatible with the target GPU and driver.

### Requirements and limitations

- Native runtime dependencies and optional geometry support must be installed or built for the target environment. The geometry extension is not bundled in the Python wheel.
- Full factory calibration is required for native XYZ; compatible external calibration may be supplied when the recording contains only intrinsics. RGB registration is not established by the XYZ test.
- FrameTrace handoff coverage remains unavailable when the corresponding traces were not acquired.
- `Core.examine_case()` retains its existing two-recording contract and prior regression-tested status; the December 29 two-recording comparative examination passed.
- PulseTrace functional acceptance is not physiological accuracy certification. The December 28 recording measured an MAE of 11.10 BPM; the December 29 recording measured 6.27 BPM across 15 paired windows.
- Successful recordings were obtained on both alternative and default storage destinations. Storage causation for earlier sequence gaps has not been established.
- Final live acceptance passed on December 29. Portable installation documentation review and Git release publication remain pending.
