# KinectTrace — Tools Used

Hardware for **synchronized Kinect v2 optical pulse research**. These devices are **not required** to examine an existing recording offline.

| Tool | What it does | Link |
| --- | --- | --- |
| **Microsoft Kinect v2** | Captures RGB, native depth, IR, and sensor timing for camera-based pulse research. | Kinect v2 sensor |
| **Kinect v2 PC adapter** | Provides camera power and USB 3 connectivity. | Compatible Kinect v2 PC adapter |
| **Vibeat S5W** | Supplies independent pulse-rate (BPM) readings used as a comparison reference. | [Vibeat monitor used](https://www.amazon.com/dp/B0B3RDPRM8) |
| **ESP32 BLE development board** | Receives Vibeat readings over Bluetooth Low Energy and forwards them to the PC for time-aligned comparison with Kinect v2 measurements. | [ESP32 board used](https://www.amazon.com/dp/B0H1M8XHZX) |
| **Linux PC** | Runs the ESP32 bridge, Kinect recording workflow, and KinectTrace forensic analysis. | Ubuntu workstation |

## Connect the Vibeat (first-time setup)

1. Install **[ViHealth](https://vibeatstore.com/en-gb/pages/product-faqs)** on an Android or iPhone.
2. **Turn on phone Bluetooth** and activate the S5W by inserting a finger.
3. Open **ViHealth** and select the S5W *inside the app*; **do not pair it in the phone's Bluetooth settings**.
4. Confirm the pulse-rate reading, then disconnect the S5W from ViHealth.

## Before a KinectTrace research recording

1. **Turn off phone Bluetooth** to prevent the phone from reconnecting to the S5W. This is a **KinectTrace bridge precaution**, not a Vibeat manufacturer requirement.
2. Start the existing **ESP32 BLE bridge** and confirm that Vibeat BPM packets reach the PC with usable timestamps.
3. Confirm Kinect v2 RGB/depth/IR, calibration, and synchronization evidence are available using the validated recording workflow.
4. Record Kinect v2 and Vibeat together; preserve both original sources, timestamps, sequences, and hashes. **Fail closed** if required evidence is missing.

**Data flow:** `Vibeat S5W → BLE → ESP32 → PC ← Kinect v2`

The **ESP32 does not calculate Kinect optical BPM**: it transports independent reference readings so KinectTrace can compare the two measurements. Device connection and an available BPM value alone do **not** establish scientific accuracy.

**Sources:** [Vibeat setup FAQ](https://vibeatstore.com/en-gb/pages/product-faqs) · [S5/S5W manual](https://device.report/m/9effe1bf772e43712bcbacb7256f6b88dc5ba1638f5cbd2da5cda79d9146c143_optim.pdf)

## Linux SDK installation

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### Basic SDK installation

Python 3.10 or later. Run from the repository root
with the virtual environment activated.

```bash
python -m pip install .
kinecttrace --help
```

### PulseTrace installation

```bash
python -m pip install '.[pulse]'
```

### LightingTrace installation

```bash
python -m pip install ./lightingtrace_v3
```

### Validated NVIDIA CUDA 12.6 configuration

```bash
python -m pip install torch==2.10.0+cu126 torchvision==0.25.0+cu126 --index-url https://download.pytorch.org/whl/cu126
python -m pip install '.[live,discovery]'
python -m pip check
```

### Native runtime installation

Linux x86-64. Activate the SDK virtual environment first.
The following download requires the published v0.3.2 release.

```bash
(
set -e
BASE=https://github.com/parallelArchitect/kinect-v2/releases/download/v0.3.2
ARCHIVE=kinecttrace-native-linux-x86_64.tar.gz
WORK=$(mktemp -d)
curl -fL "$BASE/$ARCHIVE" -o "$WORK/$ARCHIVE"
curl -fL "$BASE/$ARCHIVE.sha256" -o "$WORK/$ARCHIVE.sha256"
(cd "$WORK" && sha256sum -c "$ARCHIVE.sha256")
tar -xzf "$WORK/$ARCHIVE" -C "$WORK"
bash tools/install_native.sh "$WORK/native"
)
```

Native runtime dependencies on Ubuntu 24.04:

```bash
sudo apt install libusb-1.0-0 libturbojpeg libglfw3 ocl-icd-libopencl1 libopengl0
```

Install the compatible NVIDIA CUDA 12 runtime separately.

The archive includes the Kinect driver, capture bridge,
native XYZ extension, checksums and license notices.
Offline PulseTrace does not require these native libraries.

### One-time hardware configuration

Connect the ESP32 running KinectTrace BLE firmware.
Activate the Vibeat and turn off phone Bluetooth.

```bash
kinecttrace discover
```

Select the detected devices. Press EN/RESET only if prompted.
Configuration is saved locally for subsequent recordings.

### Record and verify

```bash
kinecttrace record --preflight
kinecttrace record --duration 30
```

Successful recording must report FINAL RESULT: PASS.
Calibration coverage is reported separately.
Recording acceptance does not certify physiological accuracy.

## ESP32 firmware installation

Firmware source: `tools/esp32/s5w_gatt/s5w_gatt.ino`.

Using Arduino CLI with a compatible classic ESP32 development board:

```bash
arduino-cli core update-index --additional-urls https://espressif.github.io/arduino-esp32/package_esp32_index.json
arduino-cli core install esp32:esp32@3.3.11 --additional-urls https://espressif.github.io/arduino-esp32/package_esp32_index.json
arduino-cli compile --fqbn esp32:esp32:esp32 tools/esp32/s5w_gatt
arduino-cli board list
```

Upload using the detected serial port and matching board configuration.
Fresh firmware flashing has not been independently validated.

## Optional native Geometry

```bash
python -m pip install '.[geometry]'
kinecttrace xyz --help
```

The compatible native runtime archive includes the XYZ extension.
Reconstruction requires complete matching factory calibration.
RGB registration is not established by XYZ acceptance.


## Explore the SDK

```bash
kinecttrace instruments
kinecttrace api Core
kinecttrace examples
kinecttrace gui --help
```

## Python examples

### Native recording access

```python
from kinecttrace.recording import NativeRecording

with NativeRecording("/path/to/native-recording") as recording:
    print(recording.calibration_report())
    color = recording.color(0)
    depth = recording.depth(0)
    infrared = recording.infrared(0)
    print(recording.frame_metadata(0, format="pretty"))
```

### USB evidence examination

```python
from kinecttrace.usbtrace import examine_usb_session

report = examine_usb_session("/path/to/usb-evidence-session")
print(report["status"])
```

## Developer regression tests

```bash
python -m pip install ./lightingtrace_v3
python -m pip install '.[test]'
python -m pip check
python -m pytest -q
```

See the [CHANGELOG](../CHANGELOG.md) for release validation results.

<!-- BEGIN KINECTTRACE_CUDA_RUNTIME -->
## CUDA 12 runtime

The native driver (`libfreenect2.so.0.4.0`) links `libcudart.so.12`. KinectTrace does not bundle the CUDA runtime; install the NVIDIA CUDA 12 runtime from NVIDIA before loading the driver. Check that it is installed:

```
ldconfig -p | grep libcudart.so.12
```
<!-- END KINECTTRACE_CUDA_RUNTIME -->
