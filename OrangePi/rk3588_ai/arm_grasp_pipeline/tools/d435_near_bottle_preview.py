#!/usr/bin/env python3
"""Camera-only paired close-up recognition check; never imports arm transport."""
import argparse
from collections import Counter
import json
from pathlib import Path
import signal
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from arm_grasp_pipeline.near_bottle_detection import infer_context


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--benchmark_frames',type=int,default=30)
    p.add_argument('--scale',type=float,default=2.)
    p.add_argument('--conf',type=float,default=.25)
    p.add_argument('--save_dir',required=True)
    args=p.parse_args()
    if not 0<args.conf<=1 or args.benchmark_frames<0 or not 1<=args.scale<=2.5:
        raise ValueError('invalid detection/benchmark options')
    import cv2
    from arm_grasp_pipeline.realsense_source import D435Source
    from arm_grasp_pipeline.rknn_yolo_detector import RknnYolo11Detector
    source=D435Source()
    detector=RknnYolo11Detector(str(ROOT.parent/'models/official_yolo11.rknn'),
        str(ROOT.parent/'rknn_model_zoo/examples/yolo11/python'),
        object_threshold=min(.10,args.conf) if args.benchmark_frames else args.conf)
    run=Path(args.save_dir).expanduser();run.mkdir(parents=True,exist_ok=False)
    scales=(1.,1.5,2.,2.5)
    counts={str(s):Counter() for s in scales};frames=0;benchmark=[]
    window='D435 near bottle / CAMERA ONLY / NO ARM'
    image=None;snapshot_requested=False;started=time.monotonic()
    def request(signum=None,frame=None):
        nonlocal snapshot_requested
        snapshot_requested=True
    previous=signal.signal(signal.SIGUSR1,request)
    summary=dict(serial_opened=False,motion_commands=0,automatic_grasp_enabled=False)
    try:
        source.start();detector.start()
        cv2.namedWindow(window,cv2.WINDOW_NORMAL);cv2.resizeWindow(window,960,520)
        print('NEAR_PREVIEW_LOG_DIR='+str(run),flush=True)
        print('INSPECTION_SIGNAL_READY; S: sample; Q/Esc: exit; 1/2/3/4: scale 1/1.5/2/2.5',flush=True)
        while True:
            frame=source.read();image=frame.color_bgr
            if frames==0:cv2.imwrite(str(run/'sample.jpg'),image)
            if frames<args.benchmark_frames:
                comparisons=[]
                for scale in scales:
                    boxes,ms=infer_context(detector,image,scale)
                    bottle=[b for b in boxes if b.cls=='bottle']
                    counts[str(scale)]['frames']+=1
                    for t in (.10,.15,.25,.45):
                        counts[str(scale)][str(t)]+=int(any(b.score>=t for b in bottle))
                    comparisons.append(dict(scale=scale,ms=ms,
                        boxes=[b.__dict__ for b in boxes],stamp=frame.monotonic_timestamp))
                    if scale==args.scale:display_boxes,display_ms=boxes,ms
                benchmark.append(comparisons)
                if args.scale not in scales:
                    display_boxes,display_ms=infer_context(detector,image,args.scale)
                if frames+1==args.benchmark_frames:
                    (run/'paired-benchmark.json').write_text(json.dumps(dict(
                        same_frames=True,counts={k:dict(v) for k,v in counts.items()},
                        comparisons=benchmark),indent=2)+'\n')
                    print('PAIRED_BENCHMARK '+json.dumps({k:dict(v) for k,v in counts.items()}),flush=True)
            else:display_boxes,display_ms=infer_context(detector,image,args.scale)
            shown=[b for b in display_boxes if b.cls=='bottle' and b.score>=args.conf]
            display=image.copy()
            for b in shown:
                cv2.rectangle(display,(b.x1,b.y1),(b.x2,b.y2),(0,255,0),2)
                cv2.putText(display,'YOLO bottle %.2f'%b.score,(max(2,b.x1),max(44,b.y1+20)),
                            cv2.FONT_HERSHEY_SIMPLEX,.55,(0,255,0),1)
            status='BOTTLE' if shown else 'NO BOTTLE'
            cv2.putText(display,'%s | context x%.1f | conf %.2f | %.1f ms'%(status,args.scale,args.conf,display_ms),
                (8,25),cv2.FONT_HERSHEY_SIMPLEX,.48,(0,255,255),1)
            cv2.putText(display,'RGB recognition only / no depth claim / NO ARM / Q: exit / S: sample',
                (8,image.shape[0]-10),cv2.FONT_HERSHEY_SIMPLEX,.4,(0,255,255),1)
            cv2.imshow(window,display);key=cv2.waitKey(1)&255
            if key in (27,ord('q'),ord('Q')):break
            if key in (ord('1'),ord('2'),ord('3'),ord('4')):args.scale=scales[key-ord('1')]
            if key in (ord('s'),ord('S')) or snapshot_requested:
                snapshot_requested=False;cv2.imwrite(str(run/'inspection.jpg'),display)
                (run/'inspection.json').write_text(json.dumps(dict(stamp=frame.monotonic_timestamp,
                    context_scale=args.scale,confidence=args.conf,boxes=[b.__dict__ for b in display_boxes]),indent=2)+'\n')
            frames+=1
            visible=cv2.getWindowProperty(window,cv2.WND_PROP_VISIBLE)
            if visible==0 or (visible<0 and cv2.getWindowProperty(window,cv2.WND_PROP_AUTOSIZE)<0):break
    except KeyboardInterrupt:summary['reason']='operator_stop'
    except Exception as exc:
        summary['reason']=str(exc);raise
    finally:
        signal.signal(signal.SIGUSR1,previous);source.stop();detector.close();cv2.destroyAllWindows()
        if image is not None:cv2.imwrite(str(run/'last.jpg'),image)
        summary.update(frames=frames,elapsed_s=time.monotonic()-started,scale=args.scale,confidence=args.conf)
        (run/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')


if __name__=='__main__':main()
