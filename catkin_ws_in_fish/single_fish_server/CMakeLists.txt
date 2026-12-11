cmake_minimum_required(VERSION 3.0.2)
project(single_fish_server)
find_package(catkin REQUIRED)
catkin_package()
catkin_install_python(PROGRAMS scripts/single_status_server.py scripts/single_camera_stream.py scripts/single_control.py scripts/network_status.py
  DESTINATION ${CATKIN_PACKAGE_BIN_DESTINATION})
install(DIRECTORY launch DESTINATION ${CATKIN_PACKAGE_SHARE_DESTINATION})
