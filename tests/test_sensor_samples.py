"""双目接收、绘图和导出不能把缓存变成新测量。"""
import csv
import json
import zipfile
import time
import os
from pathlib import Path
from unittest.mock import patch
from PyQt5.QtWidgets import QApplication

from communication.socket_client import SocketCommunication
from ui.sensor_samples import SensorSamples
from test_last_connection import windows
import numpy as np


def put(client, kind, n, age=0.):
    """模拟带标识的板端消息，值相同而标识不同也要保留。"""
    packet = dict(type=kind, sample_id=str(n), age_s=age)
    if kind == 'imu':
        packet.update(roll=.1, pitch=.2, yaw=.3)
    else:
        packet.update(raw_1=42., fused=41.)
    client._parse_sensor_data(json.dumps(packet))
    return packet


def test_distinct_samples_and_fallback(monkeypatch):
    """同包重发、state副本和超龄包均不增加计数。"""
    client = SocketCommunication()
    samples = SensorSamples()
    client.set_data_callback(samples.receive)
    clock = [10.]
    monkeypatch.setattr(time, 'monotonic', lambda: clock[0])
    for n in range(41):
        clock[0] = 10 + n*.05
        packet = put(client, 'imu', n)
        put(client, 'imu', n)
        client._parse_sensor_data(json.dumps(dict(type='state', imu=dict(packet, sample_id='copy'))))
        if not n % 2:
            put(client, 'depth', n)
    put(client, 'imu', 100, 2.)
    assert len(samples.drain()) == 62
    assert samples.rates() == (20., 10.)
    clock[0] += 1.2
    assert samples.rates() == (0., 0.)
    assert not samples.drain()
    client._parse_sensor_data(json.dumps(dict(type='state', imu=packet)))
    assert not samples.drain()
    put(client, 'imu', 105)
    assert len(samples.drain()) == 1


def test_gui_sparse_export_and_gap(windows, tmp_path, monkeypatch):
    """同一刷新周期的多个包都保留；不同步通道留空，超时后断开折线。"""
    make, _, _ = windows
    window = make('dual')
    view = window.visualization_widget
    client = SocketCommunication()
    client._connected = True
    window.communication = client
    window._fish_connection_state = 'connected'
    client.set_data_callback(window.sensor_samples.receive)
    clock = [time.monotonic()]
    monkeypatch.setattr(time, 'monotonic', lambda: clock[0])
    put(client, 'imu', 1)
    put(client, 'depth', 2)
    put(client, 'imu', 3)
    for _ in range(5):
        window._update_data()
    assert len(view.data_history['time']) == 3
    clock[0] += 4
    window._update_data()
    window._refresh_telemetry_label()
    assert '超时' in window.sensor_rate_label.text()
    put(client, 'imu', 4)
    window._update_data()
    view._update_plots()
    assert np.isnan(view.roll_curve.getData()[1]).sum() == 1
    path = tmp_path / 'feedback.csv'
    view.export_visible_time_series(path)
    with path.open(encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 4
    assert rows[0]['roll_rad'] and not rows[0]['depth_raw_1_cm']
    assert not rows[1]['roll_rad'] and rows[1]['depth_raw_1_cm']
    assert not any(row['depth_z_m'] for row in rows)
    book = tmp_path / 'feedback.xlsx'
    view.export_visible_time_series(book)
    with zipfile.ZipFile(book) as z:
        sheet = z.read('xl/worksheets/sheet1.xml')
        assert b'r="H2"' in sheet and b'r="H3"' not in sheet
    view.clear_data()
    window._update_data()
    assert not view.data_history['time']
    window._fish_connection_state = 'disconnected'
    window._apply_main_ui_state()
    assert not window.sensor_rate_label.text()


def test_sidebar_does_not_calibrate_or_record_repeats(windows):
    """侧栏第二条只读链路也只处理真实深度样本。"""
    panel = windows[0]('dual').depth_panel
    panel._calibrating = panel.recording = True
    for identity, age in [(1, 0.), (1, .1), (2, 2.), (3, 0.)]:
        panel._on_line(dict(type='depth', sample_id=identity, age_s=age, fused=42.))
    assert panel._calib_samples == [42., 42.]
    assert len(panel.records) == 2
    panel._expire_depth()
    assert '--' in panel.depth_big_label.text()
    panel._calibrating = panel.recording = False


def test_rate_bar_layout_and_new_connection(windows):
    """合成双目数据，验证真实窗口的频率提示与重连隔离。"""
    window = windows[0]('dual')
    window.setWindowTitle('离线验收（未连接机器鱼）')
    window.resize(1400, 900)
    window.show()
    window._fish_connection_state = 'connected'
    window._apply_main_ui_state()
    client = SocketCommunication()
    client._connected = True
    window.communication = client
    client.set_data_callback(window.sensor_samples.receive)
    now = time.monotonic()
    window.visualization_widget._start_mono = now-3.
    window._handle_board_state(client, dict(network=dict(kind='wifi', rssi_dbm=-57, age_s=0),
        telemetry=dict(cpu_percent=8, soc_temp_c=41.6, mem_used_mb=632, mem_total_mb=5699,
                       cpu_freq_mhz=408)), now)
    for index in range(41):
        with patch('time.monotonic', return_value=now-2+index*.05):
            put(client, 'imu', index)
            if index % 2 == 0:
                put(client, 'depth', index)
    window._update_data()
    window.visualization_widget._update_plots()
    window._refresh_telemetry_label()
    for _ in range(5):
        QApplication.processEvents()
    label = window.sensor_rate_label
    assert '20.0 Hz' in label.text() and '10.0 Hz' in label.text()
    assert label.isVisible() and label.width() >= label.sizeHint().width()
    assert window.network_label.width() >= window.network_label.sizeHint().width()
    output = os.environ.get('FISH_FEEDBACK_SCREENSHOT')
    if output:
        assert window.status_bar.grab().save(str(Path(output)))
    window.sensor_samples = SensorSamples()
    put(client, 'imu', 101)
    assert not window.sensor_samples.drain()
