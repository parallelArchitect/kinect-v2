"""Read-only host timing measurements; no GPU execution or acquisition."""
from statistics import median
from math import ceil

STAGES = {
    'camera_read': ('read_start_ns', 'read_end_ns'),
    'writer': ('writer_start_ns', 'writer_end_ns'),
    'depth': ('writer_end_ns', 'depth_end_ns'),
    'resize': ('pose_start_ns', 'resize_end_ns'),
    'predict_host': ('resize_end_ns', 'predict_end_ns'),
    'pose_inclusive': ('pose_start_ns', 'pose_end_ns'),
    'roi': ('pose_end_ns', 'roi_end_ns'),
    'other': ('roi_end_ns', 'loop_end_ns'),
    'processing_total': ('read_end_ns', 'loop_end_ns'),
}


def summarize_timing(rows):
    """Consume already governed rows once; overlapping stages are not additive."""
    values = {name: [] for name in STAGES}
    first = None
    for row in rows:
        measured = {}
        for name, (a, b) in STAGES.items():
            if row.get(a) is not None and row.get(b) is not None:
                ms = (row[b] - row[a]) / 1e6
                values[name].append(ms)
                measured[name] = ms
        if first is None:
            first = {'depth_seq': row['depth_seq'], 'color_seq': row['color_seq'], 'ms': measured}
    summary = {}
    for name, samples in values.items():
        if samples:
            ordered = sorted(samples)
            summary[name] = {'count': len(samples), 'median_ms': median(ordered),
                             'p95_ms': ordered[ceil(.95 * len(ordered))-1], 'max_ms': ordered[-1]}
    return {'first_frame': first, 'stages': summary}
