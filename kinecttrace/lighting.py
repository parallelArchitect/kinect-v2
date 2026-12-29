"""One-call LightingTrace analysis of an exact KinectTrace paired RGB frame."""
from __future__ import annotations

from pathlib import Path
from collections.abc import Mapping


def examine_lighting(recording, frame: int, *, regions=None, evidence_dir=None,
                     tile_size: int = 64, config=None):
    """Examine exactly one preserved, pair-indexed Kinect RGB frame.

    Parameters
    ----------
    recording:
        The existing KinectTrace 3D evidence directory containing
        pairing_report.json, pose_report.json and native_xyz.csv, OR the
        original recording directory when ``evidence_dir`` is also supplied.
    frame:
        Zero-based **pair index** (not color sequence number).
    regions:
        Optional {name: (x, y, width, height)} in original RGB pixels.
    evidence_dir:
        Explicit paired-evidence directory when recording is the raw recording.
        This avoids searching or silently selecting a mismatched dataset.

    Returns the standard LightingTrace report, plus source-frame provenance in
    ``result['kinecttrace']``. The original evidence is never modified.
    """
    if isinstance(frame, bool) or not isinstance(frame, int):
        raise TypeError('frame must be a zero-based integer pair index')
    if regions is not None and not isinstance(regions, Mapping):
        raise TypeError('regions must be a mapping of names to (x,y,w,h)')
    # Native archives use the existing hash-verified pixel measurement API.
    path = Path(recording).expanduser().resolve(strict=True)
    if evidence_dir is None and (path / 'kinect/rgb_evidence/manifest.json').is_file():
        if tile_size != 64 or config is not None:
            raise ValueError('Native lighting does not support tile_size/config overrides')
        from kinecttrace_pulse_api import examine_lighting_frame
        result = examine_lighting_frame(path, frame)
        if regions is not None:
            result['regions'] = {}
            for name, roi in regions.items():
                if not isinstance(roi, (tuple, list)) or len(roi) != 4 or any(type(v) is not int for v in roi):
                    raise ValueError('ROI must contain four integer pixel coordinates')
                x, y, w, h = roi
                if x < 0 or y < 0 or w <= 0 or h <= 0 or x+w > 1920 or y+h > 1080:
                    raise ValueError('ROI outside native color frame')
                measured = examine_lighting_frame(path, frame, roi=roi)['lighting']['forehead']
                measured['status'] = 'EXAMINER_SUPPLIED_ROI'
                result['regions'][name] = measured
        result['kinecttrace'] = {key: result[key] for key in
            ('recording', 'frame_index', 'color_seq', 'source_frame_sha256', 'frame_sha256_status')}
        return result
    from kinecttrace_examiner.evidence import Evidence
    from lightingtrace import examine_image

    recording_path = Path(recording).expanduser().resolve(strict=True)
    data_path = (Path(evidence_dir).expanduser().resolve(strict=True)
                 if evidence_dir is not None else recording_path)
    evidence = Evidence(data_path)
    if evidence_dir is not None and evidence.recording != recording_path:
        raise ValueError('Evidence source recording does not match requested recording')
    if not 0 <= frame < len(evidence.pairs):
        raise IndexError(f'Frame pair {frame} outside 0..{len(evidence.pairs)-1}')

    source = evidence.image_paths[frame]  # validated inside original recording
    pair = evidence.pairs[frame]
    result = examine_image(source, regions=regions, tile_size=tile_size,
                           config=config)
    result['kinecttrace'] = {
        'pair_index': frame,
        'total_pairs': len(evidence.pairs),
        'color_index': pair['color_index'],
        'depth_index': pair.get('depth_index'),
        'color_timestamp_ticks': pair['color_timestamp'],
        'depth_timestamp_ticks': pair.get('depth_timestamp'),
        'source_recording': str(evidence.recording),
        'evidence_dir': str(evidence.data_dir),
        'pairing_report_sha256': evidence.input_sha256['pairing_report.json'],
        'pose_report_sha256': evidence.input_sha256['pose_report.json'],
        'native_xyz_sha256': evidence.input_sha256['native_xyz.csv'],
    }
    return result
