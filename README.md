# KinectTrace

**KinectTrace is a modular, Linux-based Python SDK for developers, engineers, and researchers working with Microsoft Kinect v2 sensor technology.**

It provides live acquisition and access to RGB, native depth, infrared, timing, and calibration data, alongside independent forensic instruments for analyzing sensor performance, USB communication, frame synchronization, acquisition reliability, and data integrity.

## Install

Python 3.10+:

```bash
python -m pip install .
kinecttrace --help
```

### PulseTrace installation

```bash
python -m pip install '.[pulse]'
```

## Explore the SDK

```bash
kinecttrace instruments   # Discover components
kinecttrace api Core      # Inspect Python API signatures
kinecttrace examples      # Basic examples
kinecttrace gui --help    # Examiner help
```

## Python example

```python
from kinecttrace.recording import NativeRecording

with NativeRecording("/path/to/native-recording") as recording:
    print(recording.calibration_report())
    color = recording.color(0)
    depth = recording.depth(0)
    infrared = recording.infrared(0)
    print(recording.frame_metadata(0, format="pretty"))
```

USB evidence:

```python
from kinecttrace.usbtrace import examine_usb_session

report = examine_usb_session("/path/to/usb-evidence-session")
print(report["status"])
```

## Tools used for pulse validation

| Hardware | What it does | Link |
| --- | --- | --- |
| **Kinect v2 + PC adapter** | Captures RGB, depth, IR, and timing for optical pulse measurement. | Kinect v2 sensor and compatible USB 3/power adapter |
| **Vibeat reference monitor** | Supplies independent heart-rate (BPM) readings. | [Vibeat — product used](https://www.amazon.com/dp/B0B3RDPRM8) |
| **ESP32 BLE bridge** | Receives Vibeat readings over Bluetooth and forwards them to the PC for synchronized comparison with Kinect v2. | [ESP32 — board used](https://www.amazon.com/dp/B0H1M8XHZX) |
| **Linux PC** | Records the synchronized streams and runs KinectTrace analysis. | Ubuntu workstation |

**Signal path:** Vibeat → BLE → ESP32 → PC; Kinect v2 → PC. The ESP32 bridges the Vibeat reference—it does not replace the camera or calculate Kinect optical BPM. **[See full hardware tools and evidence requirements →](tools/HARDWARE_SETUP.md)**

## Validation and scope

- **December 25, 2026, 10:03 PM EST (America/New_York):** preserved Kinect v2 + Vibeat session `case_20261226T030344578069Z` passed bounded RGB/depth/IR, pulse, frame, and USB evidence checks. The `20261226` in the case ID is **UTC**, not the local session date.
- **90 automated tests passed** at the December 25 local-time integration review. Tests and sampled checks do not certify every Python interface.
- USBTrace retains real timeout/failure outcomes; *evidence validated* does not mean every USB transfer succeeded.
- Version 0.3.1 provides the standalone `kinecttrace record --duration 30` command for configured Kinect v2 and Vibeat hardware. Native runtime and reference-device setup are required.
- December 29, 2026: standalone live acceptance passed with 901 synchronized frame bundles, zero sequence gaps and 52 valid Vibeat packets. The recovered SDK passed 63 regression tests and 14 of 15 API checks; optional native XYZ was unavailable because its extension was not installed. See [CHANGELOG](CHANGELOG.md) for limitations.
- Original evidence is read-only. Missing capabilities and unverifiable claims must be reported explicitly.

**Development:** `python -m pytest -q`. Frozen acquisition remains separate from SDK analysis.

### Research Tools

One of the research tools included in KinectTrace is **PulseTrace**, designed for contactless heart-rate estimation (BPM) using the Kinect v2 RGB camera. It analyzes subtle changes in light reflected from facial skin to estimate pulse without physical contact.

For scientific validation, a **Vibeat S5W pulse monitor and ESP32 Bluetooth bridge** provide independent reference BPM measurements. PulseTrace compares these measurements with camera-based estimates to evaluate accuracy and measurement reliability.

## Hardware & Tools

[Hardware & Tools Setup](tools/HARDWARE_SETUP.md)

## Developer Documentation

- [SDK Developer Guide](docs/KINECTTRACE_SDK.md)
- [API Reference](docs/KINECTTRACE_API_REFERENCE.md)
- [Changelog](CHANGELOG.md)

## License

KinectTrace is licensed under the **MIT License**.

Copyright © 2026 parallelArchitect.

See the [LICENSE](LICENSE) file for details.

## Numerical measurement and geometry

```bash
python -m pip install '.[geometry]'
```

## Developer regression tests

Install the bundled LightingTrace package and test dependencies:

```bash
python -m pip install ./lightingtrace_v3
python -m pip install '.[test]'
python -m pip check
python -m pytest -q
```

Validated release candidate: 94 regression tests passed.
