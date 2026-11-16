"""Offline examiner visualizations. Original source images are never modified."""
from __future__ import annotations
from pathlib import Path


def _load_image(path):
    import cv2
    p = Path(path)
    image = cv2.imread(str(p), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f'Cannot decode RGB evidence image: {p}')
    return image


def select_regions(path: str | Path) -> dict[str, tuple[int, int, int, int]]:
    """Interactive examiner rectangle selection; requires an active graphical desktop."""
    import cv2
    frame = _load_image(path)
    title = 'LightingTrace: drag ROIs, Enter to accept, Esc when finished'
    try:
        boxes = cv2.selectROIs(title, frame, showCrosshair=True, fromCenter=False)
    finally:
        cv2.destroyWindow(title)
    return {f'examiner_roi_{i:03d}': tuple(map(int, box)) for i, box in enumerate(boxes, 1)
            if box[2] > 0 and box[3] > 0}


def render_spatial_map(image_path: str | Path, output: str | Path,
                       rois: dict[str, tuple[int, int, int, int]] | None = None,
                       tile_size: int = 64) -> dict:
    """Tile-mean RGB-derived luma over exact camera pixels (not estimated lux).

    Full-image coverage is maintained. Edge tiles use their actual pixel count.
    Fixed 0..255 scale makes independent captures directly visually comparable.
    """
    import numpy as np
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    from .core import LUMA
    if tile_size < 1 or tile_size > 4096:
        raise ValueError('tile_size must be in [1, 4096] pixels')
    bgr = _load_image(image_path)
    h, w = bgr.shape[:2]
    # RGB weighted luma on the same encoded 8-bit pixels used by analyze_frame.
    y = (bgr[:, :, 2].astype(np.float64) * LUMA[0] +
         bgr[:, :, 1].astype(np.float64) * LUMA[1] +
         bgr[:, :, 0].astype(np.float64) * LUMA[2])
    rows = (h + tile_size - 1) // tile_size
    cols = (w + tile_size - 1) // tile_size
    means = np.empty((rows, cols), dtype=np.float64)
    for row in range(rows):
        for col in range(cols):
            patch = y[row*tile_size:min(h,(row+1)*tile_size),
                      col*tile_size:min(w,(col+1)*tile_size)]
            means[row, col] = float(patch.mean())

    fig, (ax_rgb, ax_map) = plt.subplots(1, 2, figsize=(15, 6), constrained_layout=True)
    ax_rgb.imshow(bgr[:, :, ::-1])
    ax_rgb.set_title('Original RGB evidence (unaltered pixels)')
    # nearest-neighbor preserves exactly one color per measured tile
    hm = ax_map.imshow(means, origin='upper', extent=(0, cols*tile_size, rows*tile_size, 0),
                       vmin=0, vmax=255, cmap='viridis', interpolation='nearest')
    ax_map.set_xlim(0,w); ax_map.set_ylim(h,0)
    ax_map.set_title(f'RGB luma — {tile_size}px tile means')
    cb = fig.colorbar(hm, ax=ax_map, shrink=.75)
    cb.set_label('RGB-derived 8-bit luma (0–255), NOT lux')
    for ax in (ax_rgb,ax_map):
        ax.set_xlim(0,w); ax.set_ylim(h,0)
        ax.set_xlabel('RGB pixel x'); ax.set_ylabel('RGB pixel y')
        for name, xywh in (rois or {}).items():
            x0,y0,rw,rh = xywh
            ax.add_patch(Rectangle((x0,y0),rw,rh,fill=False,edgecolor='red',linewidth=1.8))
            ax.text(x0,max(0,y0-4),name,fontsize=8,color='white',
                    bbox={'facecolor':'black','alpha':.75,'pad':1})
    fig.suptitle('KinectTrace / LightingTrace — spatial lighting evidence')
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output, dpi=130)
    plt.close(fig)
    return {'method':'non-overlapping, area-aware tile mean of encoded RGB luma',
            'tile_size_px':tile_size, 'grid_rows':rows, 'grid_cols':cols,
            'coverage_pixels':w*h, 'grid_luma_min':float(means.min()),
            'grid_luma_max':float(means.max()),
            'luma_scale':'0..255 fixed; not lux', 'output':str(output)}


def render_histogram(measurements: dict, output: str | Path) -> None:
    """Plot full-frame and selected ROI 8-bit luma histograms."""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    if measurements['source']['type'] != 'rgb_image':
        raise ValueError('Histograms require original RGB image evidence')
    fig,ax=plt.subplots(figsize=(10,5))
    whole=measurements['whole_image']
    ax.plot(range(256),whole['luma_histogram_256'],label='Full RGB frame',lw=1.5)
    for name,reg in measurements['regions'].items():
        ax.plot(range(256),reg['luma_histogram_256'],label=name,alpha=.8,lw=1)
    ax.set_xlim(0,255)
    ax.set_xlabel('Encoded RGB-derived luma (0–255)')
    ax.set_ylabel('Pixel count (not normalized)')
    ax.set_title('LightingTrace — RGB image intensity distribution')
    ax.legend(loc='upper right')
    ax.grid(alpha=.2)
    fig.tight_layout()
    output = Path(output)
    output.parent.mkdir(parents=True,exist_ok=True)
    fig.savefig(output,dpi=140)
    plt.close(fig)
