#!/usr/bin/env python3
"""Read-only fixed-camera plane calibration; no robot transport is imported."""
import argparse
from collections import deque
from dataclasses import asdict
import hashlib
import json
import math
from pathlib import Path
import sys
import time

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from arm_grasp_pipeline.usb_camera_source import USBCameraSource
from arm_grasp_pipeline.external_plane_map import capture_timestamp,plane_evidence


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--near_radius_cm',required=True,type=float)
    parser.add_argument('--width_cm',default=21.,type=float)
    parser.add_argument('--length_cm',default=29.7,type=float)
    parser.add_argument('--rear_offset_cm',default=0.,type=float)
    parser.add_argument('--device')
    parser.add_argument('--mount_id',default='external-fixed-v1')
    parser.add_argument('--profile',default=str(ROOT/'config/external_bottle_plane.json'))
    args=parser.parse_args(argv)
    if (not all(math.isfinite(v) for v in (args.near_radius_cm,args.width_cm,args.length_cm,args.rear_offset_cm))
            or min(args.near_radius_cm,args.width_cm,args.length_cm)<=0):
        raise ValueError('physical dimensions must be finite; radius and paper sides must be positive')
    path=Path(args.profile).expanduser()
    if path.exists():raise ValueError('profile exists; choose a new --profile, do not overwrite calibration')
    config_path=ROOT/'config/arm_grasp_default.json'
    config=json.loads(config_path.read_text(encoding='utf-8'))
    yaw=config['joint_pwm_calibration']
    if not yaw.get('calibrated'):raise ValueError('existing Servo000 calibration is not accepted')
    dependencies={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (
        ROOT/'tools/manual_distance_grasp.py',ROOT/'config/manual_distance_grasp.json',config_path)}
    x0=args.rear_offset_cm;x1=x0+args.length_cm;half=args.width_cm/2
    world=[[x0,half],[x0,-half],[x1,-half],[x1,half]]
    center=[(x0+x1)/2,0.]
    import cv2
    source=USBCameraSource(args.device)
    points=[];anchors=[];history=deque(maxlen=90)
    previous_gray=None;previous_stamp=None;current_stamp=None
    display_scale=1.
    status='Click rear-left, rear-right, front-right, front-left, then center.'
    names=('REAR LEFT','REAR RIGHT','FRONT RIGHT','FRONT LEFT','CENTER')
    window='USB plane calibration / READONLY / no arm'
    evidence=None;image=None;stable_since=None

    def reset(message):
        nonlocal status,evidence,stable_since
        points.clear();anchors.clear();history.clear();evidence=None;stable_since=None;status=message

    def click(event,x,y,flags,param):
        if event==cv2.EVENT_LBUTTONDOWN and len(points)<5 and image is not None:
            u=x/display_scale;v=(y-40)/display_scale
            if 0<=u<image.shape[1] and 0<=v<image.shape[0]:
                points.append([u,v]);anchors.append([u,v]);history.clear()

    try:
        source.start()
        # Fixed canvas keeps click coordinates exact even on older GTK OpenCV.
        # The normal preview remains resizable; only this calibration is fixed.
        cv2.namedWindow(window,cv2.WINDOW_AUTOSIZE)
        cv2.setMouseCallback(window,click)
        while True:
            image,arrival=source.read()
            current_stamp=capture_timestamp(source.cap.get(cv2.CAP_PROP_POS_MSEC),arrival,previous_stamp)
            gap=None if previous_stamp is None else current_stamp-previous_stamp
            previous_stamp=current_stamp
            gray=cv2.cvtColor(image,cv2.COLOR_BGR2GRAY)
            if points and previous_gray is not None:
                tracked,ok,error=cv2.calcOpticalFlowPyrLK(previous_gray,gray,
                    np.asarray(points,np.float32).reshape(-1,1,2),None,
                    winSize=(21,21),maxLevel=2)
                if (tracked is None or not np.all(ok) or np.max(error)>20 or
                        np.max(np.linalg.norm(tracked.reshape(-1,2)-np.asarray(anchors),axis=1))>2):
                    reset('Camera/paper moved or feature lost. Select all five points again.')
                else:points[:]=tracked.reshape(-1,2).tolist()
            previous_gray=gray
            evidence=None
            if len(points)==5:
                if gap is not None and gap>.3:history.clear();stable_since=None
                if stable_since is None:stable_since=current_stamp
                history.append(np.asarray(points))
                jitter=float(np.max(np.linalg.norm(np.asarray(history)-np.median(history,axis=0),axis=2)))
                if jitter>1.:
                    history.clear();stable_since=current_stamp
                    status='Waiting for stationary paper/camera.'
                elif len(history)>=15 and current_stamp-stable_since>=1.5:
                    median=np.median(history,axis=0)
                    try:
                        evidence=plane_evidence(median[:4],world,median[4],center)
                        status='PLANE CHECK PASSED / S: save (grasp still disabled)'
                    except ValueError as exc:status=str(exc)
                else:status='Waiting for 1.5 seconds of fresh stable plane observations.'
            else:status='Click '+names[len(points)]+' (left/right as viewed from arm toward bottle).'
            display_scale=min(640/image.shape[1],480/image.shape[0])
            w=round(image.shape[1]*display_scale);h=round(image.shape[0]*display_scale)
            canvas=np.zeros((520,960,3),np.uint8)
            canvas[40:40+h,:w]=cv2.resize(image,(w,h))
            for index,p in enumerate(points):
                pixel=(round(p[0]*display_scale),round(p[1]*display_scale+40))
                cv2.circle(canvas,pixel,5,(0,255,0),2)
                cv2.putText(canvas,str(index+1),pixel,cv2.FONT_HERSHEY_SIMPLEX,.7,(0,255,255),2)
            for i,line in enumerate(('USB 1908:2310 / NO ARM',*names,'R: reset','S: save','Q/Esc: exit',
                'Near radius %.2f cm'%args.near_radius_cm,'Paper %.2f x %.2f cm'%(args.width_cm,args.length_cm))):
                cv2.putText(canvas,line,(650,60+30*i),cv2.FONT_HERSHEY_SIMPLEX,.45,(200,220,220),1)
            cv2.putText(canvas,status[:120],(8,26),cv2.FONT_HERSHEY_SIMPLEX,.44,(0,255,255),1)
            cv2.imshow(window,canvas)
            key=cv2.waitKey(1)&0xff
            if key in (27,ord('q'),ord('Q')):return 130
            if key in (ord('r'),ord('R')):reset('Select all five points again.')
            visible=cv2.getWindowProperty(window,cv2.WND_PROP_VISIBLE)
            if (cv2.getWindowProperty(window,cv2.WND_PROP_AUTOSIZE)<0 if visible<0 else visible==0):return 130
            if key in (ord('s'),ord('S')) and evidence is not None:
                if time.monotonic()-current_stamp>.35:raise ValueError('calibration image is stale')
                identity=dict(vid=source.device.vid,pid=source.device.pid,usb_path=source.device.usb_path,
                    shape=list(image.shape[:2]),mount_id=args.mount_id)
                data=dict(schema_version=1,camera=identity,dependencies=dependencies,
                    near_radius_cm=args.near_radius_cm,near_radius_source='operator measurement',
                    yaw_zero_pwm=yaw['zero_pwms'][0],yaw_pwm_per_deg=yaw['pwm_per_deg_by_joint'][0],
                    yaw_sign=yaw['pwm_signs'][0],support_plane_only=True,
                    pixel_anchor='bottle_bottom_on_support',bottle_validation=[],motion_ready=False,
                    capture_stamp_start=stable_since,capture_stamp_end=current_stamp,
                    stable_frames=len(history),max_pixel_jitter=jitter,**evidence)
                path.parent.mkdir(parents=True,exist_ok=True)
                with path.open('x',encoding='utf-8') as f:f.write(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
                cv2.imwrite(str(path.with_suffix('.reference.jpg')),image)
                print('PLANE_SAVED '+json.dumps(dict(path=str(path),motion_ready=False,
                    independent_error_cm=evidence['independent_error_cm'],
                    two_pixel_uncertainty_cm=evidence['two_pixel_uncertainty_cm'])),flush=True)
                return 0
    finally:
        source.stop();cv2.destroyAllWindows()


if __name__=='__main__':
    try:raise SystemExit(main())
    except KeyboardInterrupt:raise SystemExit(130)
