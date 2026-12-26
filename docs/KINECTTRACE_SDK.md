# KinectTrace SDK 0.3.0

KinectTrace is a modular Kinect v2 developer SDK with
evidence-based forensic examination capabilities.

## Installation

From the source checkout:

```bash
python -m pip install .
```

## Developer CLI

```bash
kinecttrace --help
kinecttrace instruments
kinecttrace api
kinecttrace api Core
kinecttrace examples
kinecttrace gui --help
kinecttrace analyze --help
kinecttrace verify --help
```

The installed CLI provides SDK discovery and existing
LightingTrace examiner commands.

Hardware acquisition and forensic reconciliation currently
use separately validated local workflows. They are not
advertised as portable public CLI commands.

## Python API

Discover registered instruments:

```python
from kinecttrace.core import instrument_registry

print(instrument_registry())
```

Other Core interfaces include:

- examine_case
- examine_native_hardware
- examine_preserved_evidence
- native_hardware_instrument_registry
- preserved_examiner_instrument_registry

Inspect their signatures using:

```bash
kinecttrace api Core
```

## SDK Components

- Core: examination orchestration
- Governor: evidence contracts and reconciliation
- FrameTrace: frame and handoff diagnostics
- USBTrace: USB evidence analysis
- PulseTrace: optical pulse examination
- IntegrityTrace: preserved evidence verification
- Recording: native recording interfaces
- Hardware: hardware evidence examination

## Scientific and Evidence Requirements

Original recordings must remain immutable.

Preserve source hashes, timestamps, sequences,
RGB/depth/IR evidence, and available calibration.

A passing acquisition contract applies to the recording
examined. It does not guarantee that future recordings
cannot exhibit intermittent sequence gaps.

Missing evidence must be reported explicitly.
Do not replace measurements with inferred values.

## Optional Capabilities

Native geometry, camera access, and LightingTrace may
require additional dependencies and hardware.

Availability must be checked at runtime.
Avoid machine-specific absolute paths in SDK code.

## Validation

The December 26, 2026 acceptance evidence includes
a successful 901-frame synchronized Kinect v2 + Vibeat
recording with full camera contract PASS.

Earlier recordings exhibited intermittent depth/IR
sequence gaps. Their underlying cause remains unresolved.

Consult the maintained acceptance reports for details.

## Development Policy

- Keep acquisition and research repositories separate.
- Preserve the frozen December 9 acquisition baseline.
- Reuse canonical instruments rather than duplicate them.
- Keep generated artifacts and private recordings out of Git.
- Require explicit review before committing SDK changes.
