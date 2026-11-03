#!/usr/bin/env python3
"""Compile native Kinect registration probe and measure one real paired V1 pose frame.
This is deliberately a bounded first-pair acceptance gate, not an entire-recording runner.
"""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys

JOINTS=['nose','left_eye','right_eye','left_ear','right_ear','left_shoulder','right_shoulder','left_elbow','right_elbow','left_wrist','right_wrist','left_hip','right_hip','left_knee','right_knee','left_ankle','right_ankle']

def digest(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda:f.read(1<<20),b''):h.update(chunk)
    return h.hexdigest()

def main():
    p=argparse.ArgumentParser(description=__doc__)
    home=Path.home()/ 'kinect_v2'
    p.add_argument('--project',type=Path,default=home)
    p.add_argument('--pair',type=int,default=0)
    p.add_argument('--radius-px',type=int,default=8,help='Exploratory RGB match radius; recorded in provenance')
    p.add_argument('--timeout-sec',type=int,default=90)
    a=p.parse_args()
    root=a.project
    driver=root/'libfreenect2-metal'
    src=Path(__file__).with_name('kinect_v1_3d_pair.cpp')
    report_file=root/'results/biomechanics/v1_human_motion/3d/pairing_report.json'
    pose_file=root/'results/pose/v1_human_motion/pose_report.json'
    report=json.loads(report_file.read_text());pose=json.loads(pose_file.read_text())
    if report['stage']!='CLOCK_PAIRING_ONLY_NO_3D':raise SystemExit('Unexpected pairing report schema')
    if digest(pose_file)!=report['pose_report_sha256']:raise SystemExit('Pose report changed since pairing')
    if digest(Path(report['source_recording'])/'frames.ndjson')!=report['journal_sha256']:raise SystemExit('Journal changed since pairing')
    if digest(Path(report['source_recording'])/'manifest.json')!=report['manifest_sha256']:raise SystemExit('Manifest changed since pairing')
    if not 0<=a.pair<len(report['pairs']):raise SystemExit('Pair index out of range')
    pair=report['pairs'][a.pair]
    pred=next((x for x in pose['detections'] if x['index']==pair['color_index']),None)
    if pred is None or pred['device_timestamp']!=pair['color_timestamp'] or pred['people']!=1:
        raise SystemExit('Selected color prediction is missing, mismatched or not single-person')
    if not pred.get('keypoints') or len(pred['keypoints'][0])!=17:raise SystemExit('Pose must contain 17 joints')
    output=root/'results/biomechanics/v1_human_motion/3d/native_pair'
    output.mkdir(parents=True,exist_ok=True)
    keypoints_file=output/f'pair_{a.pair:04d}_points.csv'
    with keypoints_file.open('w',newline='') as f:
        writer=csv.writer(f)
        for name,values in zip(JOINTS,pred['keypoints'][0]):
            writer.writerow([name,*values])
    config=list((driver/'build').rglob('libfreenect2/config.h'))
    libraries=list((driver/'build').rglob('libfreenect2.so'))
    if not config or not libraries:raise SystemExit('Missing generated config.h or built libfreenect2.so')
    if not src.is_file():raise SystemExit(f'Missing native source: {src}')
    lib=libraries[0]; exe=output/'kinect_v1_3d_pair'
    cmd=['g++','-std=c++11','-O2','-I',str(driver/'include'),'-I',str(config[0].parent.parent),str(src),str(lib),'-Wl,-rpath,'+str(lib.parent),'-pthread','-o',str(exe)]
    print('=== COMPILE NATIVE REGISTRATION ===',flush=True)
    subprocess.run(cmd,check=True)
    result=output/f'pair_{a.pair:04d}_xyz.csv'
    meta=output/f'pair_{a.pair:04d}_native.txt'
    print('=== REPLAY PAIR ===',a.pair,'RGB',pair['color_timestamp'],'DEPTH',pair['depth_timestamp'],flush=True)
    subprocess.run([str(exe),report['source_recording'],str(pair['color_timestamp']),str(pair['depth_timestamp']),str(keypoints_file),str(result),str(meta),str(a.radius_px),str(a.timeout_sec)],check=True)
    rows=list(csv.DictReader(result.open()))
    by_name={r['joint']:r for r in rows}
    def angle(names):
        xyz=[]
        for n in names:
            r=by_name[n]
            if r['valid']!='1':return None
            xyz.append(tuple(float(r[k]) for k in ('x_depth_m','y_depth_m','z_depth_m')))
        vectors=[[a-b for a,b in zip(xyz[0],xyz[1])],[a-b for a,b in zip(xyz[2],xyz[1])]]
        m=[math.sqrt(sum(x*x for x in v)) for v in vectors]
        if min(m)<1e-8:return None
        return math.degrees(math.acos(max(-1,min(1,sum(x*y for x,y in zip(*vectors))/(m[0]*m[1])))))
    measurements={side+'_knee_included_angle_deg':angle([side+'_hip',side+'_knee',side+'_ankle']) for side in ('left','right')}
    provenance={'stage':'NATIVE_REGISTERED_DEPTH_CAMERA_XYZ_ONE_PAIR','pair_index':a.pair,'pair':pair,'source_pairing_report_sha256':digest(report_file),'source_pose_sha256':digest(pose_file),'native_source_sha256':digest(src),'driver_git_commit':subprocess.check_output(['git','rev-parse','HEAD'],cwd=driver,text=True).strip(),'radius_rgb_px_exploratory':a.radius_px,'method':'factory-calibrated libfreenect2 registration color_depth_map nearest depth pixel within configured RGB radius; getPointXYZ returns depth-camera-space meters','limitations':['YOLO landmarks are estimated, not validated anatomical joint centers','One-to-one temporal pairing does not prove exposure simultaneity','Depth nearest-match may represent foreground/background surface, not joint center','No anatomical accuracy validation, no rep counting','XYZ coordinate system is depth camera, not world or floor-aligned'],'results_csv_sha256':digest(result),'joint_angles':measurements,'valid_joint_count':sum(r['valid']=='1' for r in rows)}
    summary=output/f'pair_{a.pair:04d}_summary.json';summary.write_text(json.dumps(provenance,indent=2)+'\n')
    print('=== MEASURED 3D SKELETAL ANGLES (EXPLORATORY, NOT ANATOMICAL VALIDATION) ===')
    for k,v in measurements.items():print(k,':', 'INVALID' if v is None else f'{v:.3f} deg')
    print('VALID JOINTS',provenance['valid_joint_count'],'/17')
    print('SUMMARY',summary)

if __name__=='__main__':main()
