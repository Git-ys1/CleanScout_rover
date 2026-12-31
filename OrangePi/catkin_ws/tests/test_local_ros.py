"""Offline contract tests; no ROS, network, hardware, temporary files or installs.

Shell dependencies and setup-file availability are mocked in memory. These tests
do not establish that Noetic packages are installed or that live navigation works.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import unittest
import xml.etree.ElementTree as ET

WS = Path(__file__).resolve().parents[1]
ROBOT = WS / 'src/clbrobot_project/clbrobot'
BASH = 'D:/Git/bin/bash.exe' if os.name == 'nt' else shutil.which('bash')


def read(name):
    return (WS / name).read_text(encoding='utf-8')


def shell(code, *args):
    return subprocess.run([BASH, '--noprofile', '--norc', '-c', code, 'test', *args],
                          cwd=WS, text=True, capture_output=True, timeout=10,
                          env={k: v for k, v in os.environ.items()
                               if k not in ('BASH_ENV', 'ENV', 'SHELLOPTS', 'BASHOPTS')})


class LocalROS(unittest.TestCase):
    def test_environment_cleanup_and_source_order(self):
        code = read('use_cleanscout_local.sh')
        # Only the setup-file existence check is mocked; execute cleanup itself.
        check = 'if [[ ! -f /opt/ros/noetic/setup.bash || ! -f "$workspace/devel/setup.bash" ]]; then'
        self.assertIn(check, code)
        code = code.replace(check, 'if false; then')
        fixture = r'''
export CMAKE_PREFIX_PATH=/old/overlay
export AMENT_PREFIX_PATH=/old/ros2
export COLCON_PREFIX_PATH=/old/colcon
export ROS_ROOT=/old/ros/share/ros ROS_PACKAGE_PATH=/old/source
export ROS_MASTER_URI=http://stale.invalid:11311 ROS_IP=stale.invalid
export ROS_HOSTNAME=stale.invalid ROS_IPV6=on ROS_DISTRO=melodic ROS_VERSION=2
export PATH="/old/overlay/bin:/opt/ros/melodic/bin:$PATH"
export PYTHONPATH=/old/overlay/lib:/old/ros2/lib:/old/colcon/lib:/opt/ros/melodic/lib:/keep/python
export LD_LIBRARY_PATH=/old/overlay/lib:/keep/lib
export PKG_CONFIG_PATH=/old/overlay/pkg:/keep/pkg
calls=0
source() {
  calls=$((calls + 1))
  if [[ $calls == 1 ]]; then
    [[ $1 == /opt/ros/noetic/setup.bash ]] || return 8
    [[ -z ${ROS_DISTRO+x} && -z ${CMAKE_PREFIX_PATH+x} ]] || return 9
    export ROS_DISTRO=noetic ROS_VERSION=1
  else
    [[ $1 == */devel/setup.bash ]] || return 10
  fi
}
'''
        assertions = r'''
[[ $calls == 2 && $ROS_DISTRO == noetic && $ROS_VERSION == 1 ]] || exit 11
[[ $ROS_MASTER_URI == http://127.0.0.1:11311 && $ROS_IP == 127.0.0.1 ]] || exit 12
[[ -z ${ROS_HOSTNAME+x} && -z ${ROS_IPV6+x} && -z ${AMENT_PREFIX_PATH+x} && -z ${COLCON_PREFIX_PATH+x} ]] || exit 13
[[ $PYTHONPATH == /keep/python && $LD_LIBRARY_PATH == /keep/lib && $PKG_CONFIG_PATH == /keep/pkg ]] || exit 14
[[ $PATH != *'/old/overlay'* && $PATH != *'/opt/ros/melodic'* ]] || exit 15
[[ $CLBBASE == mecanum && $CLBLIDAR == rplidar ]] || exit 16
'''
        result = shell(fixture + code + assertions)
        self.assertEqual(result.returncode, 0, result.stderr)
        failed = shell(fixture + code.replace('source /opt/ros/noetic/setup.bash || return 1',
                                             'false || return 1'))
        self.assertEqual(failed.returncode, 1)

    def test_missing_setup_fails_before_launch(self):
        code = read('use_cleanscout_local.sh')
        code = re.sub(r'if \[\[ ! -f /opt/ros/noetic/setup.bash .*?; then', 'if true; then', code)
        result = shell(code)
        self.assertEqual(result.returncode, 1)
        self.assertIn('build this workspace first', result.stderr)

    def test_entry_modes_rviz_and_lock(self):
        code = read('run_local_ros.sh')
        self.assertEqual(code.count('exec roslaunch '), 1)
        active = '\n'.join(line for line in code.splitlines() if not line.startswith('#'))
        self.assertNotRegex(active, r'rostopic|rosrun|wait_for|roscore|sleep|ssh|/dev/tty')
        lock = 'exec 9>"${XDG_RUNTIME_DIR:-/tmp}/cleanscout-local-${UID}.lock"'
        self.assertIn(lock, code)
        code = code.replace(lock, ': # lock descriptor mocked without filesystem writes')
        mocks = r'''
START_RVIZ=0
source() { return 0; }
flock() { [[ "$*" == '-n 9' ]] && return "${LOCK_RESULT:-0}"; }
exec() { printf '%s\n' "$@"; }
'''
        for mode in ('nav', 'mapping'):
            for rviz, expected in (('0', 'false'), ('1', 'true')):
                result = shell(mocks + '\nSTART_RVIZ=' + rviz + '\n' + code, mode)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines(),
                                 ['roslaunch', 'clbrobot', 'cleanscout_local.launch',
                                  'mode:=' + mode, 'start_rviz:=' + expected])
        result = shell(mocks + '\nunset START_RVIZ\n' + code, 'nav')
        self.assertIn('start_rviz:=false', result.stdout)
        for args in ((), ('invalid',), ('nav', 'mapping')):
            self.assertEqual(shell(code, *args).returncode, 2)
        self.assertEqual(shell('START_RVIZ=bad\n' + code, 'nav').returncode, 2)
        result = shell(mocks + '\nLOCK_RESULT=1\n' + code, 'mapping')
        self.assertEqual(result.returncode, 1)
        self.assertNotIn('roslaunch', result.stdout)

    def test_compatibility_wrappers_have_no_active_network_config(self):
        for role in ('pc', 'pi'):
            code = read('use_cleanscout_' + role + '.sh')
            active = [line for line in code.splitlines() if line.strip() and not line.startswith('#')]
            self.assertEqual(len(active), 1)
            self.assertIn('use_cleanscout_local.sh', active[0])
            self.assertIn('# export ROS_MASTER_URI=', code)
            self.assertIn('# source "${SCRIPT_DIR}/cleanscout_network.sh"', code)

    def test_rover_yaw_scale_only_overrides_live_navigation_feedback(self):
        root = ET.parse(ROBOT / 'launch/cleanscout_rover.launch').getroot()
        scales = [p for p in root.iter('param') if p.get('name').endswith('/k_m')]
        self.assertEqual(len(scales), 1)
        self.assertEqual(scales[0].get('name'), '/rf1_vel_to_odom/k_m')
        self.assertEqual(scales[0].get('if'), "$(eval arg('drive') and arg('mode') == 'nav')")
        self.assertEqual(scales[0].get('value'), '0.239')
        include = root.find("include[@file='$(find clbrobot)/launch/cleanscout_local.launch']")
        self.assertLess(list(root).index(include), list(root).index(scales[0]))

    def test_cold_start_global_inflation(self):
        root = ET.parse(ROBOT / 'launch/cleanscout_rover.launch').getroot()
        group = root.find("group[@ns='move_base/global_costmap']")
        self.assertEqual(group.get('if'), '$(arg reverse_live)')
        params = {p.get('name'): float(p.get('value')) for p in group.findall('param')}
        self.assertEqual(params['inflation_radius'], .60)
        self.assertEqual(params['cost_scaling_factor'], 4.5)

    def test_launch_graph_and_preserved_algorithms(self):
        root = ET.parse(ROBOT / 'launch/cleanscout_local.launch').getroot()
        groups = root.findall('group')
        self.assertEqual([g.get('if') for g in groups],
                         ["$(eval arg('mode') == 'nav')", "$(eval arg('mode') == 'mapping')"])
        nav, mapping = [g.find('include') for g in groups]
        arguments = lambda node: {a.get('name'): a.get('value') for a in node.findall('arg')}
        self.assertEqual(nav.get('file'), '$(find clbrobot)/launch/nav/navigation_406_rf1_teb.launch')
        self.assertEqual(arguments(nav)['cmd_vel_topic'], '$(arg cmd_in)')
        self.assertEqual(root.find("arg[@name='cmd_in']").get('default'), '/cmd_vel_nav')
        self.assertEqual(root.find("arg[@name='cmd_out']").get('default'), '/cmd_vel')
        self.assertEqual(arguments(nav)['odom_frame_id'], 'odom')
        self.assertEqual(arguments(nav)['odom_topic'], '/odom')
        self.assertEqual(mapping.get('file'), '$(find clbrobot)/launch/slam/slam_406_lsm.launch')
        self.assertEqual(arguments(mapping), {'start_lsm': 'false', 'scan_topic': '/scan',
                                              'odom_frame': 'odom', 'base_frame': 'base_link'})
        includes = root.findall('include')
        self.assertEqual(includes[0].get('file'), '$(find clbrobot)/launch/robot_state_publisher.launch')
        self.assertEqual(includes[1].get('file'), '$(find csrpi_base_bridge)/launch/cmd_vel_safety_gate.launch')
        self.assertEqual(root.find("arg[@name='guarded_reverse']").get('default'), 'false')
        self.assertEqual(arguments(includes[1]), {
            'input_topic': '$(arg cmd_in)', 'output_topic': '$(arg cmd_out)',
            'min_vx': "$(eval -0.10 if arg('guarded_reverse') and arg('cmd_out') == '/drive/limited' and arg('mode') == 'nav' else 0.0)"})
        odom = root.find("node[@type='rf1_vel_to_odom.py']")
        params = {p.get('name'): p.get('value') for p in odom.findall('param')}
        self.assertEqual(params, {'k_m': '0.342587', 'odom_frame': 'odom', 'base_frame': 'base_link',
                                 'publish_tf': 'true', 'vel_timeout_sec': '0.5', 'publish_rate_hz': '30'})
        self.assertEqual(root.find("arg[@name='start_rviz']").get('default'), 'false')
        self.assertEqual(root.find("node[@pkg='rviz']").get('if'), '$(arg start_rviz)')
        # Recursively constrain every node in the reused include graph. LSM is
        # present in the original graph, but disabled by the argument above.
        packages = {'clbrobot': ROBOT, 'csrpi_base_bridge': WS / 'src/csrpi_base_bridge'}
        allowed = {'rf1_vel_to_odom.py', 'cmd_vel_safety_gate.py', 'robot_state_publisher',
                   'rviz', 'map_server', 'amcl', 'move_base', 'slam_gmapping', 'laser_scan_matcher_odom_node'}
        def walk(tree):
            for node in tree.iter('node'):
                self.assertIn(node.get('type'), allowed)
            for include in tree.iter('include'):
                match = re.fullmatch(r'\$\(find ([^)]+)\)/(.*)', include.get('file'))
                self.assertIsNotNone(match)
                path = packages[match[1]] / match[2]
                self.assertTrue(path.is_file(), str(path))
                walk(ET.parse(path).getroot())
        walk(root)

    def test_map_images_are_local_and_metadata_preserved(self):
        for name, origin in (('406', '[-10.000000, -10.000000, 0.000000]'),
                             ('407-5.22-2120', '[-10.000000, -21.200000, 0.000000]')):
            values = dict(line.split(': ', 1) for line in
                          (ROBOT / ('maps/' + name + '.yaml')).read_text().splitlines() if line.strip())
            self.assertEqual(values, {'image': name + '.pgm', 'resolution': '0.050000',
                                      'origin': origin, 'negate': '0', 'occupied_thresh': '0.65',
                                      'free_thresh': '0.196'})
            self.assertTrue((ROBOT / 'maps' / values['image']).is_file())


if __name__ == '__main__':
    unittest.main(verbosity=2)
