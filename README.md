# KinectTrace

**KinectTrace is a modular, Linux-based Python SDK for developers, engineers, and researchers working with Microsoft Kinect v2 sensor technology.**

It provides live acquisition and access to RGB, native depth, infrared, timing, and calibration data, alongside independent forensic instruments for analyzing sensor performance, USB communication, frame synchronization, acquisition reliability, and data integrity.

> [!IMPORTANT]
> **Release Status — v0.3.2**
>
> KinectTrace has successfully completed SDK regression testing and independent public-installation live hardware validation on January 1, 2027.
> The final synchronized recording verified 901 frame bundles, all four native archive streams, and 43 valid reference packets.
> Hardware, pulse, USB and full camera acceptance: **PASS**.
> The Core SDK and recorded-data analysis tools are available.
>
> Native runtime packages required for live Kinect v2 acquisition and native XYZ geometry are pending public release.
> Users requiring these capabilities should wait for the official v0.3.2 release.

![KinectTrace SDK overview](docs/images/kinecttrace_dashboard.png)

*Examiner interface illustration. The values shown in the artwork are not measurements from the validated recording.*

## Tools used for pulse validation

| Hardware | What it does | Link |
| --- | --- | --- |
| **Kinect v2 + PC adapter** | Captures RGB, depth, IR, and timing for optical pulse measurement. | Kinect v2 sensor and compatible USB 3/power adapter |
| **Vibeat reference monitor** | Supplies independent heart-rate (BPM) readings. | [Vibeat — product used](https://www.amazon.com/dp/B0B3RDPRM8) |
| **ESP32 BLE bridge** | Receives Vibeat readings over Bluetooth and forwards them to the PC for synchronized comparison with Kinect v2. | [ESP32 — board used](https://www.amazon.com/dp/B0H1M8XHZX) |
| **Linux PC** | Records the synchronized streams and runs KinectTrace analysis. | Ubuntu workstation |

![KinectTrace Signal Architecture](docs/images/kinecttrace_signal_architecture.svg)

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

<!-- BEGIN KINECTTRACE_LICENSE -->
## License

KinectTrace v0.3.2 and later is licensed under the GNU AGPL-3.0-or-later (`LICENSE`). Copyright 2026 parallelArchitect.
Releases before v0.3.2 were published under MIT and remain under MIT.

The optional `live` extra uses Ultralytics YOLO, which is AGPL-3.0. Within the native runtime, the capture bridge and geometry module are MIT and the modified libfreenect2 driver is Apache-2.0; their source is in `native_src/`. Every component is listed in `release/licenses/README.md`.

Not bundled, install separately: NVIDIA CUDA 12 runtime (`libcudart.so.12`, required by the native driver), libusb-1.0, libturbojpeg, GLFW 3, an OpenCL ICD loader, OpenGL and libudev.
<!-- END KINECTTRACE_LICENSE -->
