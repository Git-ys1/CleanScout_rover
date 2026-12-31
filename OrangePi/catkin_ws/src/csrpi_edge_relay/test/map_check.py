"""Offline 407 map_server trinary reconstruction. Does not export pixels or point coordinates."""
import cv2
import numpy as np
import yaml
from synthetic import WS, grid, pose

path = WS/'src/clbrobot_project/clbrobot/maps/407-5.22-2120.yaml'
info = yaml.safe_load(path.read_text())
src = cv2.imread(str(path.parent/info['image']),0)
assert src is not None and not info['negate'] and info['origin'][2]==0
p = (255.-np.flipud(src))/255.
data = np.where(p>info['occupied_thresh'],100,np.where(p<info['free_thresh'],0,-1))
msg = grid()
msg.info.height,msg.info.width = data.shape
msg.info.origin.position.x,msg.info.origin.position.y = info['origin'][:2]
msg.info.resolution = float(np.float32(info['resolution']))
msg.data = data.ravel().tolist()
print(msg.info.width,msg.info.height,msg.info.resolution,data.size,int((data==-1).sum()),pose.Map(msg).key)
