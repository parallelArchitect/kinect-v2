# Modified libfreenect2 driver: build notes

License: Apache-2.0 (libfreenect2 is dual-licensed Apache-2.0 / GPL-2 and is distributed here under Apache-2.0). Original notices: `LICENSE`, `APACHE20`, `GPL2`, `CONTRIB`.

Binary: `libfreenect2.so.0.4.0`, SHA-256 `b6cb3c60749a643b7b03657129af83cc94f41821e53063855f75f516aa4e9379` (Release asset).

## Correspondence to the binary

This tree is the source directory the validated build was configured from (`CMAKE_HOME_DIRECTORY` of its build), filtered to source files by an allowlist. Checked driver source paths have no modification time newer than the validated binary. This supports, but does not prove, exact correspondence; no rebuild comparison was performed.

Distributed code and build files are annotated with distribution modification notices. Earlier per-file upstream change status is not established. The distribution copy is filtered and includes notice comments. See `release/licenses/libfreenect2/MODIFICATIONS.txt`.

## Build

CMake options recorded from the validated build:

```
cmake -S . -B build -DBUILD_CALIBRATION_TOOLS="OFF" -DBUILD_EXAMPLES="ON" -DBUILD_OPENNI2_DRIVER="ON" -DBUILD_SHARED_LIBS="ON" -DBUILD_STREAMER_RECORDER="OFF" -DBUILD_TESTING="OFF" -DCMAKE_BUILD_TYPE="Release" -DCMAKE_CXX_FLAGS="" -DENABLE_ASAN="OFF" -DENABLE_COVERAGE="OFF" -DENABLE_CUDA="ON" -DENABLE_FUZZING="OFF" -DENABLE_METAL="OFF" -DENABLE_OPENCL="ON" -DENABLE_OPENGL="ON" -DENABLE_PROFILING="OFF" -DENABLE_SANITIZERS="OFF" -DENABLE_STDLIB_HARDENING="OFF" -DENABLE_STRICT_WARNINGS="ON" -DENABLE_TEGRAJPEG="ON" -DENABLE_TSAN="OFF" -DENABLE_UBSAN="OFF" -DENABLE_UBSAN_IMPLICIT_CONVERSIONS="OFF" -DENABLE_VAAPI="ON" -DENABLE_VIDEOTOOLBOX="ON" -DENABLE_WARNINGS_AS_ERRORS="OFF" 
cmake --build build -j
```

A rebuilt library is not expected to be byte-identical to the validated binary.
