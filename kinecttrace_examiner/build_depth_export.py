"""Build only the optional native depth replay bridge using the existing driver."""
from __future__ import annotations
import argparse
import subprocess
from pathlib import Path


def build(driver_root, output):
    driver = Path(driver_root).expanduser().resolve()
    output = Path(output).expanduser().resolve()
    configs = sorted((driver / 'build').rglob('libfreenect2/config.h'))
    libraries = sorted((driver / 'build').rglob('libfreenect2.so'))
    if not configs or not libraries:
        raise FileNotFoundError('Existing libfreenect2-metal build/config.h or library not found')
    library = libraries[0]
    source = Path(__file__).with_name('native_depth_export.cpp')
    cmd = ['g++', '-std=c++11', '-O2', '-I', str(driver / 'include'),
           '-I', str(configs[0].parent.parent), str(source), str(library),
           '-Wl,-rpath,' + str(library.parent), '-pthread', '-o', str(output)]
    output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(cmd, check=True)
    print('DEPTH_HELPER_BUILT:', output)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--driver', type=Path, default=Path.home() / 'kinect_v2/libfreenect2-metal')
    p.add_argument('--output', type=Path, default=Path.home() / 'kinect_v2_research/bin/kinecttrace_depth_export')
    args = p.parse_args()
    build(args.driver, args.output)


if __name__ == '__main__':
    main()
