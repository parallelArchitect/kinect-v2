"""Read-only bridge for a KinectTrace examiner or third-party consumers.

The host owns evidence discovery, navigation, ROI drawing and access policy.
This module consumes an explicitly selected image and never scans directories.
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
from collections.abc import Mapping
from .instruments import measure_rgb, spatial_tiles, measure_ir, evaluate_rgb


def _sha256(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for chunk in iter(lambda:f.read(1048576),b''):
            h.update(chunk)
    return h.hexdigest()


def load_rgb(path):
    import cv2
    p=Path(path)
    img=cv2.imread(str(p), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f'Cannot decode RGB source: {p}')
    return cv2.cvtColor(img,cv2.COLOR_BGR2RGB)


def load_ir(path):
    """Read a preserved 2D native IR PNG/TIFF without automatic 8-bit conversion."""
    import cv2
    p=Path(path)
    img=cv2.imread(str(p), cv2.IMREAD_UNCHANGED)
    if img is None or img.ndim!=2:
        raise ValueError('IR evidence must be a grayscale image preserving source numeric values')
    return img


def examine_image(path, *, regions=None, tile_size=64, config=None, ir_path=None,
                  camera_metadata=None):
    """Return JSON-serializable evidence report; no file writes or sensor calls.

    region coordinates are in original RGB pixels. The IR is independently examined;
    RGB ROI coordinates are not silently reused for the differently sized IR image.
    """
    p=Path(path)
    if camera_metadata is not None and not isinstance(camera_metadata,Mapping):
        raise ValueError('camera_metadata must be a mapping of supplied native values')
    image=load_rgb(p)
    rgb=measure_rgb(image,regions)
    result={'schema':'kinecttrace.lighting.v3',
      'source':{'path':str(p),'sha256':_sha256(p),'kind':'preserved_rgb_image'},
      'rgb':rgb,'spatial':spatial_tiles(image,tile_size),
      'evaluation':evaluate_rgb(rgb,config=config),
      'camera_metadata':{'status':'SUPPLIED' if camera_metadata is not None else 'UNAVAILABLE',
                         'values':dict(camera_metadata) if camera_metadata is not None else {}},
      'ir':None,
      'limitations':['Image intensities include illumination, reflectance and camera response.',
                     'No measurement of lux or identification of light source.',
                     'Image clipping is encoded-channel saturation, not proof of a hardware defect.',
                     'A single frame does not characterize temporal flicker.']}
    if ir_path is not None:
        ir_p=Path(ir_path)
        result['ir']={'source':{'path':str(ir_p),'sha256':_sha256(ir_p)},
                      'measurements':measure_ir(load_ir(ir_p))}
    return result


def examiner_selection(image_path, roi_xywh, *, tile_size=64, config=None):
    """Examiner host adapter: called AFTER source selection; 0 hidden side effects.

    Host can expose this via its own HTTP route; no web server dependency needed.
    """
    if roi_xywh is None:
        rois={}
    elif isinstance(roi_xywh,Mapping):
        rois=dict(roi_xywh)
    else:
        raise ValueError('roi_xywh must be mapping name -> [x,y,w,h]')
    result=examine_image(image_path,regions=rois,tile_size=tile_size,config=config)
    return {'schema':result['schema'],'source':result['source'],
            'dimensions_wh':result['rgb']['dimensions_wh'],
            'whole_image':result['rgb']['whole_image'],
            'regions':result['rgb']['regions'],
            'spatial':result['spatial'],
            'evaluation':result['evaluation'],'limitations':result['limitations']}


def render_professional_report(result):
    src=result['source']
    img=result['rgb'];whole=img['whole_image'];ev=result['evaluation']
    lines=['KINECTTRACE  /  LIGHTINGTRACE',
           'PRESERVED IMAGE EVIDENCE  •  OBSERVATIONAL REPORT',
           '─'*65,
           'Source: '+src['path'],'SHA-256: '+src['sha256'],
           f'Image: {img["dimensions_wh"][0]} × {img["dimensions_wh"][1]} px',
           'Assessment: '+ev['verdict'],
           '\nWHOLE FIELD OF VIEW',
           f'  Mean luma: {whole["luma_mean"]:.2f} / 255',
           f'  Median luma: {whole["luma_median"]:.2f} / 255',
           f'  Luma p01 / p99: {whole["luma_percentiles"]["1"]:.1f} / {whole["luma_percentiles"]["99"]:.1f}',
           f'  Encoded highlight endpoints (any channel): {whole["any_channel_255_pixels"]:,} pixels ({100*whole["any_channel_255_fraction"]:.3f}%)',
           f'  Encoded shadow endpoints (any channel): {whole["any_channel_zero_pixels"]:,} pixels ({100*whole["any_channel_zero_fraction"]:.3f}%)',
           f'  All-channel highlight / shadow endpoints: {whole["all_channels_255_pixels"]:,} / {whole["all_channels_zero_pixels"]:,} pixels',
           '\nSPATIAL MAPPING',
           f'  {result["spatial"]["grid_wh"][0]} × {result["spatial"]["grid_wh"][1]} tiles, '
           f'{result["spatial"]["coverage_pixels"]:,} pixels covered',
           '\nEXAMINER REGIONS']
    if not img['regions']:
        lines.append('  None selected')
    for name,item in img['regions'].items():
        lines.append(f'  {name} xywh={item["xywh"]}: mean={item["luma_mean"]:.2f}, median={item["luma_median"]:.2f}, pixels={item["pixels"]:,}')
    lines.append('\nRULE RESULTS')
    for rule in ev['rules']:
        if rule['level'] != 'INFO':
            lines.append(f'  [{rule["level"]}] {rule["id"]} ({rule["region"]})')
    if all(x['level']=='INFO' for x in ev['rules']):
        lines.append('  Observational only — no examiner-defined acceptance limits')
    if result.get('ir'):
        lines.extend(['\nIR EVIDENCE', '  Native IR analyzed independently; see JSON for numerical distribution.'])
    lines.append('\nLIMITATIONS')
    for note in result['limitations']:
        lines.append('  - '+note)
    return '\n'.join(lines)+'\n'
