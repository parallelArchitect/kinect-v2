"""Compatibility import: canonical implementation lives in kinecttrace package."""
from kinecttrace import _native_recording_adapter as _impl
import sys as _sys
_sys.modules[__name__] = _impl
