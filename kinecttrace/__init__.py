"""Optional KinectTrace high-level APIs over preserved, verified evidence.

No sensor acquisition, implicit file generation, directory scans or source writes.
"""
from .lighting import examine_lighting

__all__ = ['examine_lighting']
