"""CLI for preserved RGB ROI logs or user-selected RGB images."""
import argparse
import json
from pathlib import Path
from .core import analyze_log, analyze_frame, compare_to_baseline, render_report
from .visual import render_spatial_map, render_histogram, select_regions


def _save_chart(measurements, baseline, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import numpy as np
    regs = measurements['regions']
    if not regs:
        raise ValueError('No measured RGB regions to chart')
    names = sorted(regs)
    field = 'luma_median' if measurements['source']['type']=='rgb_roi_jsonl' else 'luma_mean'
    vals = [regs[n][field] for n in names]
    refs = [baseline.get('luma', {}).get(n) for n in names]
    fig, ax = plt.subplots(figsize=(9,5))
    x = np.arange(len(names)); width=.37
    if all(isinstance(r,list) and len(r)==2 for r in refs):
        reference = [(r[0]+r[1])/2 for r in refs]
        ax.bar(x-width/2, reference, width, label='Reference range midpoint')
        bars = ax.bar(x+width/2, vals, width, label='Measured session')
    else:
        bars = ax.bar(x, vals, width, label='Measured session')
    for b,v in zip(bars,vals):
        ax.text(b.get_x()+b.get_width()/2, b.get_height()+.5, f'{v:.1f}', ha='center', va='bottom', fontsize=9)
    ax.set_xticks(x, names); ax.set_ylabel('RGB-derived luma (0–255 scale)')
    ax.set_title('KinectTrace LightingTrace — recorded RGB region comparison')
    ax.legend(); ax.set_ylim(bottom=0, top=max(vals + [r[1] for r in refs if isinstance(r,list) and len(r)==2])*1.2)
    fig.tight_layout(); fig.savefig(output, dpi=150); plt.close(fig)


def main(argv=None):
    p = argparse.ArgumentParser(description='Read-only KinectTrace LightingTrace evidence analyzer')
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument('--log', type=Path, help='V7 nested ROI JSONL')
    src.add_argument('--image', type=Path, help='Preserved RGB image')
    p.add_argument('--roi', action='append', default=[], help='Region=name:x,y,w,h (repeatable)')
    p.add_argument('--baseline', type=Path, help='Existing reference JSON')
    p.add_argument('--json-out', type=Path)
    p.add_argument('--chart', type=Path, help='Generate regional comparison PNG')
    p.add_argument('--spatial-map', type=Path, help='Generate original RGB + full-frame tile brightness map PNG')
    p.add_argument('--histogram', type=Path, help='Generate RGB full-frame and ROI histogram PNG')
    p.add_argument('--tile-size', type=int, default=64, help='Spatial-map tile side in pixels (default 64)')
    p.add_argument('--select-rois', action='store_true', help='Select image ROIs in a desktop window; no sensor needed')
    p.add_argument('--report-out', type=Path, help='Save human-readable examiner report')
    args = p.parse_args(argv)
    rois={}
    for s in args.roi:
        name, coords = s.split('=',1)
        rois[name] = tuple(int(v) for v in coords.split(','))
    if (args.spatial_map or args.histogram or args.select_rois) and not args.image:
        p.error('spatial map, histogram, and interactive ROI selection require --image evidence')
    if args.select_rois:
        rois.update(select_regions(args.image))
    base = json.loads(args.baseline.read_text()) if args.baseline else {}
    measured = analyze_log(args.log) if args.log else analyze_frame(args.image, rois)
    verdict = compare_to_baseline(measured, base)
    visualization = {}
    if args.spatial_map:
        visualization['spatial_map'] = render_spatial_map(args.image, args.spatial_map, rois, args.tile_size)
    if args.histogram:
        render_histogram(measured, args.histogram)
        visualization['histogram'] = str(args.histogram)
    report = render_report(measured,verdict)
    if visualization:
        report += '\nVISUAL EVIDENCE (DERIVED)\n'
        for name, info in visualization.items():
            report += f'  {name}: {info}\n'
    print(report,end='')
    if args.report_out:
        args.report_out.parent.mkdir(parents=True, exist_ok=True)
        args.report_out.write_text(report, encoding='utf-8')
        print('REPORT:',args.report_out)
    if args.chart:
        _save_chart(measured, base, args.chart)
        print('CHART:',args.chart)
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps({'measurements': measured, 'evaluation': verdict, 'visualization': visualization, 'examiner_rois_xywh': rois},indent=2)+'\n')
        print('JSON:',args.json_out)
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
