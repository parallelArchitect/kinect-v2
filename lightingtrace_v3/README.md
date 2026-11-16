# KinectTrace / LightingTrace v3 — independent lighting-evidence instruments

**Scope:** offline, read-only measurements of pixels captured by the Kinect and its existing preserved metadata. This is NOT a replacement for the Kinect driver, depth registration, V7 rPPG estimator, or a lux meter. A bright surface in an image can be a light source or a reflector. Encoded pixel values do not determine room irradiance or lux.

## Contents / import contracts

- `lightingtrace.instruments.measure_rgb(rgb_uint8, regions=None)` — RGB array, `HxWx3`, **RGB** order; RGB histograms, luma distributions, endpoint counts (one/all channels), percentiles, ROI metrics.
- `lightingtrace.instruments.spatial_tiles(rgb_uint8, tile_size=64)` — full field-of-view, area-aware tiled brightness, exact pixel coordinates including edge tiles.
- `lightingtrace.instruments.measure_ir(ir_native, regions=None)` — *optional* independent 2-D native IR intensity statistics. No implicit RGB registration, no assumed 8-bit dynamic range or IR saturation ceiling.
- `lightingtrace.instruments.measure_timeline([(t_seconds, luma), ...])` — ordered sample timing, raw intensity variability; no invented frame rate.
- `lightingtrace.instruments.evaluate_rgb(rgb_measurements, config=None)` — observation-only default; warnings only when explicit configured limits exist. Available keys: `max_clipped_fraction` (0..1), `min_luma`, `max_luma` (0..255). Such limits must be justified by the examiner/application; the instrument does not claim a universal acceptable scene histogram.
- `lightingtrace.evidence_api.examine_image(path, regions=None, tile_size=64, config=None, ir_path=None, camera_metadata=None)` — explicitly selected image evidence, SHA-256, independent instrument outputs, serializable return contract.
- `lightingtrace.evidence_api.examiner_selection(path, roi_xywh, tile_size=64, config=None)` — callable integration seam for existing KinectTrace web examiner; host handles source selection, navigation, browser ROI drawing and HTTP access policies. No remote server is spawned by this module.
- `lightingtrace.evidence_api.render_professional_report(report)` — professional plaintext forensic report.
- Backward-compatible `lightingtrace.core`/`lightingtrace.visual`/`python -m lightingtrace` from v2 retained; old baseline logic is available only there until baseline harmonization is validated.

## Install and test (Ubuntu project venv)

```bash
cd ~/kinect_v2_research
unzip ~/Downloads/lightingtrace_v3_modular.zip
cd lightingtrace_v3
~/kinect_v2/.venv/bin/python -m unittest discover -s tests -v
```

## Analyze your preserved Kinect RGB image (offline, no interactive window)

```bash
cd ~/kinect_v2_research/lightingtrace_v3
IMG="$HOME/kinect_v2_research/results/kinecttrace_live_20261114T023650_549992Z/recording/frames/color/0000000051.jpg"
~/kinect_v2/.venv/bin/python -m lightingtrace.pro \
  --image "$IMG" --roi wall=1300,90,350,250 \
  --output-dir "$HOME/kinect_v2_research/results/lightingtrace_exam_001"
```

`--roi` coordinates above are an **illustrative examiner selection** within the known 1920×1080 frame, NOT a validated physical wall segmentation. Omit `--roi` to measure the full field of view only. Nothing changes the original JPEG. Outputs: `lighting_report.txt`, `lighting_report.json`, `spatial_map.png`, `histogram.png`.

Optional: `--tile-size 32`, `--ir preserved_native_ir.png`, `--metadata camera_fields.json`, `--limits examiner_limits.json` (all explicitly supplied files only). No camera-control commands are called. Native exposure/gain/gamma must be explicitly supplied; the analyzer never fabricates them from RGB brightness.

### Third-party Python SDK example

```python
import cv2
from lightingtrace.instruments import measure_rgb, spatial_tiles, evaluate_rgb
from lightingtrace.evidence_api import examiner_selection

bgr = cv2.imread('/existing/preserved_rgb.jpg', cv2.IMREAD_COLOR)
if bgr is None:
    raise ValueError('Cannot read evidence image')
rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
frame = measure_rgb(rgb, {'examiner_region': (150, 150, 100, 100)})
tiles = spatial_tiles(rgb, tile_size=64)
findings = evaluate_rgb(frame)  # INFO only without user-configured thresholds
# Or let existing examiner choose evidence and supply pixel ROI coordinates:
result = examiner_selection('/existing/preserved_rgb.jpg', {'examiner_region':[150,150,100,100]})
```

## Scientific cautions and acceptance boundaries

1. Histogram intensity represents light **captured from** surfaces; not guaranteed to be illumination emitted *by* them. Camera settings, geometry and reflectance alter RGB values.
2. Zero/255 channel values are **endpoint measurements**, not automatic over/underexposure findings. V3 reports fractions, all-vs-any-channel differences and spatial tile location; user-defined limits are optional.
3. Native IR is independent; no accidental RGB/IR coordinate equivalence. Existing tape-validated depth remains outside this instrument.
4. A single image cannot measure temporal light stability/flicker. Use `measure_timeline` with genuinely timestamped samples.
5. The host must enforce path safety/access control and avoid exposing arbitrary server files; this module accepts already-authorized selections.
6. No code from v3 is yet installed into the existing `kinecttrace_examiner` server: route handlers and examiner HTML are not present in the supplied files. `examiner_selection` is the tested integration API.
7. No source evidence, V7, or native depth code is modified by this package.

## Executed local verification

- 14 Python unit/integration tests PASS (synthetic frame and IR evidence, generated files, SHA preservation, v2 regressions).
- Independently parsed one user-uploaded preserved `heart_rgb_20261114T045833Z(1).jsonl`: **853 ROI events**, three regions, measured median cadence ~29.858 Hz; this is ROI sample cadence, not verified RGB camera FPS.
- Direct testing against the actual KinectTrace web server has **not** been performed because its source was not supplied.
