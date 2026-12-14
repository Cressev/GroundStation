#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gs_bridge_node.py — 地面站控制桥（双尾鱼 pico 端）。

与老版单尾鱼 socket_server.py 的地面站协议保持一致：
  地面站 -> 板上 (TCP 9999, 每行一个 JSON):
    {"type": "control", "tail_frequency": Hz, "tail_amplitude": rad,
     "tail_offset": rad, "pec_angle": us, "timestamp": ...}
    {"type": "stop"}
    {"type": "ping"}   心跳：地面站每 ≤0.5s 发一次；超过 heartbeat_timeout
                       (默认2s) 控制连接没有有效心跳或控制消息 = 断链
  板上 -> 地面站:
    {"type": "state", ...}  周期性状态回推（当前为回执计数/最后命令）

断链兜底（2026-10-11 新增，配 STM32 固件 H 帧门闩）：无客户端、或客户端
心跳静默超过 heartbeat_timeout 时，以 1Hz 发布 enabled=False 停止帧
（胸鳍 NaN，串口桥跳过 P 帧），直到链路恢复。

处理方式：把地面站命令翻译成 fish_interfaces/ActuatorCommand 发布到
/fish/control/actuator_command，由既有的串口桥节点转成 ASCII 帧发给
STM32 驱动板（双尾 Hopf + 胸鳍脉宽直写固件）。

控制量语义（与老地面站一致，双尾固件两关节共用）：
  tail_frequency  摆动频率 Hz（固件 >8 拒收）
  tail_amplitude  摆动幅值 rad（固件 >1 拒收；安全限幅见 CONTROL_LIMITS）
  tail_offset     摆动偏置 rad（转向量，固件限 |bias|<=10）
  pec_angle       胸鳍脉宽 us（500-2500，1500=中位）
"""

import json
import math
import socket
import threading
import time
import uuid
from gs_bridge.depth_control import BoardDepthControl
from gs_bridge.feedback_sender import ClientSender
from gs_bridge.network_status import NetworkLinkMonitor

import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, qos_profile_sensor_data
from rclpy.serialization import serialize_message, deserialize_message
from sensor_msgs.msg import Imu as ImuMsg

from fish_interfaces.msg import ActuatorCommand, Depth as DepthMsg

# 与 Qt 地面站 config.py 一致的安全限幅
CONTROL_LIMITS = {
    "tail_frequency": (0.0, 4.0),
    "tail_amplitude": (0.0, 0.6),
    "tail_offset": (-1.0, 1.0),
    "tail_phase_diff": (-6.282, 6.282),
    "pec_angle": (500.0, 2500.0),
}


def clamp(value, bounds):
    """把 value 钳位到 bounds=(min, max) 区间内。"""
    lo, hi = bounds
    return max(lo, min(hi, float(value)))


def verify_actuator_interface():
    """在创建节点和TCP监听前检查生成字段、默认值及原生CDR类型支持。"""
    try:
        command = ActuatorCommand()
        required = ('header', 'tail_frequency', 'tail_amplitude', 'tail_bias',
                    'tail_phase_diff', 'tail_kappa', 'pectoral_pwm', 'enabled')
        missing = [name for name in required if not hasattr(command, name)]
        if missing:
            raise ValueError('missing fields: ' + ', '.join(missing))
        if command.tail_kappa != 0.5:
            raise ValueError('tail_kappa default must be 0.5')
        command.tail_kappa = 0.375
        restored = deserialize_message(serialize_message(command), ActuatorCommand)
        if restored.tail_kappa != 0.375:
            raise ValueError('tail_kappa CDR roundtrip mismatch')
    except Exception as exc:
        raise RuntimeError(
            'fish_interfaces/ActuatorCommand incompatible: '
            'rebuild fish_interfaces, fish_control_ros2 and gs_bridge, '
            'then source the rebuilt install/setup.bash and restart; ' + str(exc)) from exc


class GroundStationBridgeNode(Node):
    """地面站 TCP 控制桥节点。

    监听 TCP 端口（默认 9999），把地面站 JSON 控制命令翻译为
    ActuatorCommand 并发布；同时以 2Hz 向客户端回推状态 JSON。
    """

    def __init__(self):
        """声明参数、创建发布器并启动 TCP 服务线程。"""
        verify_actuator_interface()
        super().__init__("gs_bridge")
        self.declare_parameter("server_port", 9999)
        self.declare_parameter("command_topic", "/fish/control/actuator_command")

        qos = QoSProfile(depth=10)
        command_topic = str(self.get_parameter("command_topic").value)
        self.command_pub = self.create_publisher(ActuatorCommand, command_topic, qos)

        self.server_port = int(self.get_parameter("server_port").value)
        self._tcp_clients = []
        self._tcp_clients_lock = threading.Lock()
        self._closing = threading.Event()
        self._control_peer = None
        self._sensor_epoch = uuid.uuid4().hex
        self._control_session = uuid.uuid4().hex
        self._control_epoch = 0
        self._emergency_latched = False
        self._sensor_sequences = {'depth': 0, 'imu': 0}
        self._depth_lock = threading.RLock()
        self._depth_control = BoardDepthControl()
        self._last_depth_tick = 0.
        self._heading_input = dict(tail_frequency=0., tail_amplitude=0., tail_offset=0., pec_angle=1500.)
        self._ack_counter = 0
        self._last_command = None
        self._network_monitor = NetworkLinkMonitor()

        # 断链兜底：心跳静默超时判定 + 无客户端/静默时以 1Hz 发布停止帧
        self.declare_parameter("heartbeat_timeout", 2.0)
        self._heartbeat_timeout = float(
            self.get_parameter("heartbeat_timeout").value)
        self._last_rx_mono = float('-inf')
        self._link_ok = False
        self.create_timer(1.0, self._watchdog_tick)

        # 深度传感器订阅与缓存（10Hz 推送到地面站）
        # QoS 必须用 sensor_data(BEST_EFFORT) 与 wf5803 发布端匹配，否则消息全丢
        self._depth_cache = None
        self.create_subscription(
            DepthMsg, "/fish/sensors/depth", self._on_depth,
            qos_profile_sensor_data)
        self.create_timer(0.1, self._push_depth)

        # IMU 发布端使用 BEST_EFFORT；订阅端必须匹配 sensor_data QoS，
        # 否则 DDS 会拒绝连接，地面站 state 中永远没有姿态角。
        self._imu_cache = None
        self.create_subscription(
            ImuMsg, "/IMU_data", self._on_imu, qos_profile_sensor_data)
        self.create_timer(0.05, self._push_imu)
        self._depth_timer = self.create_timer(0.1, self._depth_control_tick)

        self._server_thread = threading.Thread(
            target=self._serve, daemon=True, name="gs-bridge-tcp")
        self._server_thread.start()

        self.state_timer = self.create_timer(0.5, self._push_state)
        self.get_logger().info(
            f"gs_bridge 启动: TCP:{self.server_port} -> {command_topic}")

    # ---------- TCP 服务 ----------

    def _serve(self):
        """TCP 主循环：接受地面站连接并为每条连接起处理线程。"""
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("0.0.0.0", self.server_port))
        server.listen(4)
        server.settimeout(1.0)
        self.get_logger().info(f"TCP 服务监听 {self.server_port}")
        while not self._closing.is_set():
            try:
                conn, addr = server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            conn.settimeout(1.0)
            sender = ClientSender(conn)
            thread = threading.Thread(
                target=self._serve_client, args=(conn, sender), daemon=True)
            with self._tcp_clients_lock:
                if self._closing.is_set() or len(self._tcp_clients) >= 16:
                    conn.close()
                    continue
                self._tcp_clients.append((conn, sender))
            self.get_logger().info(f"地面站已连接: {addr}")
            sender.start()
            thread.start()
        server.close()

    def _serve_client(self, conn, sender=None):
        """按行收命令；处理异常锁存停控，始终移除并关闭连接，不重放余下缓存。"""
        try:
            buf = b""
            while sender is None or not sender.closed:
                try:
                    data = conn.recv(4096)
                    if not data:
                        break
                except socket.timeout:
                    continue
                except OSError:
                    break
                buf += data
                while b"\n" in buf:
                    if sender is not None and sender.closed:
                        return
                    line, buf = buf.split(b"\n", 1)
                    line = line.decode("utf-8", "ignore").strip()
                    if line:
                        self._handle_json(line, conn)
        except Exception as exc:
            self.get_logger().error(
                f'控制连接处理失败，关闭连接并锁存停止: {type(exc).__name__}: {exc}')
            try:
                self._set_emergency_stop()
            except Exception as stop_exc:
                self.get_logger().error(f'异常停控发布失败: {stop_exc}')
        finally:
            if sender is not None:
                sender.close()
            try:
                conn.close()
            except OSError:
                pass
            with self._tcp_clients_lock:
                self._tcp_clients = [(c, a) for c, a in self._tcp_clients if c is not conn]
                no_clients = not self._tcp_clients
            with self._depth_lock:
                lost_owner = getattr(self, '_control_peer', None) is conn
                if lost_owner or (no_clients and getattr(self, '_control_peer', None) is None):
                    self._control_peer = None
                    self._last_rx_mono = float('-inf')
                    self._depth_control.stop()
                    self._heading_input = dict(tail_frequency=0., tail_amplitude=0., tail_offset=0., pec_angle=1500.)
                    if lost_owner and not self._closing.is_set():
                        self._publish_failsafe_stop()

    def _handle_json(self, line, conn):
        """解析并执行一条地面站 JSON 命令。"""
        try:
            message = json.loads(line)
        except ValueError:
            self.get_logger().warn(f"非法 JSON: {line[:80]}")
            return
        if not isinstance(message, dict):
            return
        msg_type = message.get("type", "")
        if conn is not None and msg_type in ('ping', 'control', 'control_arm'):
            with self._depth_lock:
                if msg_type in ('control', 'control_arm'):
                    self._control_peer = conn
                if self._control_peer is conn or (self._control_peer is None and msg_type == 'ping'):
                    self._last_rx_mono = time.monotonic()
        if msg_type == "control":
            self._publish_control(message)
        elif msg_type == 'emergency_stop':
            self._set_emergency_stop()
        elif msg_type == 'control_arm':
            self._arm_control()
        elif msg_type == 'depth_control':
            self._handle_depth_control(message, conn)
        elif msg_type == "stop":
            self._publish_control({
                "tail_frequency": 0.0, "tail_amplitude": 0.0,
                "tail_offset": message.get("tail_offset", 0.0),
                "pec_angle": message.get("pec_angle", 1500.0),
            }, enabled=False)
        elif msg_type == "get_state":
            self._send_state(conn)
        elif msg_type == "ping":
            pass  # 仅完整心跳更新存活时间，无需应答
        else:
            self.get_logger().warn(f"未知命令类型: {msg_type}")

    def _handle_depth_control(self, message, conn):
        """Accept board-local PID configuration/start/stop; reply with authoritative state."""
        with self._depth_lock:
            try:
                action = message.get('action')
                if self._emergency_latched and action in ('start', 'configure'):
                    raise ValueError('emergency stop is latched; explicit rearm required')
                if self._depth_control.enabled and message.get('session_id') != self._depth_control.session_id:
                    raise ValueError('stale depth session')
                if action in ('start', 'configure'):
                    if self._depth_control.enabled and message['mode'] != self._depth_control.mode:
                        raise ValueError('stop depth before switching mode')
                    if action == 'configure' and self._depth_control.enabled and message.get('session_id') != self._depth_control.session_id:
                        raise ValueError('stale depth session')
                    repeated_start = (action == 'start' and self._depth_control.enabled and
                                      message['params'] == self._depth_control.params)
                    if not repeated_start:
                        self._depth_control.configure(message['mode'], message['params'])
                    self._depth_control.session_id = message.get('session_id')
                    self._depth_timer.timer_period_ns = int(self._depth_control.params['period_ms'] * 1000000)
                    self._depth_timer.reset()
                    if action == 'start':
                        self._depth_control.start()
                        if conn is not None:
                            self._control_peer = conn
                            self._last_rx_mono = time.monotonic()
                elif action == 'stop':
                    self._depth_control.stop()
                else:
                    raise ValueError('unknown depth action')
                response = self._depth_control.snapshot()
                response['ok'] = True
            except (KeyError, ValueError, TypeError, OverflowError) as exc:
                response = self._depth_control.snapshot()
                response.update(ok=False, error=str(exc))
            response['request_id'] = message.get('request_id')
        self._send_feedback(response, conn)

    def _depth_control_tick(self):
        """Run PID on Pico at the configured period; never wait for desktop feedback."""
        with self._depth_lock:
            controller = self._depth_control
            if not controller.enabled:
                return
            if time.monotonic() - self._last_rx_mono > self._heartbeat_timeout:
                controller.stop()
                return
            now = time.monotonic()
            self._last_depth_tick = now
            controller.tick()
            self._publish_control(self._heading_input, from_depth=True)
            self._send_feedback(controller.snapshot())

    def _publish_control(self, message, enabled=True, from_depth=False):
        """Serialize actuator ownership: heading input cannot override board PID pectoral PWM."""
        try:
            kappa = float(message.get('tail_kappa', 0.5))
            if not math.isfinite(kappa) or not 0.1 <= kappa <= 0.9:
                raise ValueError('tail_kappa must be finite and within [0.1, 0.9]')
        except (TypeError, ValueError) as exc:
            self.get_logger().warn(f'拒绝非法去程占比: {exc}')
            return
        message = dict(message, tail_kappa=kappa)
        with self._depth_lock:
            if self._emergency_latched:
                return
            if not enabled:
                self._depth_control.stop()
            if not from_depth:
                self._heading_input = dict(message)
            self._publish_control_locked(message, enabled)

    def _publish_control_locked(self, message, enabled=True):
        """把控制 JSON 钳位后翻译成 ActuatorCommand 并发布。"""
        command = ActuatorCommand()
        command.header.stamp = self.get_clock().now().to_msg()
        command.header.frame_id = self._control_marker('cmd')
        command.tail_frequency = clamp(
            message.get("tail_frequency", 0.0), CONTROL_LIMITS["tail_frequency"])
        command.tail_amplitude = clamp(
            message.get("tail_amplitude", 0.0), CONTROL_LIMITS["tail_amplitude"])
        command.tail_bias = clamp(
            message.get("tail_offset", 0.0), CONTROL_LIMITS["tail_offset"])
        command.tail_kappa = float(message.get('tail_kappa', 0.5))
        # 相位差：缺省/NaN -> NaN（串口桥不发 F 帧，保持固件当前相位）；
        # 数字则钳位透传。地面站键盘默认 1.57 rad（=历史硬编码值）
        raw_phase = message.get("tail_phase_diff", 1.57)
        command.tail_phase_diff = (
            float("nan") if raw_phase is None or math.isnan(float(raw_phase))
            else clamp(float(raw_phase), CONTROL_LIMITS["tail_phase_diff"]))
        command.pectoral_pwm = clamp(
            self._depth_control.output if self._depth_control.enabled else
            self._depth_control.output if message.get('pectoral_owner') in ('pico_depth', 'pico_hold') else
            message.get("pec_angle", 1500.0), CONTROL_LIMITS["pec_angle"])
        command.enabled = bool(enabled)
        self.command_pub.publish(command)
        self._last_command = {
            "tail_frequency": round(command.tail_frequency, 3),
            "tail_amplitude": round(command.tail_amplitude, 3),
            "tail_bias": round(command.tail_bias, 3),
            "tail_kappa": round(command.tail_kappa, 3),
            "tail_phase_diff": round(command.tail_phase_diff, 3) if math.isfinite(command.tail_phase_diff) else None,
            "pectoral_pwm": round(command.pectoral_pwm, 1),
            "enabled": command.enabled,
        }
        self._ack_counter += 1

    def _control_marker(self, action, epoch=None):
        """用现有消息头传递桥会话/代数，隔离紧停前滞留的旧指令。"""
        epoch = self._control_epoch if epoch is None else epoch
        return f'fishctl-v1:{self._control_session}:{epoch}:{action}'

    def _set_emergency_stop(self):
        """撤销定深并发布带锁存标记的停尾帧，不改当前胸鳍。"""
        with self._depth_lock:
            self._emergency_latched = True
            self._control_epoch += 1
            self._depth_control.stop()
            self._heading_input = dict(tail_frequency=0., tail_amplitude=0., tail_offset=0., pec_angle=1500.)
            command = ActuatorCommand()
            command.header.stamp = self.get_clock().now().to_msg()
            command.header.frame_id = self._control_marker('estop')
            command.enabled = False
            command.pectoral_pwm = float('nan')
            self.command_pub.publish(command)

    def _arm_control(self):
        """仅在用户重新启动控制时推进代数，恢复接收新的控制命令。"""
        with self._depth_lock:
            epoch = self._control_epoch + 1
            command = ActuatorCommand()
            command.header.stamp = self.get_clock().now().to_msg()
            command.header.frame_id = self._control_marker('arm', epoch)
            command.enabled = False
            command.pectoral_pwm = float('nan')
            self.command_pub.publish(command)
            self._control_epoch = epoch
            self._emergency_latched = False

    def _watchdog_tick(self):
        """断链兜底看门狗（1Hz）：无客户端或心跳静默超时则以 1Hz 发布停止帧。

        链路正常 = 有客户端且距最近一次收到数据不超过 heartbeat_timeout 秒；
        否则视为断链，周期发布 enabled=False 停止帧（胸鳍 NaN，串口桥跳过
        P 帧），直到链路恢复。状态切换打一条日志，避免刷屏。
        """
        with self._tcp_clients_lock:
            has_client = len(self._tcp_clients) > 0
        silent = (time.monotonic() - self._last_rx_mono) > self._heartbeat_timeout
        link_ok = has_client and not silent
        if link_ok != self._link_ok:
            self._link_ok = link_ok
            if link_ok:
                self.get_logger().info("地面站链路恢复，退出断链兜底")
            else:
                reason = "无客户端" if not has_client else "心跳静默超时"
                self.get_logger().warn(
                    f"地面站链路断开({reason})：以 1Hz 发布兜底停止帧")
        if not link_ok:
            with self._depth_lock:
                self._depth_control.stop()
                self._heading_input = dict(tail_frequency=0., tail_amplitude=0., tail_offset=0., pec_angle=1500.)
            self._publish_failsafe_stop()

    def _publish_failsafe_stop(self):
        """断链兜底停止：enabled=False + 胸鳍 NaN（串口桥跳过 P 帧，尊重胸鳍禁令）。"""
        with self._depth_lock:
            command = ActuatorCommand()
            command.header.stamp = self.get_clock().now().to_msg()
            command.header.frame_id = self._control_marker('cmd')
            command.enabled = False
            command.pectoral_pwm = float("nan")
            self.command_pub.publish(command)

    def _on_imu(self, msg):
        """Validate/normalize quaternion and cache identified radians for 20Hz feedback."""
        q = msg.orientation
        values = (q.x, q.y, q.z, q.w)
        norm = math.sqrt(sum(value * value for value in values))
        if not math.isfinite(norm) or norm < 1e-9 or msg.orientation_covariance[0] < 0:
            self._imu_cache = None
            return
        x, y, z, w = (value / norm for value in values)
        roll = math.atan2(2.0 * (w * x + y * z), 1.0 - 2.0 * (x * x + y * y))
        sinp = 2.0 * (w * y - z * x)
        pitch = math.copysign(math.pi / 2, sinp) if abs(sinp) >= 1 \
            else math.asin(sinp)
        yaw = math.atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z))
        self._imu_cache = {"roll": round(roll, 4), "pitch": round(pitch, 4),
                           "yaw": round(yaw, 4), **self._sample_stamp('imu', msg)}
        with self._depth_lock:
            self._depth_control.update('pitch', math.degrees(pitch), self._imu_cache['sample_id'], self._imu_cache['_received_at'])

    def _sample_stamp(self, name, msg):
        """Assign identity only on sensor callbacks; repeated sends retain the same sample."""
        stamp = msg.header.stamp
        source_time = float(stamp.sec) + float(stamp.nanosec) * 1e-9
        previous = self._depth_cache if name == 'depth' else self._imu_cache
        if previous and source_time > 0 and previous['sample_timestamp'] == source_time:
            return {key: previous[key] for key in ('sample_id', 'sample_timestamp', '_received_at')}
        self._sensor_sequences[name] += 1
        return dict(sample_id=f'{self._sensor_epoch}:{name}:{self._sensor_sequences[name]}',
                    sample_timestamp=source_time, _received_at=time.monotonic())

    def _feedback_payload(self, cache):
        """Expose sample age without assuming the desktop and board wall clocks agree."""
        if cache is None:
            return None
        payload = {key: value for key, value in cache.items() if not key.startswith('_')}
        payload['age_s'] = max(0., time.monotonic() - cache['_received_at'])
        return payload

    def _send_feedback(self, payload, conn=None):
        """只入队；慢客户端的网络写不得占用ROS回调或其他连接的锁。"""
        with self._tcp_clients_lock:
            clients = list(self._tcp_clients)
        for client, sender in clients:
            if conn is not None and client is not conn:
                continue
            outgoing = payload
            if payload.get('type') == 'state':
                try:
                    outgoing = dict(payload, network=self._network_monitor.snapshot(client.getsockname()[0]))
                except OSError:
                    continue
            sender.offer(None if conn is not None else payload['type'], outgoing)

    def _push_imu(self):
        """Send current IMU at 20Hz; stale cached values keep their source ID and age."""
        payload = self._feedback_payload(self._imu_cache)
        if payload is not None:
            self._send_feedback(dict(type='imu', **payload))

    def _on_depth(self, msg):
        """深度传感器数据回调：缓存最新一帧（NaN 字段转 None）。"""
        values = {key: float(getattr(msg, key)) for key in
                  ('raw_1', 'filtered_1', 'raw_2', 'filtered_2', 'fused')}
        identity = self._sample_stamp('depth', msg)
        self._depth_cache = {key: value if math.isfinite(value) else None for key, value in values.items()}
        self._depth_cache.update(identity)
        with self._depth_lock:
            self._depth_control.update('depth', self._depth_cache['fused'], identity['sample_id'], identity['_received_at'])

    def _push_depth(self):
        """以 10Hz 向所有 TCP 客户端推送深度 JSON。"""
        if self._depth_cache is None:
            return
        payload = {"type": "depth", **self._feedback_payload(self._depth_cache),
                   "timestamp": time.time()}
        self._send_feedback(payload)

    def _read_telemetry(self):
        """采样控制板遥测：CPU 占用/SoC 温度/内存/大核频率。读失败的字段为 None。"""
        t = {"cpu_percent": None, "soc_temp_c": None,
             "mem_used_mb": None, "mem_total_mb": None, "cpu_freq_mhz": None}
        try:
            with open("/proc/stat") as f:
                parts = [int(x) for x in f.readline().split()[1:]]
            now = time.monotonic()
            prev = getattr(self, "_stat_prev", None)
            self._stat_prev = (parts, now)
            if prev:
                p, _ = prev
                d = [b - a for a, b in zip(p, parts)]
                total = sum(d)
                if total > 0:
                    idle = d[3] + d[4]
                    t["cpu_percent"] = round((1 - idle / total) * 100, 1)
        except (OSError, ValueError, IndexError):
            pass
        try:
            with open("/sys/class/thermal/thermal_zone0/temp") as f:
                t["soc_temp_c"] = int(f.read()) / 1000
        except (OSError, ValueError):
            pass
        try:
            info = {}
            with open("/proc/meminfo") as f:
                for line in f:
                    k, v = line.split(":", 1)
                    if k in ("MemTotal", "MemAvailable"):
                        info[k] = int(v.strip().split()[0])
            total = info.get("MemTotal")
            if total:
                t["mem_total_mb"] = total // 1024
                avail = info.get("MemAvailable")
                if avail:
                    t["mem_used_mb"] = (total - avail) // 1024
        except (OSError, ValueError, IndexError):
            pass
        try:
            with open("/sys/devices/system/cpu/cpu4/cpufreq/scaling_cur_freq") as f:
                t["cpu_freq_mhz"] = int(f.read()) // 1000
        except (OSError, ValueError):
            pass
        return t

    def _push_state(self):
        """定时向所有客户端回推状态 JSON（2Hz，含控制板遥测）。"""
        with self._tcp_clients_lock:
            clients = list(self._tcp_clients)
        if not clients:
            return
        state = {
            "type": "state",
            "command_topic": self.command_pub.topic_name,
            "ack_count": self._ack_counter,
            "last_command": self._last_command,
            "telemetry": self._read_telemetry(),
            "imu": self._feedback_payload(self._imu_cache),
            "timestamp": time.time(),
            "depth_control": self._depth_control.snapshot(),
        }
        self._send_feedback(state)

    def _send_state(self, conn):
        """应答 get_state 命令：单发一次状态 JSON。"""
        state = {
            "type": "state",
            "command_topic": self.command_pub.topic_name,
            "ack_count": self._ack_counter,
            "last_command": self._last_command,
            "telemetry": self._read_telemetry(),
            "imu": self._feedback_payload(self._imu_cache),
            "timestamp": time.time(),
            "depth_control": self._depth_control.snapshot(),
        }
        self._send_feedback(state, conn)

    def destroy_node(self):
        """退出时停止接收新连接，唤醒各独立写线程并关闭采样器。"""
        self._closing.set()
        self._server_thread.join(timeout=1.2)
        with self._tcp_clients_lock:
            clients = list(self._tcp_clients)
        for _, sender in clients:
            sender.close()
        for _, sender in clients:
            sender.join(timeout=.2)
        self._network_monitor.close()
        return super().destroy_node()


def main(args=None):
    """节点入口：初始化 rclpy 并自旋，退出时清理上下文。"""
    rclpy.init(args=args)
    node = None
    try:
        node = GroundStationBridgeNode()
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        if node is not None:
            node.destroy_node()
        try:
            rclpy.try_shutdown()
        except Exception:
            pass  # 信号退出时 context 已被关闭


if __name__ == "__main__":
    main()
