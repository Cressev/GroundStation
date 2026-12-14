"""仅运行同目录只读反馈探针，禁止拉起控制桥、舵机、IMU驱动或对外端口。"""
from pathlib import Path
from launch import LaunchDescription
from launch.actions import ExecuteProcess


def generate_launch_description():
    """使用启动者指定的PYTHONPATH加载待测控制桥源码。"""
    script = Path(__file__).with_name('verify_pico_feedback.py')
    return LaunchDescription([ExecuteProcess(
        cmd=['python3', '-B', str(script)], output='screen',
        additional_env={'ROS_LOCALHOST_ONLY': '1'})])
