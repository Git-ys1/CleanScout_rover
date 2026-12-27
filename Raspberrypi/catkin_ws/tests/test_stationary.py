import importlib.util
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET

WS = Path(__file__).resolve().parents[1]
LAUNCH = WS / "src/clbrobot_project/clbrobot/launch"
RX = WS / "src/csrpi_base_bridge/scripts/rf1_rx_only.py"
SPEC = importlib.util.spec_from_file_location("rf1_rx_only", RX)
rx = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(rx)


class Stationary(unittest.TestCase):
    def test_protocol(self):
        self.assertEqual(rx.parse_line(b"VEL,1,2,3,4,0,0,0,0\r")[1][:4], [1,2,3,4])
        self.assertEqual(rx.parse_line(b"PWM,0,0,0,0"), (b"PWM", [0]*4))
        for line in (b"VEL,0", b"VEL,nan,0,0,0,0,0,0,0", b"PWM,0,x,1,1", b"W,1,2,3,4", b"\xffVEL,0,0,0,0,0,0,0,0"):
            self.assertIsNone(rx.parse_line(line))

    def test_read_only(self):
        code = RX.read_text(encoding="utf8")
        self.assertIn('os.open("/dev/clbbase", os.O_RDONLY', code)
        self.assertIn("TIOCEXCL", code)
        self.assertNotRegex(code, r"\.write\(|O_RDWR|O_WRONLY|Subscriber|/dev/ttyUSB")
        types = set()
        def walk(file):
            root = ET.parse(file).getroot()
            types.update(node.get("type") for node in root.iter("node"))
            for inc in root.iter("include"):
                prefix = "$(find clbrobot)/launch/"
                self.assertTrue(inc.get("file").startswith(prefix))
                walk(LAUNCH / inc.get("file")[len(prefix):])
        walk(LAUNCH / "cleanscout_stationary.launch")
        self.assertEqual(types, {"rf1_rx_only.py", "rf1_vel_to_odom.py", "robot_state_publisher",
                                 "map_server", "amcl", "rviz", "rplidarNode", "static_transform_publisher"})

    def test_no_numbered_fallback(self):
        for path in (WS / "src/rplidar_ros/launch").glob("*.launch"):
            root = ET.parse(path).getroot()
            for port in root.iter("param"):
                if port.get("name") == "serial_port":
                    self.assertEqual(port.get("value"), "$(arg serial_port)")
                    self.assertEqual(root.find("arg[@name='serial_port']").get("default"), "/dev/clblidar")
        for path in LAUNCH.rglob("bringup_rf1*.launch"):
            args = {a.get("name"): a.get("default") for a in ET.parse(path).iter("arg")}
            if "rf1_port" in args:
                self.assertEqual(args["rf1_port"], "/dev/clbbase")
                self.assertEqual(args["rf1_fallback_port"], "")
        rules = (WS / "udev/99-cleanscout-serial.rules").read_text()
        for alias in ["clblidar", "clbbase", "clbarm"]:
            self.assertEqual(rules.count('SYMLINK+="' + alias + '"'), 1)
