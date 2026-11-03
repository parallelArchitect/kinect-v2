#!/usr/bin/env python3
"""Evidence-selected knee-flexion crosscheck against native registered Kinect XYZ.

Replays the RGB/depth pairs with strongest *bilateral projected knee bending*,
not evenly-spaced frames. Does not claim true anatomical accuracy or count reps.
"""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys

JOINTS = ('nose','left_eye','right_eye','left_ear','right_ear','left_shoulder','right_shoulder','left_elbow','right_elbow','left_wrist','right_wrist','left_hip','right_hip','left_knee','right_knee','left_ankle','right_ankle')
INDEX = {j:i for i,j in enumerate(JOINTS)}

def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(1048576),b''):h.update(b)
    return h.hexdigest()

def angle(a,b,c):
    v=[x-y for x,y in zip(a,b)]
    w=[x-y for x,y in zip(c,b)]
    nv=math.hypot(*v); nw=math.hypot(*w)
    if nv<=1e-9 or nw<=1e-9:return None
    return math.degrees(math.acos(max(-1,min(1,sum(x*y for x,y in zip(v,w))/(nv*nw)))))

def angle3(a,b,c):
    v=[x-y for x,y in zip(a,b)]
    w=[x-y for x,y in zip(c,b)]
    nv=math.sqrt(sum(t*t for t in v)); nw=math.sqrt(sum(t*t for t in w))
    if nv<=1e-9 or nw<=1e-9:return None
    return math.degrees(math.acos(max(-1,min(1,sum(x*y for x,y in zip(v,w))/(nv*nw)))))

def projected(kp,side,confidence):
    points=[]
    for j in (side+'_hip',side+'_knee',side+'_ankle'):
        p=kp[INDEX[j]]
        if len(p)<3 or not all(math.isfinite(float(v)) for v in p[:3]) or float(p[2])<confidence:return None
        points.append((float(p[0]),float(p[1])))
    return angle(*points)

def selected_candidates(pairing,pose,confidence,count):
    det={int(d['index']):d for d in pose['detections']}
    candidates=[]
    for i,pair in enumerate(pairing['pairs']):
        d=det.get(int(pair['color_index']))
        if not d or d['device_timestamp']!=pair['color_timestamp'] or d.get('people')!=1:continue
        if not d.get('keypoints') or len(d['keypoints'][0])!=17:continue
        kp=d['keypoints'][0]
        l=projected(kp,'left',confidence);r=projected(kp,'right',confidence)
        if l is None or r is None:continue
        candidates.append({'pair_index':i,'left_2d':l,'right_2d':r,'mean_2d':(l+r)/2,'pose':d,'pair':pair})
    if not candidates:raise RuntimeError('No synchronized paired observations with valid bilateral knee keypoints')
    # A non-overlapping evidence selection: deepest bilateral projection, most extended,
    # and additional lower-angle observations distributed across the timeline.
    ordered=sorted(candidates,key=lambda x:(x['mean_2d'],x['pair_index']))
    chosen=[ordered[0]]
    extended=max(candidates,key=lambda x:(x['mean_2d'],-x['pair_index']))
    if extended['pair_index']!=chosen[0]['pair_index'] and count>1:chosen.append(extended)
    # Spread selections by pose frame index; this is a sampling rule, not a movement threshold.
    for c in ordered[1:]:
        if len(chosen)>=count:break
        if all(abs(c['pose']['index']-s['pose']['index'])>=3 for s in chosen):chosen.append(c)
    for c in ordered:
        if len(chosen)>=count:break
        if all(c['pair_index']!=s['pair_index'] for s in chosen):chosen.append(c)
    return chosen,len(candidates)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--project',type=Path,default=Path.home()/'kinect_v2')
    ap.add_argument('--samples',type=int,default=7)
    ap.add_argument('--min-pose-confidence',type=float,default=.5)
    ap.add_argument('--radius-px',type=int,default=8)
    ap.add_argument('--timeout-sec',type=int,default=90)
    ap.add_argument('--self-test',action='store_true')
    a=ap.parse_args()
    if a.self_test:
        assert abs(angle((0,1),(0,0),(1,0))-90)<1e-8
        assert abs(angle3((0,0,1),(0,0,0),(0,0,-1))-180)<1e-8
        assert abs(angle3((0,1,0),(0,0,0),(1,0,0))-90)<1e-8
        print('SELF-TEST: PASS');return 0
    if not 2<=a.samples<=15 or not 0<=a.min_pose_confidence<=1 or not 0<=a.radius_px<=80 or not 1<=a.timeout_sec<=180:
        ap.error('Invalid bounded configuration')
    root=a.project
    pairing_path=root/'results/biomechanics/v1_human_motion/3d/pairing_report.json'
    pose_path=root/'results/pose/v1_human_motion/pose_report.json'
    pairing=json.loads(pairing_path.read_text()); pose=json.loads(pose_path.read_text())
    if pairing.get('stage')!='CLOCK_PAIRING_ONLY_NO_3D':raise RuntimeError('Unexpected pairing stage')
    if sha(pose_path)!=pairing['pose_report_sha256']:raise RuntimeError('Pose evidence hash mismatch')
    recording=Path(pairing['source_recording'])
    for name,key in [('manifest.json','manifest_sha256'),('frames.ndjson','journal_sha256')]:
        if sha(recording/name)!=pairing[key]:raise RuntimeError('Recording evidence hash mismatch: '+name)
    exe=root/'results/biomechanics/v1_human_motion/3d/native_pair/kinect_v1_3d_pair'
    if not exe.is_file():raise RuntimeError('Native executable unavailable: '+str(exe))
    selected,eligible=selected_candidates(pairing,pose,a.min_pose_confidence,a.samples)
    out=root/'results/biomechanics/v1_human_motion/3d/flexion_crosscheck'
    out.mkdir(parents=True,exist_ok=True)
    results=[]
    print(f'=== 3D FLEXION CROSSCHECK: {len(selected)} EVIDENCE-SELECTED PAIRS; {eligible} ELIGIBLE ===',flush=True)
    for n,c in enumerate(selected,1):
        i=c['pair_index'];pair=c['pair'];pose_det=c['pose'];stem=out/f'pair_{i:04d}'
        points=Path(str(stem)+'_points.csv'); xyz=Path(str(stem)+'_xyz.csv');meta=Path(str(stem)+'_native.txt')
        with points.open('w',newline='') as f:
            writer=csv.writer(f)
            for name,kp in zip(JOINTS,pose_det['keypoints'][0]):writer.writerow([name,*kp])
        cmd=[str(exe),str(recording),str(pair['color_timestamp']),str(pair['depth_timestamp']),str(points),str(xyz),str(meta),str(a.radius_px),str(a.timeout_sec)]
        print(f'[{n}/{len(selected)}] pair={i} frame={pose_det["index"]} 2D L={c["left_2d"]:.1f} R={c["right_2d"]:.1f}',flush=True)
        try:
            proc=subprocess.run(cmd,capture_output=True,text=True,timeout=a.timeout_sec+20)
            status=proc.returncode; stderr=proc.stderr[-2000:]
        except subprocess.TimeoutExpired:
            status=-1;stderr='TIMEOUT'
        item={'pair_index':i,'rgb_frame_index':pose_det['index'],'rgb_timestamp_ticks':pair['color_timestamp'],
              'depth_timestamp_ticks':pair['depth_timestamp'],'rgb_arrival_offset_us':pose_det.get('arrival_offset_us'),
              'left_knee_2d_deg':c['left_2d'],'right_knee_2d_deg':c['right_2d'],'native_exit_code':status,'native_stderr_tail':stderr,
              'left_knee_3d_deg':None,'right_knee_3d_deg':None,'valid_xyz':None,'xyz_sha256':None}
        if status==0 and xyz.exists():
            with xyz.open(newline='') as f:rows={r['joint']:r for r in csv.DictReader(f)}
            item['valid_xyz']=sum(r['valid']=='1' for r in rows.values())
            item['xyz_sha256']=sha(xyz)
            for side in ('left','right'):
                j=[rows.get(side+'_'+label) for label in ('hip','knee','ankle')]
                if any(p is None or p['valid']!='1' for p in j):continue
                try:
                    xyz3=[tuple(float(p[col]) for col in ('x_depth_m','y_depth_m','z_depth_m')) for p in j]
                    if all(math.isfinite(q) for coords in xyz3 for q in coords):
                        item[side+'_knee_3d_deg']=angle3(*xyz3)
                except(ValueError,KeyError):pass
            for side in ('left','right'):
                matches=[rows.get(side+'_'+label) for label in ('hip','knee','ankle')]
                item[side+'_joint_depth_m']=[float(p['z_depth_m']) if p and p['valid']=='1' else None for p in matches]
                item[side+'_joint_match_distance_px']=[float(p['match_distance_px']) if p and p['valid']=='1' else None for p in matches]
        results.append(item)
        print('  native=',status,'valid=',item['valid_xyz'],'3D L=',item['left_knee_3d_deg'],'R=',item['right_knee_3d_deg'],flush=True)
    report={'stage':'EVIDENCE_SELECTED_2D_VS_3D_CROSSCHECK','selection':'lowest bilateral projected included knee angle, extended reference, then distinct frame samples; no rep classification',
       'eligible_paired_observations':eligible,'source_pose_sha256':sha(pose_path),'pairing_sha256':sha(pairing_path),
       'native_executable_sha256':sha(exe),'pose_confidence_floor_exploratory':a.min_pose_confidence,'rgb_matching_radius_px_exploratory':a.radius_px,
       'results':results,'limitations':['2D and 3D angles refer to estimated landmarks, not measured anatomical axes','Native match provides nearest visible surface, not physical bone center','RGB/depth timestamp proximity does not establish exact exposure synchrony','No validated squat counting or clinical accuracy']}
    dest=out/'flexion_crosscheck.json';dest.write_text(json.dumps(report,indent=2)+'\n')
    print('REPORT:',dest,'SUCCEEDED:',sum(r['native_exit_code']==0 for r in results),'/',len(results))
    return 0 if all(r['native_exit_code']==0 for r in results) else 1

if __name__=='__main__':
    try:sys.exit(main())
    except Exception as exc:print('CROSSCHECK FAILED:',exc,file=sys.stderr);sys.exit(2)
