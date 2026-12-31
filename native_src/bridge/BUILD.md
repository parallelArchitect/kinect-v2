# KinectTrace capture bridge: source and build notes

License: MIT (`LICENSE`, the KinectTrace native runtime license). Copyright 2026 parallelArchitect.

Binary: `libkinecttrace_capture_bridge_verified.so`, SHA-256 `0376f097d04328cd0afe3eab1fcb5ca169674cf5cf7a0932e7e93b4835a44ec3` (Release asset).
Source: `experiments/gpu_mapping_live/depth_measure_research/limb_capture_fullrgb_bounded_v3.cpp`, `experiments/gpu_mapping_live/depth_measure_research/kinecttrace_independent_streams.hpp` and `tools/native/fps_watchdog/kinecttrace_fps_watchdog.hpp`, kept in their original relative layout so the `#include` paths resolve unchanged.

## Correspondence to the binary

This is the source preserved with the binary in the 2026-12-26 freeze. Supporting evidence:

- The preserved binary's hash equals the released binary's hash.
- The two headers were not modified after the freeze (file modification times).
- All 8 exported C symbols of the binary are defined in this source.

This evidence supports, but does not prove, that this is the exact source of the binary. No rebuild comparison was performed.

## Recorded from the binary

- Compiler: GCC: (Ubuntu 14.2.0-19ubuntu2) 14.2.0
- Linked libraries: libfreenect2.so.0.4 libstdc++.so.6 libgcc_s.so.1 libc.so.6 
- Runtime search path: ~/kinect_v2/libfreenect2-metal/build-forensic-validation/lib

## Build (reconstructed)

The original compile command was not recorded. A typical build against the driver in `../libfreenect2`, where `LIBFREENECT2_PREFIX` is that driver's install prefix:

```
cd experiments/gpu_mapping_live/depth_measure_research
g++ -O2 -fPIC -shared limb_capture_fullrgb_bounded_v3.cpp \
  -I"$LIBFREENECT2_PREFIX/include" -L"$LIBFREENECT2_PREFIX/lib" -lfreenect2 \
  -o libkinecttrace_capture_bridge_verified.so
```

A rebuilt library is not expected to be byte-identical to the validated binary.
