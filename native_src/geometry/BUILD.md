# KinectTrace geometry module: source and build notes

License: MIT (`LICENSE`, the KinectTrace native runtime license). Copyright 2026 parallelArchitect.

Binary: `_kinecttrace_geometry.so`, SHA-256 `08ad339ea5f705d84aad0d5f47a4cadd41709b62532be3dcf0f839aa75dad57d` (package copy `kinecttrace/_kinecttrace_geometry.so` and Release copy are identical).
Source: `kinecttrace/_geometry_native.cpp`, tracked in Git with no uncommitted changes and not newer than the binary.

This evidence supports, but does not prove, that this is the exact source of the binary. No rebuild comparison was performed.

## Recorded from the binary

- Compiler: GCC: (Ubuntu 14.2.0-19ubuntu2) 14.2.0
- Linked libraries: libfreenect2.so.0.4 libstdc++.so.6 libc.so.6 
- Runtime search path: $ORIGIN

## Build declaration in this repository

No build declaration was found in pyproject.toml, setup.py or setup.cfg; the original build command was not recorded.
