cmake_minimum_required(VERSION 3.0.2)
project(csrpi_base_bridge)

find_package(catkin REQUIRED COMPONENTS
  geometry_msgs
  nav_msgs
  rospy
  sensor_msgs
  std_msgs
  tf2_ros
)

catkin_package()

if(CATKIN_ENABLE_TESTING)
  catkin_add_nosetests(test/test_rover_pose.py)
  catkin_add_nosetests(test/test_drive_guard.py)
  catkin_add_nosetests(test/test_cmd_vel_safety_gate.py)
  catkin_add_nosetests(test/test_rf1_serial_bridge.py)
endif()

catkin_install_python(PROGRAMS
  scripts/wheel_bridge.py
  scripts/cmdvel_to_wheels.py
  scripts/enc_to_raw_vel.py
  scripts/rf1_serial_bridge.py
  scripts/rf1_rx_only.py
  scripts/cmdvel_to_rf1.py
  scripts/cmd_vel_safety_gate.py
  scripts/drive_guard.py
  scripts/rover_pose.py
  scripts/rf1_vel_to_odom.py
  scripts/rf1_turn_calibrator.py
  scripts/scan_contract_stub.py
  DESTINATION ${CATKIN_PACKAGE_BIN_DESTINATION}
)
