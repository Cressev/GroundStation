#!/usr/bin/env python3
"""Reuse the existing monocular TCP protocol without launching any actuator."""
import importlib.util
from pathlib import Path
import rospy
import cv2


def main():
    """Load the checked-in camera implementation from the adjacent legacy overlay."""
    rospy.init_node('single_camera_stream')
    source = Path(__file__).resolve().parents[2] / 'fish_control/scripts/camera_stream_server.py'
    spec = importlib.util.spec_from_file_location('legacy_camera_stream', source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    class V4L2Server(module.CameraStreamServer):
        """Use the Linux V4L2 backend explicitly, avoiding broken default GStreamer."""

        def init_camera(self):
            """Require actual MJPG dimensions/FPS before announcing camera readiness."""
            self.camera = cv2.VideoCapture(self.camera_index, cv2.CAP_V4L2)
            self.camera.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
            self.camera.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
            self.camera.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
            self.camera.set(cv2.CAP_PROP_FPS, self.fps)
            actual = tuple(self.camera.get(key) for key in
                           (cv2.CAP_PROP_FRAME_WIDTH, cv2.CAP_PROP_FRAME_HEIGHT, cv2.CAP_PROP_FPS))
            ok, frame = self.camera.read()
            rospy.loginfo('V4L2 camera actual width/height/fps=%s; first_frame=%s', actual, ok)
            if not ok or actual[:2] != (self.width, self.height) or actual[2] <= 0:
                rospy.logerr('Camera configuration/readback failed; not claiming ready')
                self.camera.release()
                return False
            return True

    server = V4L2Server(
        port=9998, camera_index=0, width=rospy.get_param('~width', 1280),
        height=rospy.get_param('~height', 960), fps=rospy.get_param('~fps', 30),
        stream_width=640, stream_height=480,
        stream_fps=rospy.get_param('~stream_fps', 15), quality=80,
        record_dir=str(Path.home() / 'groundstation_data/onboard_camera_videos'))
    rospy.on_shutdown(server.stop)
    server.start()
    raise SystemExit(1)  # Allow roslaunch respawn after camera/open failure.


if __name__ == '__main__':
    main()
