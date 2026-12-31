# KinectTrace

**KinectTrace is a modular, Linux-based Python SDK for developers, engineers, and researchers working with Microsoft Kinect v2 sensor technology.**

It provides live acquisition and access to RGB, native depth, infrared, timing, and calibration data, alongside independent forensic instruments for analyzing sensor performance, USB communication, frame synchronization, acquisition reliability, and data integrity.

![KinectTrace SDK overview](docs/images/kinecttrace_dashboard.png)

*Examiner interface illustration. The values shown in the artwork are not measurements from the validated recording.*

## Tools used for pulse validation

| Hardware | What it does | Link |
| --- | --- | --- |
| **Kinect v2 + PC adapter** | Captures RGB, depth, IR, and timing for optical pulse measurement. | Kinect v2 sensor and compatible USB 3/power adapter |
| **Vibeat reference monitor** | Supplies independent heart-rate (BPM) readings. | [Vibeat — product used](https://www.amazon.com/dp/B0B3RDPRM8) |
| **ESP32 BLE bridge** | Receives Vibeat readings over Bluetooth and forwards them to the PC for synchronized comparison with Kinect v2. | [ESP32 — board used](https://www.amazon.com/dp/B0H1M8XHZX) |
| **Linux PC** | Records the synchronized streams and runs KinectTrace analysis. | Ubuntu workstation |

**Signal path:** Vibeat → BLE → ESP32 → PC; Kinect v2 → PC. The ESP32 bridges the Vibeat reference—it does not replace the camera or calculate Kinect optical BPM.

## Research Tools

One of the research tools included in KinectTrace is **PulseTrace**, designed for contactless heart-rate estimation (BPM) using the Kinect v2 RGB camera. It analyzes subtle changes in light reflected from facial skin to estimate pulse without physical contact.

For scientific validation, a **Vibeat S5W pulse monitor and ESP32 Bluetooth bridge** provide independent reference BPM measurements. PulseTrace compares these measurements with camera-based estimates to evaluate accuracy and measurement reliability.

## Hardware & Tools

The setup guide provides SDK installation, hardware configuration, native runtime installation, ESP32 firmware setup, Python examples, and developer testing instructions.

[Hardware & Tools Setup](tools/HARDWARE_SETUP.md)

## Developer Documentation

- [SDK Developer Guide](docs/KINECTTRACE_SDK.md)
- [API Reference](docs/KINECTTRACE_API_REFERENCE.md)
- [Changelog](CHANGELOG.md)

## License

KinectTrace is licensed under the **MIT License**.

Copyright © 2026 parallelArchitect.

See the [LICENSE](LICENSE) file for details.
