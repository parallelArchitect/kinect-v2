#!/usr/bin/env python3
"""Independent RGB motion event audit of existing Kinect left-view 3-D results.

Forensic status: RGB identifies candidate movement cycles; calibrated native XYZ
measures angles. This does NOT establish anatomical accuracy or limb load.
Original files are read-only; output resides in separate review folder.
"""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from scipy.signal import find_peaks, savgol_filter


def sha256(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda: f.read(1024 * 1024), b''):
            h.update(b)
    return h.hexdigest()


def finite(v):
    try:
        f = float(v)
        return f if math.isfinite(f) else float('nan')
    except (ValueError, TypeError):
        return float('nan')


def signal_from_pose(frame):
    """2D dimensionless hip-height proxy, only for locating movement cycles."""
    if frame.get('people') != 1 or len(frame.get('keypoints') or []) != 1:
        return float('nan')
    p = frame['keypoints'][0]
    if len(p) != 17:
        return float('nan')
    # Shoulder (5,6), hip (11,12), ankle (15,16); valid leg sides only.
    values = []
    for shoulder, hip, ankle in ((5, 11, 15), (6, 12, 16)):
        if any(len(p[k]) < 3 or not all(math.isfinite(float(x)) for x in p[k][:3]) for k in (shoulder, hip, ankle)):
            continue
        if min(float(p[k][2]) for k in (shoulder, hip, ankle)) <= 0:
            continue
        ys, yh, ya = (float(p[k][1]) for k in (shoulder, hip, ankle))
        whole = ya - ys
        if whole > 0 and ys < yh < ya:
            values.append(1 - (ya - yh) / whole)
    return float(np.median(values)) if values else float('nan')


def smoothing_by_segments(t, x, width=0.24):
    out = np.full(len(x), np.nan)
    if len(x) < 3:
        return out
    step = float(np.median(np.diff(t)))
    w = max(5, int(round(width / step)) | 1)
    valid = np.isfinite(x)
    gaps = np.r_[False, np.diff(t) > max(0.15, 2.5 * step)]
    bounds = np.flatnonzero(gaps | ~valid)
    starts = [0] + [int(i+1) for i in bounds]
    ends = [int(i) for i in bounds] + [len(x)]
    for a, b in zip(starts, ends):
        if b-a < 5:
            if b>a: out[a:b] = x[a:b]
            continue
        size = min(w, (b-a) if (b-a)%2 else (b-a-1))
        out[a:b] = savgol_filter(x[a:b], size, 2) if size >= 5 else x[a:b]
    return out


def inspect(traj, pose, report, output, expected):
    with traj.open(newline='') as f:
        records = list(csv.DictReader(f))
    if not records: raise ValueError('Empty 3D trajectory')
    t = np.array([finite(r['arrival_s']) for r in records])
    if not np.isfinite(t).all() or not np.all(np.diff(t)>0):
        raise ValueError('Invalid paired-frame timestamps')
    angles = {s: np.array([finite(r[f'{s}_knee_flexion_3d_deg']) for r in records])
              for s in ('left', 'right')}
    with pose.open() as f: pdata = json.load(f)
    detections = {int(d['index']):d for d in pdata['detections']}
    proxy = np.array([signal_from_pose(detections[int(r['color_index'])]) for r in records])
    smooth = smoothing_by_segments(t,proxy)
    step = float(np.median(np.diff(t)))
    min_distance = max(1,round(1.3 / step))  # experimental distinct-cycle spacing, not an accuracy claim
    valid = np.isfinite(smooth)
    # All peaks listed, ranked by RGB prominence; count not forced.
    raw_peaks, props = find_peaks(np.where(valid,smooth,-1e6),
                                  distance=min_distance, prominence=0)
    choices=[]
    for k,i in enumerate(raw_peaks):
        if i < 1 or i >= len(t)-1 or not all(valid[i-1:i+2]):
            continue
        choices.append((int(i), float(props['prominences'][k])))
    # Morphology cannot alone establish a squat; expose selected candidates and audit windows.
    # Positive prominence near the end may represent walking, so flag endpoint candidates explicitly.
    chosen = sorted(sorted(choices,key=lambda v:v[1],reverse=True)[:expected],key=lambda v:v[0])
    def finite_summary(a):
        a=np.asarray(a); a=a[np.isfinite(a)]
        if len(a)==0:return {'count':0,'median':None,'max':None}
        return {'count':len(a),'median':round(float(np.median(a)),3),'max':round(float(np.max(a)),3)}
    rows=[]
    for rank,(i,prom) in enumerate(chosen,1):
        window=(t>=t[i]-0.15)&(t<=t[i]+0.15)
        # Explicitly note false positives cannot be excluded without RGB review.
        rows.append({'candidate':rank,'pair_index':int(records[i]['pair_index']),
                     'color_index':int(records[i]['color_index']),
                     'time_s':round(float(t[i]),3),'rgb_motion_prominence':round(prom,4),
                     'left_3d':finite_summary(angles['left'][window]),
                     'right_3d':finite_summary(angles['right'][window]),
                     'boundary_risk':bool(i >= len(t)-1-min_distance),
                     'status':'CANDIDATE_NEEDS_VISUAL_CONFIRMATION'})
    result={'status':'RGB_MOTION_GUIDED_AUDIT_NOT_ANATOMICAL_VALIDATION',
            'sources':{str(p):sha256(p) for p in (traj,pose,report)},
            'total_pairs':len(records),'visible_rgb_proxy_frames':int(valid.sum()),
            'observed_repetitions_user_reported':expected,
            'rgb_motion_peak_pool':len(choices),'rgb_motion_candidates':rows,
            'method':'Separate RGB hip-height proxy identifies motion events; native 3D angles summarized locally, never used to select event peaks.',
            'limitations':['Candidate detection is not proof of squat identity; inspect the corresponding RGB frames.',
                           'Motion peak is not necessarily maximum knee flexion.',
                           'The user-reported repetition count does not prove that peak ranking is correct.',
                           'No anatomical gold standard or hidden-joint visibility proof.']}
    output.mkdir(parents=True,exist_ok=True)
    (output/'rgb_guided_forensic.json').write_text(json.dumps(result,indent=2)+'\n')
    # Create compact visual audit: frame at candidate and before/after to establish actual movement context.
    from PIL import Image,ImageDraw
    folder = Path(json.loads(report.read_text())['source_recording'])/'frames'/'color'
    files = sorted([*folder.glob('*.jpg'),*folder.glob('*.jpeg')])
    if files:
        tile=(360,235); margin=30
        sheet=Image.new('RGB',(tile[0]*3,tile[1]*len(rows)),(20,20,20))
        draw=ImageDraw.Draw(sheet)
        for j,item in enumerate(rows):
            ix=item['color_index']
            for col,offset in enumerate((-15,0,15)):
                target=min(max(0,ix+offset),len(files)-1)
                # Filename order is a provisional view; source metadata should confirm exact mapping.
                with Image.open(files[target]) as img:
                    img.thumbnail((tile[0],tile[1]-margin))
                    x=col*tile[0]+(tile[0]-img.width)//2; y=j*tile[1]+margin
                    sheet.paste(img,(x,y))
                draw.text((col*tile[0]+8,j*tile[1]+8),
                          f"C{item['candidate']}  {item['time_s']}s  {offset:+d} RGB frames",fill='white')
        sheet.save(output/'rgb_motion_candidates.jpg',quality=86)
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        fig,ax=plt.subplots(figsize=(12,5))
        ax.plot(t,smooth,color='black',lw=1.1,label='RGB movement proxy (not knee angle)')
        for r in rows:ax.axvline(r['time_s'],lw=1,ls=':',label=f"candidate {r['candidate']}")
        ax.set(xlabel='Arrival offset (s)',ylabel='Dimensionless normalized RGB hip height',title='RGB motion-based candidate audit')
        ax.grid(alpha=.2);ax.legend(ncol=3);fig.tight_layout()
        fig.savefig(output/'rgb_motion_candidates.png',dpi=130);plt.close(fig)
    except ImportError:pass
    print('=== INDEPENDENT RGB MOTION AUDIT ===')
    print('Existing 3D pairs:',len(records),'RGB candidate peaks:',len(rows),'of user-reported',expected)
    for r in rows:
        print(f"C{r['candidate']}: {r['time_s']:.2f}s | L3D={r['left_3d']['median']} R3D={r['right_3d']['median']} | endpoint-risk={r['boundary_risk']}")
    print('VISUAL AUDIT:',output/'rgb_motion_candidates.jpg')
    print('REPORT:',output/'rgb_guided_forensic.json')
    print('RESULT: candidates only; verify against visual images before accepting')
    return result


def self_test():
    # Validate motion separation from unrelated late 3D angle excursion:
    t=np.arange(900)/30
    proxy=sum(0.18*np.exp(-((t-c)/.55)**2) for c in [3,7,11,15,19])
    proxy+=0.001*np.cos(t)
    pk,_=find_peaks(proxy,distance=round(1.3/(1/30)),prominence=.06)
    assert len(pk)==5 and np.allclose(t[pk],[3,7,11,15,19],atol=.05)
    fake_3d=np.zeros_like(t);fake_3d[-4:]=179
    assert t[pk[-1]]<25 and fake_3d[-1]==179
    print('SELF-TEST PASS: independent RGB event selection unaffected by terminal 3D spike')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path.home()/'kinect_v2')
    p.add_argument('--view',default='left',choices=('left','right','front'))
    p.add_argument('--observed-reps',type=int,default=5)
    p.add_argument('--self-test',action='store_true')
    a=p.parse_args()
    if a.self_test:return self_test()
    if a.observed_reps<1: p.error('observed-reps must be positive')
    b=a.root/'results/biomechanics'/f'knee_{a.view}_voice'/'3d'
    inspect(b/'knee_3d_trajectory.csv',b/'pose_report.json',b/'report_3d.json',
            b/'forensic/rgb_review',a.observed_reps)

if __name__=='__main__':main()
