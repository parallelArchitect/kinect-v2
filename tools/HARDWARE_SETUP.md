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

### Validated NVIDIA CUDA 12.6 configuration

```bash
python -m pip install torch==2.10.0+cu126 torchvision==0.25.0+cu126 --index-url https://download.pytorch.org/whl/cu126
python -m pip install '.[live]'
python -m pip check
```

### Native runtime installation

Once the verified native package is available:

```bash
bash tools/install_native.sh
kinecttrace record --preflight
```

Configure your own ESP32 serial device and Vibeat Bluetooth address.
Native runtime libraries are required for live recording, not offline examination.

