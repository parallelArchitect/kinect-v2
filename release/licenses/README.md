# Native Runtime & Third-Party Licenses

<!-- BEGIN KINECTTRACE_LICENSES -->
## Licenses

| Component | License | Source (repository) | License text (this folder) |
| --- | --- | --- | --- |
| KinectTrace SDK, v0.3.2 and later | AGPL-3.0-or-later | repository root | `LICENSE` in the repository root |
| KinectTrace releases before v0.3.2 | MIT | earlier tags | MIT text in each earlier release |
| Capture bridge (`native/libkinecttrace_capture_bridge_verified.so`) | MIT | `native_src/bridge/` | `kinecttrace/LICENSE` |
| Geometry module (`native/_kinecttrace_geometry.so`) | MIT | `native_src/geometry/` | `kinecttrace/LICENSE` |
| Modified libfreenect2 driver (`native/libfreenect2.so.0.4.0`) | Apache-2.0 | `native_src/libfreenect2/` | `libfreenect2/` (LICENSE, APACHE20, CONTRIB, MODIFICATIONS.txt) |
| Third-party code inside libfreenect2 | see each license | `native_src/libfreenect2/` | `libfreenect2/third_party/`, `libfreenect2/depends/LICENSES.txt` |
| Ultralytics YOLO (optional `live` extra) | AGPL-3.0 | installed from PyPI, not bundled | upstream |

Copyright 2026 parallelArchitect. The MIT license above applies only to the native components listed with it. Model weights are not distributed; Ultralytics downloads them under its own license.

Not bundled; each keeps its own license and is installed separately: NVIDIA CUDA 12 runtime, libusb-1.0, libturbojpeg, GLFW 3, OpenCL ICD loader, OpenGL, libudev.
<!-- END KINECTTRACE_LICENSES -->
