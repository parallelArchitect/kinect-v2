"""LightingTrace v3 independent scientific instruments.

No hardware commands, camera connections, or persistence. Inputs are NumPy arrays;
all scene measurements are encoded pixel intensities, not illuminance (lux).
"""
from __future__ import annotations
import math
from collections.abc import Mapping

import numpy as np

LUMA_RGB = np.array([0.299, 0.587, 0.114], dtype=np.float64)


def _rgb_array(rgb):
    arr = np.asarray(rgb)
    if arr.ndim != 3 or arr.shape[-1] != 3 or arr.dtype != np.uint8 or min(arr.shape[:2]) == 0:
        raise ValueError('RGB evidence must be nonempty HxWx3 uint8, RGB channel order')
    return arr


def _rect(roi, shape):
    if not isinstance(roi, (tuple, list)) or len(roi) != 4 or any(type(v) is not int for v in roi):
        raise ValueError('ROI must be four integers (x,y,w,h)')
    x,y,w,h = roi
    H,W = shape[:2]
    if w <= 0 or h <= 0 or x < 0 or y < 0 or x+w > W or y+h > H:
        raise ValueError(f'ROI outside image bounds ({W}x{H}): {roi}')
    return x,y,w,h


def _stats_rgb(arr, rect=None):
    n = int(arr.shape[0] * arr.shape[1])
    rgb = arr.astype(np.float64)
    luma = np.rint(rgb @ LUMA_RGB).astype(np.uint8)
    hist = np.bincount(luma.ravel(), minlength=256).astype(int)
    channel_hist = {name: np.bincount(arr[:,:,i].ravel(), minlength=256).astype(int).tolist()
                    for i,name in enumerate(('red','green','blue'))}
    any0 = np.any(arr == 0, axis=2)
    any255 = np.any(arr == 255, axis=2)
    all0 = np.all(arr == 0, axis=2)
    all255 = np.all(arr == 255, axis=2)
    values = {'pixels': n,
        'rgb_mean': [float(x) for x in rgb.mean(axis=(0,1))],
        'luma_mean': float(luma.mean()), 'luma_median': float(np.median(luma)),
        'luma_std': float(luma.std()),
        'luma_percentiles': {str(p):float(np.percentile(luma,p)) for p in (1,5,25,75,95,99)},
        'luma_histogram_256': hist.tolist(),
        'rgb_histograms_256': channel_hist,
        'luma_zero_count': int(hist[0]), 'luma_255_count': int(hist[255]),
        'any_channel_zero_pixels': int(any0.sum()),
        'any_channel_255_pixels': int(any255.sum()),
        'all_channels_zero_pixels': int(all0.sum()),
        'all_channels_255_pixels': int(all255.sum()),
        'any_channel_zero_fraction':float(any0.mean()),
        'any_channel_255_fraction':float(any255.mean()),
        'all_channels_zero_fraction':float(all0.mean()),
        'all_channels_255_fraction':float(all255.mean()),
    }
    if rect is not None:
        values['xywh'] = list(rect)
    return values


def measure_rgb(rgb, regions: Mapping[str,tuple[int,int,int,int]] | None = None):
    """Inspect original RGB uint8 pixels; no normalization or smoothing."""
    arr = _rgb_array(rgb)
    result = {'dimensions_wh':[int(arr.shape[1]),int(arr.shape[0])],
              'whole_image':_stats_rgb(arr), 'regions':{},
              'basis':'8-bit RGB decoded image; luma=round(0.299R+0.587G+0.114B)',
              'units':'encoded 0..255; not lux'}
    for name, roi in (regions or {}).items():
        if not isinstance(name, str) or not name or name in result['regions']:
            raise ValueError(f'Invalid or repeated ROI name: {name!r}')
        x,y,w,h = _rect(roi,arr.shape)
        result['regions'][name] = _stats_rgb(arr[y:y+h,x:x+w], (x,y,w,h))
    return result


def spatial_tiles(rgb, tile_size=64):
    """Area-aware nonoverlapping spatial RGB-luma summary with coordinates."""
    arr = _rgb_array(rgb)
    if type(tile_size) is not int or tile_size < 1 or tile_size > 4096:
        raise ValueError('tile_size must be an integer in 1..4096')
    h,w = arr.shape[:2]
    luma = np.rint(arr.astype(np.float64) @ LUMA_RGB).astype(np.uint8)
    tiles=[]
    for y in range(0,h,tile_size):
        for x in range(0,w,tile_size):
            patch=luma[y:min(y+tile_size,h),x:min(x+tile_size,w)]
            tiles.append({'xywh':[x,y,int(patch.shape[1]),int(patch.shape[0])],
                          'pixels':int(patch.size),'mean':float(patch.mean()),
                          'min':int(patch.min()),'max':int(patch.max()),
                          'luma_zero_count':int(np.count_nonzero(patch==0)),
                          'luma_255_count':int(np.count_nonzero(patch==255))})
    return {'tile_size_px':tile_size,'grid_wh':[math.ceil(w/tile_size),math.ceil(h/tile_size)],
            'coverage_pixels':sum(t['pixels'] for t in tiles), 'tiles':tiles,
            'units':'encoded RGB luma 0..255, not lux'}


def measure_ir(ir, regions: Mapping[str,tuple[int,int,int,int]] | None = None):
    """Inspect native nonnegative IR values, without converting to RGB or assuming 8-bit limits.

    A 16-bit IR image may contain format-specific values; digital saturation cannot
    be established without a documented sensor/data-format ceiling.
    """
    a=np.asarray(ir)
    if a.ndim!=2 or min(a.shape)==0 or a.dtype.kind not in 'uif' or not np.isfinite(a).all():
        raise ValueError('IR evidence must be nonempty finite HxW unsigned, int or float')
    if (a < 0).any():
        raise ValueError('IR image values must be nonnegative')
    def stats(p):
        return {'pixels':int(p.size),'min':float(p.min()),'max':float(p.max()),
                'mean':float(p.mean()),'median':float(np.median(p)),
                'p01':float(np.percentile(p,1)),'p99':float(np.percentile(p,99)),
                'zero_count':int(np.count_nonzero(p==0))}
    regions_out={}
    for name,roi in (regions or {}).items():
        x,y,w,h=_rect(roi,a.shape)
        regions_out[name]={'xywh':[x,y,w,h],**stats(a[y:y+h,x:x+w])}
    return {'dimensions_wh':[int(a.shape[1]),int(a.shape[0])],
            'dtype':str(a.dtype),'whole_image':stats(a),'regions':regions_out,
            'saturation':'UNDETERMINED — native format ceiling not independently verified',
            'units':'native recorded IR intensity, not lux'}


def measure_timeline(samples):
    """Time-based brightness summaries from ordered (timestamp_seconds, luma) pairs.

    Gaps and irregular sampling preserved. No resampling or inferred capture frames.
    """
    if not samples:
        return {'sample_count':0,'cadence_hz':None,'intervals_s':None,'status':'NO_DATA'}
    pairs=[]
    for pair in samples:
        if not isinstance(pair,(tuple,list)) or len(pair)!=2:
            raise ValueError('Each sample must be (timestamp_seconds, encoded_luma)')
        t,v=pair
        if any(isinstance(z,bool) or not isinstance(z,(int,float)) or not math.isfinite(z) for z in (t,v)):
            raise ValueError('Samples must be finite numeric pairs')
        if pairs and t<=pairs[-1][0]:
            raise ValueError('Timestamps must be strictly increasing')
        pairs.append((float(t),float(v)))
    intervals=np.diff([p[0] for p in pairs])
    vals=np.asarray([p[1] for p in pairs],dtype=float)
    return {'sample_count':len(pairs),'first_timestamp_s':pairs[0][0],
            'last_timestamp_s':pairs[-1][0],
            'cadence_hz':float(1/np.median(intervals)) if len(intervals) else None,
            'intervals_s':({'min':float(intervals.min()),'median':float(np.median(intervals)),
                            'max':float(intervals.max())} if len(intervals) else None),
            'luma_mean':float(vals.mean()),'luma_min':float(vals.min()),
            'luma_max':float(vals.max()),'luma_std_raw':float(vals.std()),
            'basis':'provided sample timestamps; not independently verified camera frame rate',
            'status':'MEASURED'}


def evaluate_rgb(rgb_result, *, config=None):
    """Evidence-first findings. Only user-defined, attributable limits trigger severity.

    config example: {'max_clipped_fraction':0.05, 'min_luma':40}.
    Default behavior reports observations as INFO; avoids a hard-coded lighting standard.
    """
    config={} if config is None else dict(config)
    supported={'max_clipped_fraction','min_luma','max_luma'}
    if set(config)-supported:
        raise ValueError('Unknown limits: '+', '.join(sorted(set(config)-supported)))
    for key,value in config.items():
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
            raise ValueError(f'Invalid numeric limit: {key}')
        if key=='max_clipped_fraction' and not 0<=value<=1:
            raise ValueError('max_clipped_fraction must be within 0..1')
        if key in ('min_luma','max_luma') and not 0<=value<=255:
            raise ValueError(f'{key} must be within 0..255')
    rules=[]
    for name,region in [('whole_image',rgb_result['whole_image']),*rgb_result['regions'].items()]:
        for label,key in [('highlight','any_channel_255_fraction'),('shadow','any_channel_zero_fraction')]:
            frac=region[key]
            limit=config.get('max_clipped_fraction')
            level='WARN' if limit is not None and frac>limit else 'INFO'
            rules.append({'id':f'clipping_{label}','region':name,'level':level,
                          'observed_fraction':frac,'observed_pixels':region['any_channel_255_pixels' if label=='highlight' else 'any_channel_zero_pixels'],
                          'limit_fraction':limit,'basis':'one or more encoded channels at endpoint; scene content affects interpretation'})
        mean=region['luma_mean']
        for direction,key in [('below','min_luma'),('above','max_luma')]:
            limit=config.get(key)
            if limit is not None:
                fired=(mean<limit if direction=='below' else mean>limit)
                rules.append({'id':'region_luma_'+direction,'region':name,
                              'level':'WARN' if fired else 'OK','observed':mean,'limit':limit,
                              'basis':'explicit examiner configuration'})
    return {'verdict':'WARN' if any(r['level']=='WARN' for r in rules) else 'OK' if any(r['level']=='OK' for r in rules) else 'INFO',
            'rules':rules,'configured_limits':config,
            'meaning':'Recorded image intensity diagnostic; not direct room illuminance or light-source attribution'}
