#!/usr/bin/env python3
"""One-run offline Kinect v2 RGB + native depth -> calibrated XYZ, knee angles, PLY clouds.

Requires original completed KinectCapture recording; makes no hardware access or new recording.
Do not treat RGB-estimated surface landmarks as validated anatomical joint centers.
"""
import argparse
import csv
import hashlib
import json
import math
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

JOINTS = ('nose','left_eye','right_eye','left_ear','right_ear','left_shoulder','right_shoulder',
          'left_elbow','right_elbow','left_wrist','right_wrist','left_hip','right_hip',
          'left_knee','right_knee','left_ankle','right_ankle')


def sha(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for data in iter(lambda:f.read(1024*1024),b''):h.update(data)
    return h.hexdigest()


def jsonlines(path):
    with open(path) as f:
        for line in f:
            if line.strip():yield json.loads(line)


def pose_generate(recording, path, model_name, device, batch, imgsz):
    from ultralytics import YOLO
    from kinect_3d_offline_stage1 import safe_rel
    journal=list(jsonlines(recording/'frames.ndjson'))
    colors=[e for e in journal if e['stream']=='color']
    model=YOLO(model_name)
    result=[]
    print(f'POSE: {len(colors)} RGB frames, model={model_name}',flush=True)
    for k in range(0,len(colors),batch):
        items=colors[k:k+batch]
        paths=[str(safe_rel(recording,x['path'])) for x in items]
        predictions=model.predict(source=paths,device=device,imgsz=imgsz,
                                  max_det=2,verbose=False,stream=False)
        if len(predictions)!=len(items):raise RuntimeError('YOLO output count mismatch')
        for entry,pred in zip(items,predictions):
            n=len(pred.boxes)
            kp=[]
            if n==1 and pred.keypoints is not None:
                arr=pred.keypoints.data.cpu().numpy()
                if arr.shape==(1,17,3):kp=[arr[0].astype(float).tolist()]
            result.append({'index':entry['index'],'sequence':entry['sequence'],
                           'device_timestamp':entry['device_timestamp'],
                           'arrival_offset_us':entry['arrival_offset_us'],
                           'people':n,'keypoints':kp})
        print(f'POSE PROGRESS: {min(k+batch,len(colors))}/{len(colors)}',flush=True)
    out={'source_recording':str(recording.resolve()),'model':model_name,
         'method':'Ultralytics YOLO pose, unvalidated image keypoints',
         'detections':result}
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(out,indent=2)+'\n')


def compile_native(root,source,output):
    driver=root/'libfreenect2-metal'
    configs=sorted((driver/'build').rglob('libfreenect2/config.h'))
    libraries=sorted((driver/'build').rglob('libfreenect2.so'))
    if not configs or not libraries:
        raise RuntimeError('Missing native libfreenect2 build/config.h; compile your existing driver first')
    library=libraries[0]
    cmd=['g++','-std=c++11','-O2','-I',str(driver/'include'),
         '-I',str(configs[0].parent.parent),str(source),str(library),
         '-Wl,-rpath,'+str(library.parent),'-pthread','-o',str(output)]
    print('COMPILING: single-pass native depth registration',flush=True)
    subprocess.run(cmd,check=True)


def angle3(a,b,c):
    if any(not math.isfinite(v) for p in (a,b,c) for v in p):return None
    x=[a[i]-b[i] for i in range(3)]
    y=[c[i]-b[i] for i in range(3)]
    nx=math.sqrt(sum(q*q for q in x));ny=math.sqrt(sum(q*q for q in y))
    if nx<1e-8 or ny<1e-8:return None
    return math.degrees(math.acos(max(-1,min(1,sum(v*w for v,w in zip(x,y))/(nx*ny)))))


def prepare_pairs(pairing,pose,output):
    detections={int(p['index']):p for p in pose['detections']}
    if len(detections)!=len(pose['detections']):raise RuntimeError('Duplicate pose indices')
    with output.open('w',newline='') as f:
        w=csv.writer(f)
        for k,p in enumerate(pairing['pairs']):
            pred=detections.get(p['color_index'])
            if pred is None or pred['device_timestamp']!=p['color_timestamp']:
                raise RuntimeError(f'Pose/pair mismatch at pair {k}')
            kp=pred.get('keypoints') or []
            if pred['people']!=1 or len(kp)!=1 or len(kp[0])!=17:
                values=[float('nan')]*51
            else:
                values=[float(v) for point in kp[0] for v in point[:3]]
                if len(values)!=51:raise RuntimeError('Invalid pose keypoint coordinates')
            w.writerow([k,p['color_index'],p['color_timestamp'],p['depth_timestamp'],
                        float(p['color_arrival_offset_us'])/1e6,*values])


def postprocess(xyzpath,pairing_path,posepath,exe,source,output,radius,cloud_every,observed_repetitions):
    groups={}
    with xyzpath.open(newline='') as f:
        for row in csv.DictReader(f):
            i=int(row['pair_index']);groups.setdefault(i,{})[row['joint']]=row
    pairing=json.loads(pairing_path.read_text())
    pose=json.loads(posepath.read_text())
    seq_by_index={int(d['index']):int(d['sequence']) for d in pose['detections']}
    records=[];missing=[];coverage={'left':0,'right':0}
    for i,p in enumerate(pairing['pairs']):
        joints=groups.get(i,{})
        if len(joints)!=17:
            missing.append(i)
        record={'pair_index':i,'color_index':p['color_index'],'color_sequence':seq_by_index[p['color_index']],
                'color_timestamp_ticks':p['color_timestamp'],
                'depth_timestamp_ticks':p['depth_timestamp'],
                'pairing_delta_ms':p['signed_clock_difference_ms'],
                'arrival_s':float(p['color_arrival_offset_us'])/1e6,
                'valid_xyz_joints':sum(j.get('valid')=='1' for j in joints.values())}
        for side in ('left','right'):
            parts=[];matches=[]
            for name in ('hip','knee','ankle'):
                r=joints.get(f'{side}_{name}')
                if not r or r['valid']!='1':parts=[];break
                parts.append(tuple(float(r[k]) for k in ('x_depth_m','y_depth_m','z_depth_m')))
                matches.append(float(r['match_distance_px']))
            angle=angle3(*parts) if len(parts)==3 else None
            record[f'{side}_knee_included_3d_deg']=angle
            record[f'{side}_knee_flexion_3d_deg']=180-angle if angle is not None else None
            record[f'{side}_hip_knee_ankle_depth_m']=[p[2] for p in parts] if len(parts)==3 else None
            record[f'{side}_max_rgb_match_distance_px']=max(matches) if len(matches)==3 else None
            if angle is not None:coverage[side]+=1
        records.append(record)
    output.mkdir(parents=True,exist_ok=True)
    csvout=output/'knee_3d_trajectory.csv'
    columns=['pair_index','color_index','color_sequence','arrival_s','color_timestamp_ticks','depth_timestamp_ticks','pairing_delta_ms',
             'valid_xyz_joints','left_knee_included_3d_deg','right_knee_included_3d_deg',
             'left_knee_flexion_3d_deg','right_knee_flexion_3d_deg',
             'left_max_rgb_match_distance_px','right_max_rgb_match_distance_px']
    with csvout.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=columns,extrasaction='ignore');w.writeheader();w.writerows(records)
    summaries={}
    for side in ('left','right'):
        values=[r[f'{side}_knee_flexion_3d_deg'] for r in records if r[f'{side}_knee_flexion_3d_deg'] is not None]
        summaries[side]={'valid_pairs':len(values),'min_observed_flexion_deg':min(values) if values else None,
                         'max_observed_flexion_deg':max(values) if values else None}
    cloudfiles=sorted(str(p) for p in output.glob('native_xyz.csv_pair_*.ply'))
    report={'status':'NATIVE_3D_RECONSTRUCTION_FINISHED','source_recording':pairing['source_recording'],
            'pairing_file':str(pairing_path),'pose_file':str(posepath),
            'source_journal_sha256':pairing['journal_sha256'],'source_manifest_sha256':pairing['manifest_sha256'],
            'source_pose_sha256':sha(posepath),'source_pairing_sha256':sha(pairing_path),
            'native_source_sha256':sha(source),'native_binary_sha256':sha(exe),
            'native_xyz_csv_sha256':sha(xyzpath),'total_paired_frames':len(pairing['pairs']),
            'complete_xyz_rows_per_pair':len(groups)-len(missing),'missing_native_pairs':missing,
            'knee_coverage':summaries,
            'missing_sequence_positions_in_paired_RGB':sum(max(0,b['color_sequence']-a['color_sequence']-1) for a,b in zip(records,records[1:])),
            'rgb_depth_match_radius_px_exploratory':radius,
            'pointcloud_every_n_pairs':cloud_every,
            'point_cloud_files':[{'path':path,'sha256':sha(Path(path))} for path in cloudfiles],
            'manual_observed_repetitions':observed_repetitions,
            'manual_repetitions_provenance':'User-specified visually observed repetitions; not a native-sensor algorithmic count',
            'biomechanical_status':'EXPLORATORY_SURFACE_LANDMARKS_NOT_ANATOMICALLY_VALIDATED',
            'method':'libfreenect2 Replay CpuPacketPipeline + factory-calibrated Registration.apply(true) + registered color/depth map + getPointXYZ in depth-camera coordinates meters',
            'limitations':['MP4 playback time is not device-clock time; arrival_s is recording arrival offset.',
                           'RGB/depth pairing is by proximity, not hardware exposure synchrony.',
                           'YOLO landmarks are estimates; registered depth is the nearest visible surface, not an internal joint center.',
                           'No anatomical ground-truth angle or clinical accuracy established.',
                           'No interpolation across missing frames; rep boundaries remain to be annotated from sensor trajectories.',
                           'Point cloud is depth-camera coordinate frame, not floor-aligned or watertight body reconstruction.']}
    (output/'report_3d.json').write_text(json.dumps(report,indent=2)+'\n')
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        plt.figure(figsize=(13,5))
        for side in ('left','right'):
            previous=None;blocks=[];current=[]
            for r in records:
                val=r[f'{side}_knee_flexion_3d_deg']
                if val is None or (previous is not None and r['color_sequence']!=previous+1):
                    if current:blocks.append(current)
                    current=[]
                if val is not None:current.append((r['arrival_s'],val))
                previous=r['color_sequence']
            if current:blocks.append(current)
            for block in blocks:
                plt.plot([t for t,_ in block],[v for _,v in block],
                         label=f'{side} knee' if block is blocks[0] else '_nolegend_',linewidth=.8)
        plt.title('Kinect v2 depth-camera 3D knee flexion — exploratory surface landmarks')
        plt.xlabel('Recording host arrival offset (s)');plt.ylabel('Flexion = 180° - included angle (degrees)')
        plt.legend();plt.grid(alpha=.3);plt.tight_layout();plt.savefig(output/'knee_3d_trajectory.png',dpi=150);plt.close()
    except ImportError:
        print('Plot skipped: matplotlib unavailable',flush=True)
    print('\n=== 3D KNEE DEPTH MEASUREMENTS COMPLETE ===',flush=True)
    print('PAIRS:',len(records),'MISSING NATIVE:',len(missing),flush=True)
    print('LEFT valid:',coverage['left'],'RIGHT valid:',coverage['right'],flush=True)
    print('POINT CLOUD FILES:',len(cloudfiles),flush=True)
    print('TRAJECTORY:',csvout,flush=True)
    print('REPORT:',output/'report_3d.json',flush=True)


def self_test():
    assert abs(angle3((0,1,0),(0,0,0),(1,0,0))-90)<1e-9
    assert abs(angle3((0,1,0),(0,0,0),(0,-1,0))-180)<1e-9
    assert angle3((0,0,0),(0,0,0),(0,1,0)) is None
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as temp:
        p=Path(temp)/'pairs.csv'
        pairing={'pairs':[{'color_index':1,'color_timestamp':2,'depth_timestamp':3,'color_arrival_offset_us':500000}]}
        pose={'detections':[{'index':1,'device_timestamp':2,'people':1,'keypoints':[[[3,4,.9]]*17]}]}
        prepare_pairs(pairing,pose,p)
        rows=list(csv.reader(p.open()))
        assert len(rows)==1 and len(rows[0])==56 and rows[0][:5]==['0','1','2','3','0.5']
        assert len(JOINTS)==17
    print('SELF-TEST PASS: 3D angle and native replay input contract (not live/native execution)')


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--self-test',action='store_true')
    ap.add_argument('--project',type=Path,default=Path.home()/'kinect_v2')
    ap.add_argument('--recording',type=Path)
    ap.add_argument('--output',type=Path)
    ap.add_argument('--pose',type=Path,help='Existing pose_report.json; generate one when absent')
    ap.add_argument('--model',default='yolo11n-pose.pt',help='YOLO pose model file or Ultralytics model ID')
    ap.add_argument('--device',default='0',help='YOLO device, e.g. 0 for NVIDIA GPU or cpu')
    ap.add_argument('--batch',type=int,default=12)
    ap.add_argument('--imgsz',type=int,default=640)
    ap.add_argument('--max-delta-ms',type=float,required=False,help='Explicit timestamp match tolerance, e.g. 20')
    ap.add_argument('--radius-px',type=int,default=8,help='Exploratory color-depth matching radius, not anatomical tolerance')
    ap.add_argument('--cloud-every',type=int,default=150,help='Export PLY from every Nth paired frame; 0 disables')
    ap.add_argument('--native-timeout',type=int,default=900)
    ap.add_argument('--observed-repetitions',type=int,help='Optional human-verified repetition count; do not infer from Kinect angles')
    a=ap.parse_args()
    if a.self_test:return self_test()
    if a.max_delta_ms is None or not (0<=a.max_delta_ms<1000):ap.error('Specify --max-delta-ms [0,1000)')
    if not(1<=a.batch<=64 and 64<=a.imgsz<=2048 and 0<=a.radius_px<=80 and 0<=a.cloud_every<=100000 and 1<=a.native_timeout<=3600):
        ap.error('Invalid batch/imgsz/radius/cloud/time limits')
    if a.observed_repetitions is not None and a.observed_repetitions<0:ap.error('Repetition count must be nonnegative')
    root=a.project.expanduser().resolve()
    recording=(a.recording or root/'evidence/knee_front_voice_20261103T061722Z').expanduser().resolve()
    out=(a.output or root/'results/biomechanics/knee_front_voice/3d').expanduser().resolve()
    if not (recording/'recording.complete').is_file():raise RuntimeError('Cannot process incomplete recording')
    out.mkdir(parents=True,exist_ok=True)
    posepath=(a.pose.expanduser().resolve() if a.pose else out/'pose_report.json')
    if not posepath.is_file():pose_generate(recording,posepath,a.model,a.device,a.batch,a.imgsz)
    else:print('REUSE EXISTING POSE:',posepath,flush=True)
    from kinect_3d_offline_stage1 import inspect
    pairingpath=out/'pairing_report.json'
    inspect(recording,posepath,pairingpath,a.max_delta_ms,True)
    pairing=json.loads(pairingpath.read_text());pose=json.loads(posepath.read_text())
    if not pairing['pairs']:raise RuntimeError('No candidate RGB/depth pairs at chosen tolerance')
    if sha(posepath)!=pairing['pose_report_sha256']:raise RuntimeError('Pose integrity mismatch')
    src=Path(__file__).with_name('kinect_3d_batch.cpp');exe=out/'kinect_3d_batch'
    compile_native(root,src,exe)
    incsv=out/'native_pairs_input.csv';prepare_pairs(pairing,pose,incsv)
    xyz=out/'native_xyz.csv'
    print(f'=== SINGLE-PASS NATIVE REPLAY — {len(pairing["pairs"])} PAIRS ===',flush=True)
    cmd=[str(exe),str(recording),str(incsv),str(xyz),str(a.radius_px),str(a.cloud_every),str(a.native_timeout)]
    subprocess.run(cmd,check=True)
    postprocess(xyz,pairingpath,posepath,exe,src,out,a.radius_px,a.cloud_every,a.observed_repetitions)

if __name__=='__main__':
    try:main()
    except Exception as e:
        print('3D ANALYSIS FAILED:',e,file=sys.stderr)
        sys.exit(2)
