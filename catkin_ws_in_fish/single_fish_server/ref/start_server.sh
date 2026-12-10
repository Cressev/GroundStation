#!/usr/bin/env bash
# Single instance, read-only groundstation service. Never starts actuator nodes.
set -e
TASK_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
mkdir -p "$HOME/groundstation_data/logs"
exec 9>"$HOME/groundstation_data/server.lock"
flock -n 9 || { echo 'Single fish server already running'; exit 0; }
source /opt/ros/noetic/setup.bash
if [ -f "$HOME/fishproject0303/devel/setup.bash" ]; then
  source "$HOME/fishproject0303/devel/setup.bash"
fi
export ROS_MASTER_URI=http://127.0.0.1:11311
export ROS_HOSTNAME=127.0.0.1
export ROS_PACKAGE_PATH="$TASK_ROOT:${ROS_PACKAGE_PATH:-}"
export ROS_LOG_DIR="$HOME/groundstation_data/logs/ros"
export PYTHONUNBUFFERED=1
exec /usr/bin/python3 "$TASK_ROOT/single_fish_server/ref/run_service.py"
