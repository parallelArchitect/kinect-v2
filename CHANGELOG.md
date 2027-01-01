# Changelog

Notable changes to KinectTrace are recorded here. Functional SDK validation,
hardware acceptance and scientific measurement accuracy are reported separately.

## [0.3.2] — January 1, 2027

<!-- BEGIN KINECTTRACE_V032_LICENSING -->
### Licensing and source

- Project license changed from MIT to AGPL-3.0-or-later, because the optional live pose path uses Ultralytics YOLO (AGPL-3.0). Releases before v0.3.2 remain MIT.
- Added source for the capture bridge (MIT) in `native_src/bridge/` and the geometry module (MIT) in `native_src/geometry/`.
- Added the modified libfreenect2 driver source (Apache-2.0), including its third-party headers, in `native_src/libfreenect2/`, with per-file modification notices.
- Updated the licensing index (`release/licenses/README.md`) and the license files in `dist/kinecttrace-native-linux-x86_64.tar.gz`.
- Documented the CUDA 12 runtime and system library requirements.
- Licensing changes did not modify native runtime binaries.
<!-- END KINECTTRACE_V032_LICENSING -->

### Added
- One-time ESP32 and Vibeat discovery with persistent local configuration.
- Automatic native Geometry extension discovery.
- Native runtime distribution including the depth-camera XYZ extension.
- Signal architecture diagram documenting USB transport, native capture, SDK instruments and independent BPM reference acquisition.

### Fixed
- Removed hardcoded serial-device and Bluetooth-address defaults.
- Corrected unavailable LightingTrace installation extras.
- Updated hardware setup and native installation documentation.
- Enabled hardware-validated timestamp-aligned frame synchronization by default.
- Improved supervisor failure reporting with actionable diagnostics and evidence paths.

### Validated
- 107 SDK regression tests passed on December 31, 2026, before the final synchronization and reporting changes.
- 14 LightingTrace tests passed.
- Native XYZ reconstruction: 193,484 valid 3D points.
- Final independent public-installation hardware validation (January 1, 2027):
  - Standard command: `kinecttrace record --duration 30`.
  - All four native archive streams verified.
  - 901 indexed frame bundles.
  - 43 valid Vibeat packets.
  - Hardware, PulseTrace, USBTrace and full camera acceptance: PASS.
  - Joint session: VERIFIED.
  - Zero internal RGB, depth and infrared sequence gaps.
  - Final result: PASS.
- Installed SDK API validation passed for NativeRecording, USBTrace,
  FrameTrace, PulseTrace, Core and Governor.
- Governor: SOURCE_RECONCILIATION_PASS, zero contradictions.
- January 1 native XYZ validation: 193,455 valid depth-camera points.
- Public native runtime and source archives downloaded without
  authentication and passed SHA-256 verification.

### Limitations
- Live calibration acceptance covers intrinsics only.
- Native XYZ requires complete matching factory calibration.
- RGB registration and physiological accuracy are not established.
- Fresh ESP32 firmware flashing remains independently unverified.
- Independent deployment on another workstation and exact native binary build reproducibility remain unverified.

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

- Native runtime dependencies and optional geometry support must be installed or built for the target environment. The geometry extension is distributed separately in the native runtime archive, not in the Python wheel.
- Full factory calibration is required for native XYZ; compatible external calibration may be supplied when the recording contains only intrinsics. RGB registration is not established by the XYZ test.
- FrameTrace handoff coverage remains unavailable when the corresponding traces were not acquired.
- `Core.examine_case()` retains its existing two-recording contract and prior regression-tested status; the December 29 two-recording comparative examination passed.
- PulseTrace functional acceptance is not physiological accuracy certification. The December 28 recording measured an MAE of 11.10 BPM; the December 29 recording measured 6.27 BPM across 15 paired windows.
- Successful recordings were obtained on both alternative and default storage destinations. Storage causation for earlier sequence gaps has not been established.
- Live acceptance passed on December 29 and was superseded by successful release acceptance on December 31, 2026. Public native runtime distribution was completed in v0.3.2.
