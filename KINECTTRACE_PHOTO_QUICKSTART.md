# KinectTrace V1 — Photo Evidence Quick Start

LightingTrace measures encoded RGB image intensity; it does not measure lux, identify
lighting sources, diagnose scene exposure, or automatically crop a photograph.
Original images remain unchanged. White borders in source images are measured.

## Install from this repository

From the repository root (Python 3.10+):

```bash
python3 -m pip install ./lightingtrace_v3
python3 -m pip install '.[geometry]'
```

For a fresh environment, `pip` resolves dependencies automatically. Optional native
Kinect depth replay requires a separately built native helper; it is not required
for standalone photo examination.

## Photo-only graphical examiner

```bash
kinecttrace gui
```

Open the printed local URL. Use **Open Photo** to select JPG/PNG imagery.
The original photo appears on the left, a spatial brightness map in the center,
and measurements, histogram, ROI summary, and source integrity on the right.

## Standalone reporting

```bash
kinecttrace analyze /path/to/photo.jpg
kinecttrace verify /path/to/photo.jpg --roi 10,20,30,40
```

The `analyze` command writes JSON, text, spatial map, and histogram separately
under `~/Downloads/lightingtrace_reports/` by default.

## Independent Python API

```python
from lightingtrace import examine_image
report = examine_image('/path/to/photo.jpg', regions={'sample': (10,20,30,40)})
print(report['rgb']['whole_image']['luma_mean'])
```

KinectTrace examiner and LightingTrace are separate Python distributions in the
same Git repository. Geometry measurement requires preserved calibrated 3D data;
it does not infer metric geometry from an ordinary still photo.

## Evidence handling

SHA-256 is a hash of the original file, not a proof of authenticity. The source
image is not modified. ROI coordinates are recorded; reported brightness values
include camera response and scene reflectance as well as illumination.
