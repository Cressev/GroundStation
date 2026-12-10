# 单目安全服务启动文件

`groundstation.launch`：启动`single_status_server.py`（9999只读连接）及`single_camera_stream.py`（9998相机）。采集1280×960@30，预览640×480@15，参数直接在launch修改。没有任何串口驱动，不启动旧`overall.launch`。用包内`ref/start_server.sh`启动，安装及开机验证见[包说明](../README.md)。
