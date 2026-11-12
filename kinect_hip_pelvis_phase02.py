#!/usr/bin/env python3
"""Kinect v2 Phase 02: non-destructive hip/pelvis kinematics from saved native XYZ.

All XYZ are depth-camera surface-point coordinates (meters), NOT anatomical joint centers.
Camera Y is image-down, NOT verified gravity vertical. No capture/replay/pose inference.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import struct
import tempfile
from collections import defaultdict
from pathlib import Path

VIEWS = ('front', 'right', 'left')
HIP_JOINTS = ('left_hip', 'right_hip', 'left_knee', 'right_knee',
              'left_shoulder', 'right_shoulder')
FIELDNAMES = ('pair_index', 'arrival_s', 'left_hip_x_m', 'left_hip_y_m', 'left_hip_z_m',
              'right_hip_x_m', 'right_hip_y_m', 'right_hip_z_m',
              'pelvis_mid_x_m', 'pelvis_mid_y_m', 'pelvis_mid_z_m',
              'pelvis_mid_y_displacement_from_first_valid_m',
              'pelvis_interhip_distance_m', 'pelvis_interhip_line_camera_y_deg',
              'left_hip_included_shoulder_hip_knee_deg', 'right_hip_included_shoulder_hip_knee_deg',
              'left_hip_flexion_proxy_deg', 'right_hip_flexion_proxy_deg',
              'pelvis_mid_speed_m_s', 'pelvis_mid_camera_y_velocity_m_s',
              'left_hip_flexion_proxy_angular_velocity_deg_s',
              'right_hip_flexion_proxy_angular_velocity_deg_s',
              'left_hip_valid', 'right_hip_valid', 'left_hip_triplet_valid', 'right_hip_triplet_valid')


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for part in iter(lambda: f.read(4 * 1024 * 1024), b''):
            h.update(part)
    return h.hexdigest()


def xyz(row):
    if row is None or row.get('valid') != '1':
        return None
    try:
        p = tuple(float(row[k]) for k in ('x_depth_m', 'y_depth_m', 'z_depth_m'))
    except (ValueError, TypeError, KeyError):
        return None
    return p if all(map(math.isfinite, p)) and p[2] > 0 else None


def dist(a, b):
    return math.dist(a, b)


def angle(a, center, b):
    if any(p is None for p in (a, center, b)):
        return None
    v = tuple(x - y for x, y in zip(a, center))
    w = tuple(x - y for x, y in zip(b, center))
    vn, wn = math.sqrt(sum(q*q for q in v)), math.sqrt(sum(q*q for q in w))
    if min(vn, wn) <= 1e-8:
        return None
    return math.degrees(math.acos(max(-1., min(1., sum(x*y for x,y in zip(v,w))/(vn*wn)))))


def blank(v):
    return '' if v is None else v


def dec(value):
    return None if value in (None, '') else float(value)


def read_native(path):
    groups = defaultdict(dict)
    times = {}
    with path.open(newline='') as f:
        reader = csv.DictReader(f)
        required = {'pair_index','joint','valid','arrival_s','x_depth_m','y_depth_m','z_depth_m'}
        if not required.issubset(set(reader.fieldnames or [])):
            raise RuntimeError(f'Unexpected native XYZ schema: {path}: {reader.fieldnames}')
        for row in reader:
            i = int(row['pair_index']); j = row['joint']
            if j in groups[i]:
                raise RuntimeError(f'Duplicate joint {j} at pair {i}: {path}')
            groups[i][j] = row
            t = float(row['arrival_s'])
            if not math.isfinite(t):
                raise RuntimeError(f'Nonfinite timestamp, pair {i}')
            if i in times and abs(times[i]-t)>1e-7:
                raise RuntimeError(f'Inconsistent timestamps at pair {i}')
            times[i] = t
    if not groups:
        raise RuntimeError(f'Empty XYZ file: {path}')
    indices = sorted(groups)
    if indices != list(range(indices[-1]+1)):
        raise RuntimeError('Missing pair index in native CSV; refusing implicit interpolation')
    if any(times[b] <= times[a] for a,b in zip(indices, indices[1:])):
        raise RuntimeError('Nonmonotonic arrival timestamps')
    return groups, times


def compute(groups,times):
    rows=[]; first_y=None
    for i in sorted(groups):
        joint = {k:xyz(groups[i].get(k)) for k in HIP_JOINTS}
        l, r=joint['left_hip'],joint['right_hip']
        mid=tuple((a+b)/2 for a,b in zip(l,r)) if l is not None and r is not None else None
        if mid is not None and first_y is None: first_y=mid[1]
        line_angle = math.degrees(math.atan2(r[1]-l[1],r[0]-l[0])) if mid and math.hypot(r[0]-l[0],r[1]-l[1])>1e-8 else None
        row={'pair_index':i,'arrival_s':times[i],
             'pelvis_mid_y_displacement_from_first_valid_m':mid[1]-first_y if mid else None,
             'pelvis_interhip_distance_m':dist(l,r) if mid else None,
             'pelvis_interhip_line_camera_y_deg':line_angle,
             'left_hip_valid':int(l is not None),'right_hip_valid':int(r is not None)}
        for side,p in [('left',l),('right',r)]:
            for axis,k in enumerate('xyz'):
                row[f'{side}_hip_{k}_m']=p[axis] if p else None
            incl=angle(joint[f'{side}_shoulder'],p,joint[f'{side}_knee'])
            row[f'{side}_hip_included_shoulder_hip_knee_deg']=incl
            row[f'{side}_hip_flexion_proxy_deg']=180-incl if incl is not None else None
            row[f'{side}_hip_triplet_valid']=int(incl is not None)
        for axis,k in enumerate('xyz'):
            row[f'pelvis_mid_{k}_m']=mid[axis] if mid else None
        rows.append(row)
    # Consecutive paired frames only. No smoothing/interpolation or guessed cutoffs.
    for n,row in enumerate(rows):
        prev=rows[n-1] if n else None
        dt=row['arrival_s']-prev['arrival_s'] if prev else None
        speed=vy=None
        if prev and dt>0 and all(row[f'pelvis_mid_{a}_m'] is not None and prev[f'pelvis_mid_{a}_m'] is not None for a in 'xyz'):
            d=[row[f'pelvis_mid_{a}_m']-prev[f'pelvis_mid_{a}_m'] for a in 'xyz']
            speed=math.sqrt(sum(q*q for q in d))/dt
            vy=d[1]/dt
        row['pelvis_mid_speed_m_s']=speed
        row['pelvis_mid_camera_y_velocity_m_s']=vy
        for side in ('left','right'):
            key=f'{side}_hip_flexion_proxy_deg'
            row[f'{side}_hip_flexion_proxy_angular_velocity_deg_s']=(row[key]-prev[key])/dt if prev and dt>0 and row[key] is not None and prev[key] is not None else None
    return rows


def summary(values):
    data=[float(v) for v in values if v is not None and math.isfinite(float(v))]
    return {'valid_frames':len(data),'min':min(data) if data else None,
            'max':max(data) if data else None,
            'mean':sum(data)/len(data) if data else None}


def cloud_markers(path, pairs, points):
    """Colored 3D landmark overlay to open alongside the existing native cloud."""
    colors={'left_hip':(255,65,65),'right_hip':(65,185,255),'pelvis_mid':(255,230,0)}
    entries=[(*point,*colors[label]) for label,point in points.items() if point is not None]
    with path.open('wb') as f:
        hdr=(f'ply\nformat binary_little_endian 1.0\nelement vertex {len(entries)}\n'
             'property float x\nproperty float y\nproperty float z\n'
             'property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n')
        f.write(hdr.encode('ascii'))
        for p in entries:
            f.write(struct.pack('<fffBBB', *p))
    return len(entries)


def load_baseline_manifest(path):
    data={}
    with path.open() as f:
        for line in f:
            hashvalue, rel=line.rstrip('\n').split('  ',1)
            data[rel]=hashvalue
    return data


def run_view(root, view, output, manifest):
    source=root/'results'/'biomechanics'/f'knee_{view}_voice'/'3d'
    native=source/'native_xyz.csv'
    reportpath=source/'report_3d.json'
    if not native.is_file() or not reportpath.is_file():
        raise RuntimeError(f'Missing Phase 01 input: {native} or {reportpath}')
    inputs={}
    for p in (native,reportpath):
        rel=p.relative_to(root).as_posix(); actual=sha(p)
        expected=manifest.get(rel)
        if not expected or actual!=expected:
            raise RuntimeError(f'Phase 01 integrity FAILED: {rel}')
        inputs[rel]=actual
    report=json.loads(reportpath.read_text())
    # Both input files MUST match the independent frozen baseline. An additional
    # embedded digest can disagree even while the frozen evidence is unchanged.
    # Record the inconsistency explicitly; never rewrite either source or hash.
    declared_native_hash = report.get('native_xyz_csv_sha256')
    actual_native_hash = inputs[native.relative_to(root).as_posix()]
    internal_hash_matches = declared_native_hash == actual_native_hash
    if not internal_hash_matches:
        print(f'PROVENANCE DISCREPANCY [{view.upper()}]: native_xyz.csv matches frozen '
              f'Phase 01 manifest; report_3d.json embedded native_xyz_csv_sha256 differs. '
              f'Source files unchanged; continuing kinematic measurements with flagged provenance.',
              flush=True)
    groups,times=read_native(native)
    declared_pairs = int(report['total_paired_frames'])
    observed_pairs = len(groups)
    pair_count_matches = declared_pairs == observed_pairs
    if not pair_count_matches:
        print(f'PROVENANCE DISCREPANCY [{view.upper()}]: report pairs={declared_pairs}; '
              f'frozen native XYZ pairs={observed_pairs}. Continuing with observed frames.', flush=True)
    rows=compute(groups,times)
    output.mkdir(parents=True, exist_ok=True)
    csvpath=output/'hip_3d_trajectory.csv'
    with csvpath.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=FIELDNAMES,extrasaction='ignore')
        w.writeheader();w.writerows({k:blank(row.get(k)) for k in FIELDNAMES} for row in rows)
    linked=[]
    for cloud in sorted(source.glob('native_xyz.csv_pair_*.ply')):
        idx=int(cloud.stem.rsplit('_',1)[1])
        rel=cloud.relative_to(root).as_posix()
        actual=sha(cloud)
        if manifest.get(rel)!=actual:
            raise RuntimeError(f'Phase 01 cloud integrity FAILED: {rel}')
        if idx not in groups:
            print(f'UNMATCHED CLOUD [{view.upper()}]: pair={idx}; '
                  'SHA-256 verified; no landmark overlay generated.', flush=True)
            linked.append({
                'pair_index':idx,
                'original_point_cloud':rel,
                'original_point_cloud_sha256':actual,
                'association_status':'NO_MATCHING_NATIVE_XYZ_PAIR',
                'hip_overlay_cloud':None,
                'overlay_landmarks':0
            })
            continue
        p={k:xyz(groups[idx].get(k)) for k in ('left_hip','right_hip')}
        l,r=p['left_hip'],p['right_hip']
        p['pelvis_mid']=tuple((a+b)/2 for a,b in zip(l,r)) if l and r else None
        overlay=output/f'hip_landmarks_pair_{idx:04d}.ply'
        n=cloud_markers(overlay,idx,p)
        linked.append({'pair_index':idx,'arrival_s':times[idx],
                       'original_point_cloud':rel,'original_point_cloud_sha256':actual,
                       'hip_overlay_cloud':overlay.relative_to(root).as_posix(),
                       'hip_overlay_sha256':sha(overlay),'overlay_landmarks':n})
    result={'phase':'02_HIP_PELVIS','view':view,
            'status':('OFFLINE_MEASUREMENTS_COMPLETE' if internal_hash_matches and pair_count_matches
                      else 'OFFLINE_MEASUREMENTS_COMPLETE_WITH_SOURCE_REPORT_DISCREPANCY'),
            'baseline_commit':'5617ad0 (user-reported; not independently queried)',
            'paired_frames':len(rows),'declared_pairs':declared_pairs,'observed_pairs':observed_pairs,
            'pair_count_matches':pair_count_matches,'source_checksums_verified':inputs,
            'source_report_internal_native_sha256':declared_native_hash,
            'native_xyz_actual_sha256':actual_native_hash,
            'source_report_internal_hash_matches':internal_hash_matches,
            'source_integrity_note':('Both input files match frozen Phase 01 manifest. '
                 'Embedded native_xyz_csv_sha256 differs from frozen native CSV.'
                 if not internal_hash_matches else 'Frozen baseline and embedded hash agree.'),
            'measurements':{k:summary([r[k] for r in rows]) for k in (
                'left_hip_x_m','right_hip_x_m','pelvis_mid_y_displacement_from_first_valid_m',
                'pelvis_interhip_distance_m','left_hip_flexion_proxy_deg',
                'right_hip_flexion_proxy_deg','pelvis_mid_speed_m_s',
                'pelvis_mid_camera_y_velocity_m_s')},
            'point_clouds':linked,'trajectory_path':csvpath.relative_to(root).as_posix(),
            'trajectory_sha256':sha(csvpath),
            'method':'Existing native registered depth-camera XYZ + existing YOLO-derived surface landmarks; no reconstruction',
            'coordinate_convention':'Depth camera X/Y/Z meters; Y-positive is down in image, NOT measured gravity vertical',
            'angle_convention':'Included 3D shoulder-hip-knee angle; hip flexion proxy = 180 - included angle (NOT anatomical pelvis-relative hip rotation)',
            'derivatives':'Raw consecutive paired-frame backward differences; no smoothing, no interpolation',
            'limitations':['Single camera viewpoint per independent session',
                           'Surface matches are not anatomically verified joint centers',
                           'Shoulder-hip-knee angle is a trunk-thigh proxy, not validated hip flexion',
                           'Interhip camera-frame line angle is not anatomically defined pelvic tilt',
                           'Depth-camera Y motion is not floor-normal or gravity-aligned displacement',
                           'Existing PLY clouds are linked, not regenerated or fused',
                           'Velocity on raw reconstructed landmarks can be noisy']}
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        fig,axs=plt.subplots(3,1,figsize=(13,9),sharex=True)
        t=[r['arrival_s'] for r in rows]
        for side in ('left','right'):
            axs[0].plot(t,[r[f'{side}_hip_flexion_proxy_deg'] for r in rows],label=side,lw=.8)
        axs[0].set_ylabel('Hip flexion proxy (deg)');axs[0].legend()
        axs[1].plot(t,[r['pelvis_mid_y_displacement_from_first_valid_m'] for r in rows],lw=.8)
        axs[1].set_ylabel('Camera Y displacement (m)')
        axs[2].plot(t,[r['pelvis_interhip_distance_m'] for r in rows],lw=.8)
        axs[2].set_ylabel('Interhip distance (m)');axs[2].set_xlabel('Host arrival offset (s)')
        for ax in axs: ax.grid(alpha=.25)
        fig.suptitle(f'Kinect v2 Phase 02: {view} — measured surface geometry (not validated anatomy)')
        fig.tight_layout();fig.savefig(output/'hip_3d_trajectory.png',dpi=140);plt.close(fig)
        result['plot']=(output/'hip_3d_trajectory.png').relative_to(root).as_posix()
    except ImportError:
        result['plot']=None
    (output/'hip_3d_report.json').write_text(json.dumps(result,indent=2)+'\n')
    print(f'{view.upper()}: pairs={len(rows)} left_hip={summary(r["left_hip_x_m"] for r in rows)["valid_frames"]} '
          f'right_hip={summary(r["right_hip_x_m"] for r in rows)["valid_frames"]} '
          f'left_triplet={summary(r["left_hip_flexion_proxy_deg"] for r in rows)["valid_frames"]} '
          f'right_triplet={summary(r["right_hip_flexion_proxy_deg"] for r in rows)["valid_frames"]} '
          f'linked_clouds={len(linked)}',flush=True)
    return result


def self_test():
    assert abs(angle((0,1,1),(0,0,1),(1,0,1))-90)<1e-9
    assert angle((0,0,1),(0,0,1),(0,1,1)) is None
    assert xyz({'valid':'0','x_depth_m':'1','y_depth_m':'2','z_depth_m':'3'}) is None
    joints={0:{},1:{},2:{}}
    times={0:0.,1:.1,2:.2}
    for i in range(3):
        for label,x,y,z in [('left_hip',0,.5+i*.1,2),('right_hip',.4,.5+i*.1,2),
                            ('left_shoulder',0,0+i*.1,2),('right_shoulder',.4,0+i*.1,2),
                            ('left_knee',0,1+i*.1,2),('right_knee',.4,1+i*.1,2)]:
            joints[i][label]={'valid':'1','x_depth_m':str(x),'y_depth_m':str(y),'z_depth_m':str(z)}
    rows=compute(joints,times)
    assert len(rows)==3 and rows[0]['pelvis_mid_speed_m_s'] is None
    assert abs(rows[1]['pelvis_mid_speed_m_s']-1)<1e-8
    assert abs(rows[2]['pelvis_mid_y_displacement_from_first_valid_m']-.2)<1e-8
    assert abs(rows[1]['left_hip_flexion_proxy_deg'])<1e-8
    joints[1]['right_hip']['valid']='0'
    rows=compute(joints,times)
    assert rows[1]['pelvis_mid_y_m'] is None and rows[2]['pelvis_mid_speed_m_s'] is None
    with tempfile.TemporaryDirectory() as d:
        path=Path(d)/'marker.ply'
        assert cloud_markers(path,0,{'left_hip':(0,0,1),'right_hip':None,'pelvis_mid':None})==1
        assert b'element vertex 1\n' in path.read_bytes()[:200]
    print('SELF-TEST PASS: geometry, missing-data handling, derivatives, overlay PLY',flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--self-test',action='store_true')
    p.add_argument('--project',type=Path,default=Path.home()/'kinect_v2')
    a=p.parse_args()
    if a.self_test:
        self_test();return
    root=a.project.expanduser().resolve()
    m=root/'results/research_baseline_001/SHA256SUMS.txt'
    if not m.is_file():raise SystemExit('Missing frozen Phase 01 SHA256SUMS.txt')
    manifest=load_baseline_manifest(m)
    outroot=root/'results/biomechanics/hip_pelvis_phase02'
    reports=[]
    for view in VIEWS:
        reports.append(run_view(root,view,outroot/view,manifest))
    discrepancies=[r['view'] for r in reports if not r['source_report_internal_hash_matches']]
    index={'phase':'02_HIP_PELVIS',
           'status':('THREE_VIEW_OFFLINE_RUN_COMPLETE_WITH_SOURCE_DISCREPANCY' if discrepancies
                     else 'THREE_VIEW_OFFLINE_RUN_COMPLETE'),
           'source_report_hash_discrepancy_views':discrepancies,
           'source_baseline_manifest':str(m.relative_to(root)),
           'source_baseline_manifest_sha256':sha(m),
           'views':[{ 'view':r['view'],'paired_frames':r['paired_frames'],
                      'point_clouds':len(r['point_clouds']),
                      'report':f'results/biomechanics/hip_pelvis_phase02/{r["view"]}/hip_3d_report.json'} for r in reports]}
    (outroot/'phase02_index.json').write_text(json.dumps(index,indent=2)+'\n')
    print('PHASE 02 COMPLETE: '+str(outroot/'phase02_index.json'),flush=True)


if __name__=='__main__':
    main()
