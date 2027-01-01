"""Offline bag -> isolated test receiver. No ROS master, publishers, actions or replay of commands."""
import sys
from pathlib import Path
import threading
import time

import cv2
import numpy as np
import rosbag
import yaml
from nav_msgs.msg import OccupancyGrid

workspace = Path.home()/'cleanscout_rover'
sys.path.insert(0,str(workspace/'src/csrpi_base_bridge/scripts'))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import rover_pose
import lan_readonly as lan


def map_msg():
    path = workspace/'src/clbrobot_project/clbrobot/maps/407-5.22-2120.yaml'
    meta = yaml.safe_load(path.read_text())
    assert not meta['negate'] and meta['origin'][2] == 0
    image = cv2.imread(str(path.parent/meta['image']),0)
    prob = (255.-np.flipud(image))/255.
    m = OccupancyGrid()
    m.header.frame_id = 'map'
    m.info.height,m.info.width = image.shape
    m.info.origin.position.x,m.info.origin.position.y = meta['origin'][:2]
    m.info.origin.orientation.w = 1.
    m.info.resolution = float(np.float32(meta['resolution']))
    m.data = np.where(prob>meta['occupied_thresh'],100,np.where(prob<meta['free_thresh'],0,-1)).ravel().tolist()
    return m


def replay(bag_path,url):
    token = sys.stdin.readline().strip()
    assert len(token)>=24
    grid = map_msg()
    ws = lan.connect(url)
    stop = threading.Event()
    feed = lan.Feed()
    def play():
        try:
            with rosbag.Bag(bag_path,'r') as bag:
                first, start = bag.get_start_time(), time.monotonic()
                for topic,msg,stamp in bag.read_messages(topics=list(lan.TOPICS)):
                    if stop.wait(max(0,(stamp.to_sec()-first)/2+start-time.monotonic())):
                        return
                    feed.receive(msg,topic)
            stop.wait(1)
        finally:
            stop.set()
    try:
        r = lan.Relay(ws,'bag-fixture',feed,rover_pose,Path.home()/'.ros/cleanscout')
        r.resident = 'lan_readonly'
        if r.handshake(token) != 'NAV_V1_READONLY':
            raise RuntimeError('unsupported')
        feed.receive(grid,'/map')
        # Match ROS latched delivery at subscription time, never preload dynamic TF.
        with rosbag.Bag(bag_path,'r') as bag:
            for topic,msg,_ in bag.read_messages(topics=['/tf_static']):
                feed.receive(msg,topic)
                break
        thread=threading.Thread(target=play,daemon=True)
        thread.start()
        lan.pump(r,stop,lambda _:None)
        print('sent',r.sent,'bytes',r.total,'peak',feed.peak)
        assert r.sent[lan.RESULT]==2 and r.sent[lan.TEB+'local_plan']>0
    finally:
        stop.set()
        ws.close()


if __name__=='__main__':
    replay(sys.argv[1],sys.argv[2])
