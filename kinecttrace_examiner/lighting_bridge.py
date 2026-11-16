"""Optional LightingTrace API binding; source-tree override for developers only."""
from __future__ import annotations
import importlib
import sys
from pathlib import Path

def load_analyzer(package_root=None):
    """Load installed LightingTrace, or a specifically selected development checkout."""
    if package_root is not None:
        root = Path(package_root).expanduser().resolve(strict=True)
        if not (root / "lightingtrace" / "evidence_api.py").is_file():
            raise FileNotFoundError(f"LightingTrace package not found: {root}")
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
    from lightingtrace import examiner_selection
    return examiner_selection

def lighting_for_pair(evidence, index: int, analyzer, roi=None):
    if not 0 <= index < len(evidence.pairs):
        raise IndexError("Pair index outside recording")
    source = evidence.image_paths[index]
    name = "examiner_selection"
    result = analyzer(source, roi_xywh={name: roi} if roi is not None else {}, tile_size=64)
    return {"pair_index": index,
            "color_index": evidence.pairs[index]["color_index"],
            "color_timestamp_ticks": evidence.pairs[index]["color_timestamp"],
            **result}
