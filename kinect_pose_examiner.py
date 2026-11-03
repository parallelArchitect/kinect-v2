#!/usr/bin/env python3
"""Analyze preserved YOLO11 2D Kinect pose estimates; never infer 3D accuracy."""
import argparse
import csv
import json
import math
import statistics
from collections import Counter
from pathlib import Path

JOINTS = ('nose','left_eye','right_eye','left_ear','right_ear','left_shoulder','right_shoulder','left_elbow','right_elbow','left_wrist','right_wrist','left_hip','right_hip','left_knee','right_knee','left_ankle','right_ankle')
ANGLES = {
    'left_elbow': (5,7,9), 'right_elbow': (6,8,10),
    'left_knee': (11,13,15), 'right_knee': (12,14,16),
    'left_hip': (5,11,13), 'right_hip': (6,12,14),
    'left_shoulder': (7,5,11), 'right_shoulder': (8,6,12),
}

def angle(points, ids, min_conf):
    v=[]
    for i in ids:
        if i>=len(points) or len(points[i])<3:
            return None
        x,y,c=points[i][:3]
        if not all(math.isfinite(float(q)) for q in (x,y,c)) or float(c)<min_conf:
            return None
        v.append((float(x),float(y)))
    a,b,c=v
    u=(a[0]-b[0],a[1]-b[1]); w=(c[0]-b[0],c[1]-b[1])
    n=math.hypot(*u)*math.hypot(*w)
    if n<=1e-9:
        return None
    return math.degrees(math.acos(max(-1.,min(1.,(u[0]*w[0]+u[1]*w[1])/n))))

def analyze(src, dest, threshold):
    report=json.loads(src.read_text())
    frames=report['detections']
    if not frames: raise ValueError('No pose frames')
    dest.mkdir(parents=True,exist_ok=True)
    rows=[]; missing=Counter(); valid=Counter(); times=[]; sequences=[]
    for i,fr in enumerate(frames):
        t=float(fr['arrival_offset_us'])/1e6
        if not math.isfinite(t): raise ValueError(f'Invalid timestamp at frame {i}')
        times.append(t); sequences.append(int(fr['sequence']))
        people=int(fr['people'])
        kp=fr.get('keypoints') or []
        if people!=1 or len(kp)!=1 or len(kp[0])!=17:
            points=[]
        else:
            points=kp[0]
        row={'frame':i,'arrival_s':round(t,6),'sequence':sequences[-1], 'people':people}
        for name,ids in ANGLES.items():
            value=angle(points,ids,threshold)
            row[name+'_deg']='' if value is None else round(value,3)
            if value is None: missing[name]+=1
            else: valid[name]+=1
        rows.append(row)
    fields=list(rows[0]); out_csv=dest/'joint_angles_2d.csv'
    with out_csv.open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=fields); writer.writeheader(); writer.writerows(rows)
    dt=[b-a for a,b in zip(times,times[1:])]
    ds=[b-a for a,b in zip(sequences,sequences[1:])]
    ranges={}
    for k in ANGLES:
        vals=[float(row[k+'_deg']) for row in rows if row[k+'_deg']!='']
        ranges[k]={'valid_frames':len(vals),'missing_frames':len(rows)-len(vals),
                   'min_deg':min(vals) if vals else None,
                   'median_deg':statistics.median(vals) if vals else None,
                   'max_deg':max(vals) if vals else None}
    summary={
        'input':str(src),'frames':len(frames), 'confidence_filter':threshold,
        'unit':'degrees (2D image-plane only)',
        'time_span_s':round(times[-1]-times[0],4),
        'median_arrival_interval_ms':round(statistics.median(dt)*1000,3) if dt else None,
        'nonpositive_arrival_intervals':sum(x<=0 for x in dt),
        'sequence_discontinuities':sum(x!=1 for x in ds),
        'missing_sequence_positions':sum(max(0,x-1) for x in ds),
        'angles':ranges,
        'limitations':['2D projections are not 3D joint angles',
                       'No exercise repetitions, form, or clinical accuracy inferred',
                       'Source recording has dropped frames; no interpolation performed',
                       'Confidence cutoff is an analysis parameter, not a validated accuracy threshold'],
    }
    (dest/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    print('=== KINECT OFFLINE BIOMECHANICS EXAMINER ===')
    print('Frames:',summary['frames'])
    print('RGB missing sequence positions:',summary['missing_sequence_positions'])
    print('Joint angle ranges (degrees, 2D projections):')
    for k,v in ranges.items():
        print(f"  {k:16s} valid={v['valid_frames']:4d} range={v['min_deg']}..{v['max_deg']}")
    print('CSV:',out_csv)
    print('Summary:',dest/'summary.json')
    print('=== COMPLETE ===')

def self_test():
    p=[[0.,0.,1.] for _ in range(17)]
    p[5]=[0,1,1];p[7]=[0,0,1];p[9]=[1,0,1]
    assert abs(angle(p,(5,7,9),0.5)-90)<1e-10
    p[9][2]=0.1
    assert angle(p,(5,7,9),0.5) is None
    assert angle([], (5,7,9),0.5) is None
    p[9]=[0,0,1]
    assert angle(p,(5,7,9),0.5) is None
    print('SELF-TEST: PASS')

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--input',type=Path,default=Path.home()/'kinect_v2/results/pose/v1_human_motion/pose_report.json')
    ap.add_argument('--output',type=Path,default=Path.home()/'kinect_v2/results/biomechanics/v1_human_motion')
    ap.add_argument('--min-confidence',type=float,default=0.5,help='Explicit user-selected filter; not an anatomical accuracy guarantee')
    ap.add_argument('--self-test',action='store_true')
    args=ap.parse_args()
    if not (0<=args.min_confidence<=1): ap.error('--min-confidence must be in [0,1]')
    if args.self_test: self_test()
    else: analyze(args.input,args.output,args.min_confidence)
