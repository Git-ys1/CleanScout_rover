"""Optional image context for large close-up objects; no robot/depth changes."""
import math
import numpy as np
from .target_depth import BBox


class ContextDetector:
    def __init__(self,detector,scale=2.):
        if not math.isfinite(scale) or not 1<=scale<=2.5:
            raise ValueError('context scale must be 1..2.5')
        self.detector=detector
        self.scale=scale

    def start(self):return self.detector.start()
    def close(self):return self.detector.close()
    def infer(self,image):return infer_context(self.detector,image,self.scale)


def context_image(image, scale):
    if not math.isfinite(scale) or not 1 <= scale <= 2.5:
        raise ValueError('context scale must be 1..2.5')
    h,w=image.shape[:2]
    if h<1 or w<1:raise ValueError('empty camera image')
    hh,ww=round(h*scale),round(w*scale)
    top,left=(hh-h)//2,(ww-w)//2
    canvas=np.full((hh,ww,3),114,dtype=image.dtype)
    canvas[top:top+h,left:left+w]=image
    return canvas,(left,top)


def infer_context(detector,image,scale):
    if scale==1:return detector.infer(image)
    canvas,(left,top)=context_image(image,scale)
    boxes,ms=detector.infer(canvas)
    h,w=image.shape[:2];result=[]
    for b in boxes:
        # Padding has no real camera pixels and cannot introduce a target.
        cx,cy=b.center
        if not left<=cx<left+w or not top<=cy<top+h:continue
        x1,y1=max(0,b.x1-left),max(0,b.y1-top)
        x2,y2=min(w,b.x2-left),min(h,b.y2-top)
        if x2>x1 and y2>y1:
            result.append(BBox(x1,y1,x2,y2,b.score,b.cls))
    return result,ms
