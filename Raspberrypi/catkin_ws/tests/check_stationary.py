#!/usr/bin/env python3
"""Preflight uses no serial opens. Live check only subscribes to data."""
import argparse
import math
from pathlib import Path
import subprocess
import time

PORTS = {
    "clbarm": ("fc840000.usb", "1a86", "7523", "ch341"),
    "clbbase": ("fc8c0000.usb", "1a86", "7523", "ch341"),
    "clblidar": ("fc000000.usb", "10c4", "ea60", "cp210x"),
}


def check_ports(odom_only):
    devices = set()
    for alias, (socket, vid, pid, driver) in PORTS.items():
        if odom_only and alias == "clblidar":
            continue
        link = Path("/dev") / alias
        dev = link.resolve(strict=True)
        info = subprocess.check_output(["udevadm", "info", "-q", "property", "-n", str(dev)], text=True)
        props = dict(row.split("=", 1) for row in info.splitlines() if "=" in row)
        if (not link.is_symlink() or not dev.is_char_device() or dev in devices
                or socket not in Path(props["DEVPATH"]).parts
                or (props["ID_VENDOR_ID"], props["ID_MODEL_ID"], props["ID_USB_DRIVER"]) != (vid, pid, driver)):
            raise SystemExit("unexpected or duplicate adapter: " + alias)
        devices.add(dev)
        busy = subprocess.run(["fuser", str(dev)], capture_output=True)
        if busy.returncode != 1 or busy.stderr:
            raise SystemExit("busy or cannot inspect " + alias)
        print(link, "->", dev, socket)


def check_plan(rospy, grid):
    """Ask the plugin for a path on a free strip. Never submit an action goal."""
    from geometry_msgs.msg import PoseStamped
    from nav_msgs.srv import GetPlan
    if rospy.get_param("/move_base/GlobalPlanner/old_navfn_behavior", False) is not True:
        raise SystemExit("missing Noetic GlobalPlanner boundary workaround")
    if rospy.get_param("/move_base/base_local_planner") != "teb_local_planner/TebLocalPlannerROS":
        raise SystemExit("unexpected local planner")
    service = "/move_base/GlobalPlanner/make_plan"
    rospy.wait_for_service(service, timeout=3)
    plan = rospy.ServiceProxy(service, GetPlan)
    info = grid.info
    def pose(x, y):
        p = PoseStamped()
        p.header.frame_id = grid.header.frame_id
        p.pose.orientation.w = 1.0
        p.pose.position.x = info.origin.position.x + (x + 0.5) * info.resolution
        p.pose.position.y = info.origin.position.y + (y + 0.5) * info.resolution
        return p
    w, h = info.width, info.height
    for cells in (40, 20, 10):
        for y in range(5, h - 5):
            for x in range(5, w - cells - 5, 4):
                strip = grid.data[y*w+x:y*w+x+cells+1]
                if min(strip) == max(strip) == 0:
                    path = plan(pose(x, y), pose(x+cells, y), 0.0).plan
                    if len(path.poses) < 2 or path.header.frame_id != "map":
                        raise SystemExit("GlobalPlanner returned no valid path")
                    print("GlobalPlanner: %d poses, %.2f m test strip (no action goal)" %
                          (len(path.poses), cells * info.resolution))
                    return
    raise SystemExit("no free test strip on this map")


def check_live(rviz, odom_only, rover=None):
    import rosgraph
    if not rosgraph.is_master_online():
        raise SystemExit("ROS master unavailable; start run_stationary.sh first")
    import rospy
    import tf2_ros
    from sensor_msgs.msg import LaserScan
    from nav_msgs.msg import Odometry, OccupancyGrid
    from geometry_msgs.msg import Twist
    from std_msgs.msg import Float32MultiArray, Int16MultiArray

    rospy.init_node("stationary_check", anonymous=True)
    buf = tf2_ros.Buffer()
    listener = tf2_ros.TransformListener(buf)
    types = {"/odom": Odometry, "/rf1/vel": Float32MultiArray, "/rf1/pwm": Int16MultiArray}
    if not odom_only:
        types["/scan"] = LaserScan
    if rover:
        types["/preview/cmd_vel"] = Twist
        types["/preview/rf1/wheel_target_ms"] = Float32MultiArray
        if rover == "mapping":
            types["/map"] = OccupancyGrid
    rows = {name: [] for name in types}
    def collect(msg, name):
        rows[name].append((time.monotonic(), msg))
    subs = [rospy.Subscriber(name, cls, collect, callback_args=name, queue_size=10)
            for name, cls in types.items()]
    time.sleep(8 if rover else 6)
    snapshot = {name: list(data) for name, data in rows.items()}
    now = time.monotonic()
    for name, data in snapshot.items():
        if name == "/map":
            if len(data) < 2 or now - data[-1][0] > 3 or data[-1][1].header.stamp <= data[0][1].header.stamp:
                raise SystemExit("gmapping not updating")
            print("gmapping:", len(data), "maps")
            continue
        if len(data) < 10 or now - data[-1][0] > 0.6 or data[-1][0] - data[0][0] < 4:
            raise SystemExit("missing or stale data: " + name)
        print(name, len(data), "samples, %.2f Hz" % ((len(data)-1)/(data[-1][0]-data[0][0])))
    if rover:
        if any(m != Twist() for _, m in snapshot["/preview/cmd_vel"]):
            raise SystemExit("nonzero preview velocity")
        if any(len(m.data) != 4 or any(m.data) for _, m in snapshot["/preview/rf1/wheel_target_ms"]):
            raise SystemExit("bad wheel preview")
    for name, width in [("/rf1/vel", 8), ("/rf1/pwm", 4)]:
        if any(len(m.data) != width or any(m.data) for _, m in snapshot[name]):
            raise SystemExit("nonzero or malformed: " + name)
    for _, m in snapshot["/odom"]:
        t, p = m.twist.twist, m.pose.pose
        if (m.header.frame_id != "odom" or m.child_frame_id != "base_link" or
                any([t.linear.x, t.linear.y, t.angular.z, p.position.x, p.position.y, p.orientation.z])):
            raise SystemExit("odometry not stationary")
    stamp = snapshot["/odom"][-1][1].header.stamp
    frames = [("odom", "base_link"), ("base_link", "laser")]
    if not odom_only:
        scan = snapshot["/scan"][-1][1]
        valid = [r for r in scan.ranges if math.isfinite(r) and scan.range_min <= r <= scan.range_max]
        print("laser", len(valid), "valid of", len(scan.ranges))
        if scan.header.frame_id != "laser" or len(valid) < 10:
            raise SystemExit("bad scan")
        stamp = scan.header.stamp
        frames.extend([("map", "odom"), ("map", "laser")])
    for parent, child in frames:
        tf = buf.lookup_transform(parent, child, stamp, rospy.Duration(2))
        xyz = tf.transform.translation
        print(parent, child, "at message stamp:", xyz.x, xyz.y, xyz.z)
    if rover:
        grid = rospy.wait_for_message("/map", OccupancyGrid, timeout=4)
        if not grid.info.width or not grid.info.height or 0 not in grid.data or 100 not in grid.data:
            raise SystemExit("empty or invalid map")
        print("map:", grid.info.width, grid.info.height)
        if rover == "nav":
            layers = [rospy.wait_for_message("/move_base/" + scope + "_costmap/costmap",
                                             OccupancyGrid, timeout=4)
                      for scope in ("global", "local")]
            if [g.header.frame_id for g in layers] != ["map", "odom"] or not all(g.data for g in layers):
                raise SystemExit("bad costmaps")
            check_plan(rospy, layers[0])
    pub, sub, _ = rospy.get_master().getSystemState()[2]
    if rover:
        expected = {"/rf1/vel": "/rf1_rx_only", "/rf1/pwm": "/rf1_rx_only",
                    "/map": "/map_server" if rover == "nav" else "/slam_gmapping_lsm",
                    "/preview/cmd_vel": "/cmd_vel_safety_gate",
                    "/preview/rf1/wheel_target_ms": "/cmdvel_to_rf1"}
        if rover == "nav":
            expected["/preview/cmd_vel_nav"] = "/move_base"
        for topic, node in expected.items():
            if dict(pub).get(topic) != [node]:
                raise SystemExit("missing or duplicate publisher: " + topic)
        if rviz and "/rviz" not in dict(sub).get("/map", []):
            raise SystemExit("RViz missing map")
    for name, nodes in pub + sub:
        if name in ("/cmd_vel", "/cmd_vel_nav", "/rf1/wheel_target_ms"):
            raise SystemExit("unexpected control topic: " + name)
    if rviz:
        for name in ["/tf", "/tf_static"] + ([] if odom_only else ["/scan"]):
            if "/rviz" not in dict(sub).get(name, []):
                raise SystemExit("rviz not subscribed to " + name)
    print("PASS", rover or ("odom-only" if odom_only else "full"), "stationary data and TF; no live motion topics")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--ports", action="store_true")
    parser.add_argument("--rviz", action="store_true")
    parser.add_argument("--odom-only", action="store_true")
    parser.add_argument("--rover", choices=["nav", "mapping"])
    args = parser.parse_args()
    if args.rover and (args.ports or args.odom_only):
        parser.error("--rover requires the full live session")
    if args.ports:
        check_ports(args.odom_only)
    else:
        check_live(args.rviz, args.odom_only, args.rover)
