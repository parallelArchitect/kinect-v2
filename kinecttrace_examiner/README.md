# KinectTrace Examiner — integrated evidence UI / reusable API

This package preserves the **working** KinectTrace screenshot viewer in independent evidence, HTTP, UI, and CLI modules. It reads preserved `pairing_report.json`, `pose_report.json`, and `native_xyz.csv`, optionally the existing V2 `report.json` and `measurements.csv`. It does **not** run YOLO, resample depth, create joint estimates, filter frames, change source recordings or write reports.

## Install in existing `~/kinect_v2_research` Git workspace

Apply the supplied Git patch from inside your clean research repository (see parent delivery instructions). Then:

```bash
source ~/kinect_v2/.venv/bin/activate
python -m unittest discover -s kinecttrace_examiner/tests -p 'test_examiner.py' -v
python -m kinecttrace_examiner --self-test
python -m kinecttrace_examiner --data ~/kinect_v2/results/biomechanics/knee_front_voice/3d --no-v2 --start 258
```

The browser opens at `http://127.0.0.1:8765/?frame=258`. Ctrl+C stops the localhost server.

## Developer API — no UI required

```python
from kinecttrace_examiner import Evidence

ev = Evidence('~/kinect_v2/results/biomechanics/knee_front_voice/3d')
frame = ev.frame(258)  # JSON-compatible structured evidence
print(frame['markers_rgb_px'], frame['sampled_xyz'])
```

`Evidence(data_dir, v2_dir=None)` offers `.pairs`, `.frame(index)`, `.image_paths`, `.input_sha256`, `.joints`, and `.v2` for reuse by other developer tools. `handler_for(evidence)` is an optional standalone HTTP adapter. `python -m kinecttrace_examiner` is the complete user-facing workflow.

## Examiner HTTP read-only endpoints

- `/` — browser UI with RGB + 2D pose overlay + XYZ samples and V2 measurements
- `/api/manifest` — recording/pair counts and SHA-256 source hashes
- `/api/frame?i=258` — machine-readable evidence for a selected pair
- `/rgb?i=258` — **original unmodified RGB image bytes** for selected pair

HTTP server is loopback-only, no writes and no external library dependencies. Evidence source paths are validated against traversal, pose/timestamp coupling is verified and source hashes are recorded. `valid=true` means a stored XYZ row was marked valid, **not** that the sample is an anatomical joint center. Analyzer modules remain independent and are not replaced by the viewer.

**Current scope:** original RGB, stored 2D keypoints, sampled depth-camera XYZ, optional V2 scalar measurements. Full raw depth images and interactive whole-cloud 3D rendering are *not* included or claimed to be implemented.

Do not delete previous scripts, recordings, or validation outputs as part of this patch. No change to earlier measurement APIs.

## V2 — Actual depth and preserved PLY inspection

Adds **modalities to this same viewer**, not another UI or analysis pipeline.

- **RGB + 2D:** original unmodified RGB image, stored YOLO keypoints, depth-camera XYZ and timestamps.
- **Actual depth:** decoded Kinect v2 Float32 (mm) from *the original native recording* using the existing `libfreenect2-metal` replay API. An examiner must explicitly request each frame. The original decoded Float32 array is stored once in an independent derived cache, with SHA-256, exact source depth timestamp and helper binary hash. The PNG is display-only contrast scaling; click a pixel for its exact native millimeter value. Missing/invalid pixels have null measurements.
- **3D point cloud:** exact-pair, preexisting `native_xyz.csv_pair_XXXX.ply` artifacts are read directly, hashed, and displayed with mouse rotation, zoom and point inspection. The browser preview is sampled deterministically for responsiveness; the full PLY remains unchanged. The UI lists saved PLY frame pairs so it never substitutes a different frame without the examiner choosing it.

No YOLO inference, point reconstruction, frame classification, or clinical interpretation. No `BLOCKED` geometry policy. `Evidence.frame()` and previously committed APIs are unchanged; `Evidence.cloud(pair_index)` and standalone `read_ply()` are new modular APIs.

### Build the native depth replay adapter once (Ubuntu)

This uses the *same already-built local* `~/kinect_v2/libfreenect2-metal` driver used by earlier native 3D extraction. It needs `g++` and the existing library/config headers; no CUDA dependency is introduced.

```bash
cd ~/kinect_v2_research
source ~/kinect_v2/.venv/bin/activate
python -m kinecttrace_examiner.build_depth_export
```

Expected executable: `~/kinect_v2_research/bin/kinecttrace_depth_export`.

### Run the same integrated examiner

```bash
python -m kinecttrace_examiner \
  --data ~/kinect_v2/results/biomechanics/knee_front_voice/3d \
  --no-v2 --start 258 \
  --depth-helper ~/kinect_v2_research/bin/kinecttrace_depth_export
```

Choose **Actual depth** then **Load actual depth from native recording** to export ONE specifically selected pair's depth on demand. It is not a blind batch-processing operation. Each derived result is written under `~/kinect_v2_research/results/examiner_depth_cache`, outside original source recordings; replay cache entries cannot be silently overwritten. Subsequent views reuse cached frame and verify SHA-256.

Choose **3D point cloud**, then choose an existing saved PLY frame and **Jump to saved PLY**. Preserved PLY files were not exported for every frame; for those without a PLY the UI explicitly says it is unavailable. No geometry is synthesized.

### New developer interfaces

```python
from kinecttrace_examiner import Evidence, read_ply, render_depth, sample_depth

examiner = Evidence('~/kinect_v2/results/biomechanics/knee_front_voice/3d')
frame_258 = examiner.frame(258)
cloud_300 = examiner.cloud(300)  # None if no exact-pair saved PLY
# read_ply('any_supported_cloud.ply') also works independently of the recording
```

Local HTTP endpoints:

- `GET /api/cloud?i=300` — exact pair's preserved PLY preview, all-vertex bounds and original SHA-256
- `GET /api/depth/status?i=258` — availability, source timestamp and cache provenance
- `POST /api/depth/export?i=258` — explicit single-frame native replay export, only when helper is configured
- `GET /depth/preview?i=258` — nonquantitative contrast PNG from cached *decoded original* Float depth
- `GET /api/depth/sample?i=258&x=10&y=20` — exact decoded depth millimeters of depth pixel

`read_ply()` supports scalar-property ASCII and little-endian binary PLY, including the existing RGBXYZ format. It rejects unsupported encodings, malformed headers, implausible counts, and truncated records. It does not rewrite/repair invalid geometry. Cached depth provenance is checked on each access.

### Tests and validation boundary

```bash
python -m unittest discover -s kinecttrace_examiner/tests -v
python -m kinecttrace_examiner --self-test
```

Synthetic tests cover native float layout/PNG/sample API, binary/ASCII PLY parsing, exact-frame associations, HTTP routes and cache integrity. Actual-device library compilation and native replay extraction require the user's Ubuntu libfreenect2 build and are **not confirmed by synthetic tests**. Only report those as PASS after running against the preserved recording.

## KinectTrace native-log findings in the same examiner (optional)

Pass `--forensic-report /absolute/path/to/kinecttrace_integrated_report.json`
when starting the existing examiner. This does not run another analysis or
change existing point-cloud, RGB, or depth APIs. The **KinectTrace forensic
findings** panel displays the recording integrity summary, original timestamped
parser reports, indexed depth gaps and residual ranges. Selecting a parser
report retrieves the **original native.log line**, with bounded context and
revalidated SHA-256. The report and all declared sources must pass hash
verification before the examiner starts. No report is created or overwritten.

The report may refer to a **different recording** from the 3D/pose examiner.
The panel explicitly declares whether recording directories match and does
**not** automatically jump between loss sequence numbers and RGB/depth/PLY
pairs: that correlation requires an independently verified index mapping.
Exact-pair PLY/depth viewing remains unchanged and separately provenanced.

HTTP endpoints (available only with `--forensic-report`):

- `GET /api/diagnostics` — validated report summary, parser report references,
  indexed depth gaps, residual ranges, and limitations.
- `GET /api/diagnostics/native-line?line=N` — original native diagnostic log
  line with two lines of context and source SHA-256. Only the one verified native
  log can be served; arbitrary file paths are rejected.

Example (use an existing dataset matching `--data`):

```bash
python -m kinecttrace_examiner \
  --data ~/kinect_v2/results/biomechanics/knee_front_voice/3d \
  --no-v2 \
  --forensic-report ~/kinect_v2_research/results/kinecttrace_usb_validation_20261110T082628Z/kinecttrace_integrated_report.json
```
