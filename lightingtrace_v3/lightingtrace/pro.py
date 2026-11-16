"""Professional composable LightingTrace CLI.

Preserves V2: python -m lightingtrace ...; new entry: python -m lightingtrace.pro.
"""
import argparse
import json
from pathlib import Path
from .evidence_api import examine_image, render_professional_report
from .visual import render_spatial_map, render_histogram


def main(argv=None):
    p=argparse.ArgumentParser(description='KinectTrace LightingTrace v3 — read-only examiner analysis')
    p.add_argument('--image',type=Path,required=True,help='Explicitly selected preserved RGB frame')
    p.add_argument('--roi',action='append',default=[],help='name=x,y,w,h; repeatable')
    p.add_argument('--ir',type=Path,help='Optional independent native IR image; no RGB registration assumed')
    p.add_argument('--tile-size',type=int,default=64)
    p.add_argument('--limits',type=Path,help='Optional examiner-authored JSON with thresholds and rationale')
    p.add_argument('--metadata',type=Path,help='Optional JSON of existing frame metadata (no device queries)')
    p.add_argument('--output-dir',type=Path,required=True,help='Separate directory for derived outputs')
    args=p.parse_args(argv)
    rois={}
    for spec in args.roi:
        if '=' not in spec:
            p.error('ROI format is name=x,y,w,h')
        name,vals=spec.split('=',1)
        try:
            coords=tuple(int(s) for s in vals.split(','))
        except ValueError:
            p.error('ROI coordinates must be integers')
        if not name or name in rois:
            p.error('ROI name empty or repeated')
        rois[name]=coords
    limits=json.loads(args.limits.read_text()) if args.limits else None
    metadata=json.loads(args.metadata.read_text()) if args.metadata else None
    if limits is not None and not isinstance(limits,dict):
        p.error('--limits must contain a JSON object')
    if metadata is not None and not isinstance(metadata,dict):
        p.error('--metadata must contain a JSON object')
    result=examine_image(args.image,regions=rois,tile_size=args.tile_size,
                         config=limits, ir_path=args.ir,camera_metadata=metadata)
    # Never overwrite source evidence even when output directory is badly chosen.
    out=args.output_dir.resolve()
    for inp in [args.image,args.ir,args.limits,args.metadata]:
        if inp is not None and out == inp.resolve().parent:
            p.error('output-dir cannot be the parent of evidence or configuration; choose a separate results directory')
    out.mkdir(parents=True,exist_ok=True)
    report=render_professional_report(result)
    (out/'lighting_report.txt').write_text(report,encoding='utf-8')
    (out/'lighting_report.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    render_spatial_map(args.image,out/'spatial_map.png',rois,args.tile_size)
    render_histogram({'source':{'type':'rgb_image'},'whole_image':result['rgb']['whole_image'],
                      'regions':result['rgb']['regions']},out/'histogram.png')
    print(report)
    print('DERIVED OUTPUTS:',out)
    return 0

if __name__=='__main__':
    raise SystemExit(main())
