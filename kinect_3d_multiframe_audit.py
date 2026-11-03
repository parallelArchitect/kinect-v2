#!/usr/bin/env python3
"""Bounded real-evidence audit of native Kinect V1 XYZ estimates; no device acquisition.
Requires previously compiled kinect_v1_3d_pair and verified stage-1 pairing/pose reports.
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

def sha256(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
    return h.hexdigest()

def angle(rows, side):
    parts=[]
    for joint in (side+'_hip',side+'_knee',side+'_ankle'):
        r=rows.get(joint)
        if not r or r['valid']!='1':return None
        try:p=tuple(float(r[k]) for k in ('x_depth_m','y_depth_m','z_depth_m'))
        except(ValueError,KeyError):return None
        if not all(math.isfinite(x) for x in p):return None
        parts.append(p)
    a,b,c=parts
    v=tuple(x-y for x,y in zip(a,b));w=tuple(x-y for x,y in zip(c,b))
    nv=math.sqrt(sum(x*x for x in v));nw=math.sqrt(sum(x*x for x in w))
    if nv<=1e-7 or nw<=1e-7:return None
    return math.degrees(math.acos(max(-1,min(1,sum(x*y for x,y in zip(v,w))/(nv*nw)))))

def audit(root, indices, radius, timeout, output):
    pairing_path=root/'results/biomechanics/v1_human_motion/3d/pairing_report.json'
    pose_path=root/'results/pose/v1_human_motion/pose_report.json'
    pairing=json.loads(pairing_path.read_text());pose=json.loads(pose_path.read_text())
    if pairing.get('stage')!='CLOCK_PAIRING_ONLY_NO_3D':raise RuntimeError('Unknown pairing report schema')
    if sha256(pose_path)!=pairing['pose_report_sha256']:raise RuntimeError('Pose report hash mismatch')
    recording=Path(pairing['source_recording'])
    for filename,key in (('manifest.json','manifest_sha256'),('frames.ndjson','journal_sha256')):
        if sha256(recording/filename)!=pairing[key]:raise RuntimeError(f'Evidence hash mismatch: {filename}')
    exe=root/'results/biomechanics/v1_human_motion/3d/native_pair/kinect_v1_3d_pair'
    if not exe.is_file():raise RuntimeError(f'Native executable not found: {exe}')
    predictions={x['index']:x for x in pose['detections']}
    output.mkdir(parents=True,exist_ok=True)
    records=[]
    print(f'=== BOUNDED NATIVE 3D AUDIT: {len(indices)} PAIRS ===',flush=True)
    for pos,i in enumerate(indices,1):
        pair=pairing['pairs'][i]
        pred=predictions.get(pair['color_index'])
        if not pred or pred.get('device_timestamp')!=pair['color_timestamp'] or pred.get('people')!=1:
            raise RuntimeError(f'Pose mismatch for pair {i}')
        kps=pred.get('keypoints')
        if not kps or len(kps[0])!=17:raise RuntimeError(f'Invalid landmarks for pair {i}')
        stem=output/f'pair_{i:04d}'
        inp=Path(str(stem)+'_points.csv');xyz=Path(str(stem)+'_xyz.csv');meta=Path(str(stem)+'_native.txt')
        with inp.open('w',newline='') as f:
            w=csv.writer(f)
            for name,kp in zip(JOINTS,kps[0]):w.writerow([name,*kp])
        cmd=[str(exe),str(recording),str(pair['color_timestamp']),str(pair['depth_timestamp']),str(inp),str(xyz),str(meta),str(radius),str(timeout)]
        print(f'[{pos}/{len(indices)}] pair={i} RGB={pair["color_timestamp"]} DEPTH={pair["depth_timestamp"]}',flush=True)
        try:
            p=subprocess.run(cmd,timeout=timeout+20,capture_output=True,text=True)
            rc=p.returncode;error=(p.stderr or '')[-2500:]
        except subprocess.TimeoutExpired:
            rc=-1;error='EXTERNAL_TIMEOUT'
        record={'pair_index':i,'rgb_timestamp_ticks':pair['color_timestamp'],'depth_timestamp_ticks':pair['depth_timestamp'],'native_exit_code':rc,'error':error}
        if rc==0 and xyz.exists():
            with xyz.open(newline='') as f:rows={row['joint']:row for row in csv.DictReader(f)}
            record['valid_xyz']=sum(r['valid']=='1' for r in rows.values())
            record['left_knee_deg']=angle(rows,'left')
            record['right_knee_deg']=angle(rows,'right')
            record['max_rgb_match_distance_px']=max((float(r['match_distance_px']) for r in rows.values() if r['valid']=='1'),default=None)
            record['xyz_sha256']=sha256(xyz)
        records.append(record)
        print(f'  exit={rc}, valid={record.get("valid_xyz", "N/A")}/17, left={record.get("left_knee_deg")}, right={record.get("right_knee_deg")}',flush=True)
    report={'stage':'BOUNDED_MULTIFRAME_XYZ_AUDIT_NOT_ANATOMICAL_VALIDATION','pairing_sha256':sha256(pairing_path),'pose_sha256':sha256(pose_path),'native_executable_sha256':sha256(exe),'radius_px_exploratory':radius,'indices':indices,'records':records,'limitations':['Nearest registered depth pixel is a visible surface, not an anatomical joint center','One-to-one timestamp pairing does not prove true exposure simultaneity','Angle plausibility is not anatomical ground-truth validation','Samples are not a complete temporal analysis']}
    reportpath=output/'multiframe_audit.json'
    reportpath.write_text(json.dumps(report,indent=2)+'\n')
    print('AUDIT:',reportpath,flush=True)
    print('SUCCEEDED:',sum(r['native_exit_code']==0 for r in records),'/',len(records),flush=True)
    return 0 if all(r['native_exit_code']==0 for r in records) else 1

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--project',type=Path,default=Path.home()/'kinect_v2')
    ap.add_argument('--samples',type=int,default=9)
    ap.add_argument('--radius-px',type=int,default=8)
    ap.add_argument('--timeout-sec',type=int,default=90)
    a=ap.parse_args()
    if not 1<=a.samples<=31 or not 0<=a.radius_px<=80 or not 1<=a.timeout_sec<=180:ap.error('Invalid bounded audit settings')
    pairdata=json.loads((a.project/'results/biomechanics/v1_human_motion/3d/pairing_report.json').read_text())
    n=len(pairdata['pairs']);m=min(n,a.samples)
    if not n:raise RuntimeError('No pairs available')
    indices=sorted({round(i*(n-1)/max(1,m-1)) for i in range(m)})
    return audit(a.project,indices,a.radius_px,a.timeout_sec,a.project/'results/biomechanics/v1_human_motion/3d/multiframe_audit')
if __name__=='__main__':
    try:sys.exit(main())
    except Exception as e:
        print('AUDIT FAILED:',e,file=sys.stderr)
        sys.exit(2)
