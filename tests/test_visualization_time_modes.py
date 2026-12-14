#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""时间序列全局/滑动窗口模式的离线回归测试。"""

import csv
import os
import sys
import tempfile
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt5.QtWidgets import QApplication

from ui.visualization import DataVisualizationWidget


_APP = None


def ensure_app():
    """创建并持有唯一 QApplication。"""
    global _APP
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    _APP = app
    return app


def populate_history(widget, seconds):
    """直接填入从 0 到 seconds 的每秒测试点。"""
    for second in range(seconds + 1):
        widget.data_history["time"].append(float(second))
        for key in ("x", "y", "z", "roll", "pitch", "yaw"):
            widget.data_history[key].append(float(second))
        for key in ("d_raw1", "d_raw2", "d_filt1", "d_filt2", "d_cal"):
            widget.data_history[key].append(float(second))


def test_default_window_is_sixty_seconds_and_history_remains_available():
    """启动时选中60秒滑窗，全局仍能看到比窗口更早的数据。"""
    ensure_app()
    widget = DataVisualizationWidget()
    widget.update_timer.stop()
    assert widget.sliding_time_cb.isChecked() and widget.sliding_time
    assert widget.sliding_window_input.isEnabled()
    assert widget.sliding_window_input.value() == widget.sliding_window_seconds == 60
    populate_history(widget, 120)
    widget._update_plots()
    assert widget.current_visible_time_range() == (60., 120.)
    assert widget.roll_curve.getData()[0][0] == 60.
    widget.global_time_cb.setChecked(True)
    assert widget.current_visible_time_range() == (0., 120.)
    widget.close()


def test_global_mode_keeps_complete_history_independent_of_sliding_window():
    """滑动窗口只影响显示，切回全局后必须恢复全部数据。"""
    ensure_app()
    widget = DataVisualizationWidget()
    widget.update_timer.stop()
    populate_history(widget, 30)
    widget.global_time_cb.setChecked(True)

    widget._update_plots()
    global_x, _ = widget.z_curve.getData()
    assert global_x[0] == 0.0
    assert global_x[-1] == 30.0
    assert len(global_x) == 31

    widget.sliding_window_input.setValue(10)
    widget.sliding_time_cb.setChecked(True)
    sliding_x, _ = widget.z_curve.getData()
    assert sliding_x[0] == 20.0
    assert sliding_x[-1] == 30.0
    assert widget.sliding_window_input.isEnabled()

    widget.follow_latest = False
    widget.global_time_cb.setChecked(True)
    restored_x, _ = widget.z_curve.getData()
    assert restored_x[0] == 0.0
    assert restored_x[-1] == 30.0
    assert widget.follow_latest
    assert not widget.sliding_window_input.isEnabled()
    widget.close()


def test_reselecting_time_modes_is_idempotent():
    """重复选择同一时间模式不得改变最终状态。"""
    ensure_app()
    widget = DataVisualizationWidget()
    widget.update_timer.stop()

    widget.global_time_cb.setChecked(True)
    widget.global_time_cb.setChecked(True)
    assert widget.global_time_cb.isChecked()
    assert not widget.sliding_time

    widget.sliding_time_cb.setChecked(True)
    widget.sliding_time_cb.setChecked(True)
    assert widget.sliding_time_cb.isChecked()
    assert widget.sliding_time
    widget.close()


def test_visible_range_export_contains_only_canvas_depth_and_attitude_data():
    """用户缩放后只导出当前可见时间内的深度和姿态角。"""
    app = ensure_app()
    widget = DataVisualizationWidget()
    widget.update_timer.stop()
    populate_history(widget, 30)
    widget._update_plots()

    widget.follow_latest = False
    widget.z_plot.setXRange(7.2, 12.8, padding=0)
    app.processEvents()
    rows = widget.current_visible_time_series_rows()
    assert [row["time_s"] for row in rows] == [8.0, 9.0, 10.0, 11.0, 12.0]
    assert rows[0]["depth_calibrated_cm"] == 8.0
    assert rows[-1]["roll_rad"] == 12.0
    assert widget.rpy_plot.getViewBox().viewRange()[0] == \
        widget.z_plot.getViewBox().viewRange()[0]

    with tempfile.TemporaryDirectory() as directory:
        csv_path = Path(directory) / "visible.csv"
        saved_csv, count, start, end = widget.export_visible_time_series(csv_path)
        assert Path(saved_csv).exists()
        assert (count, start, end) == (5, 8.0, 12.0)
        with Path(saved_csv).open("r", encoding="utf-8-sig", newline="") as stream:
            csv_rows = list(csv.DictReader(stream))
        assert len(csv_rows) == 5
        assert csv_rows[0]["time_s"] == "8.0"
        assert "depth_filtered_1_cm" in csv_rows[0]
        assert "yaw_rad" in csv_rows[0]

        xlsx_path = Path(directory) / "visible.xlsx"
        saved_xlsx, count, start, end = widget.export_visible_time_series(xlsx_path)
        assert Path(saved_xlsx).exists()
        assert zipfile.is_zipfile(saved_xlsx)
        assert (count, start, end) == (5, 8.0, 12.0)
    widget.close()


def test_export_dialog_extensions_follow_selected_format():
    """文件对话框中选择的格式决定缺省后缀。"""
    assert DataVisualizationWidget._normalize_data_export_path(
        "test_export", "CSV 文件 (*.csv)").endswith(".csv")
    assert DataVisualizationWidget._normalize_data_export_path(
        "test_export", "Excel 工作簿 (*.xlsx)").endswith(".xlsx")
    assert DataVisualizationWidget._normalize_png_path(
        "time_series_canvas").endswith(".png")


def test_time_series_is_first_default_tab_without_changing_other_pages():
    """Put frequently used time traces before XY; preserve the remaining tab identities."""
    ensure_app()
    widget = DataVisualizationWidget()
    try:
        assert [widget.tab_widget.tabText(i) for i in range(widget.tab_widget.count())] == [
            '时间序列', 'XY轨迹图', '姿态显示', '系统状态']
        assert widget.tab_widget.currentIndex() == 0
        assert widget.tab_widget.indexOf(widget.system_status_widget) == 3
    finally:
        widget.close()


def test_time_legends_are_compact_anchored_and_keep_all_curve_names():
    """Legend labels/samples fit tightly at the ViewBox top left through resizing."""
    from PyQt5.QtCore import QPointF
    app = ensure_app()
    widget = DataVisualizationWidget()
    widget.update_timer.stop()
    try:
        widget.resize(1100, 850)
        widget.show()
        app.processEvents()
        for plot, names in [(widget.z_plot, ['深度', '原始1', '原始2', '滤波1', '滤波2', '标定后']),
                            (widget.rpy_plot, ['Roll', 'Pitch', 'Yaw'])]:
            legend = plot.plotItem.legend
            assert legend.opts['labelTextSize'] == '8pt'
            assert [label.text for sample, label in legend.items] == names
            assert all(sample.boundingRect().width() <= 16 and sample.boundingRect().height() <= 14
                       for sample, label in legend.items)
            packed_height = 6+sum(max(sample.height(), label.height()) for sample, label in legend.items)
            assert legend.boundingRect().height() <= packed_height+1
            assert all(label.item.document().documentMargin() == 0 and
                       label.maximumHeight() == label.minimumHeight() for sample, label in legend.items)
            for width in (1100, 700):
                widget.resize(width, 850)
                plot.setXRange(10, 30, padding=0)
                app.processEvents()
                origin = legend.mapToParent(QPointF(0, 0))
                assert abs(origin.x()-6) <= 1 and abs(origin.y()-6) <= 1
        assert widget.xy_plot.plotItem.legend.opts['labelTextSize'] == '9pt'
    finally:
        widget.close()


def test_compact_legend_sample_keeps_click_to_toggle_curve_visibility():
    """Shrinking a sample must preserve the existing pyqtgraph visibility interaction."""
    from PyQt5.QtCore import Qt
    ensure_app()
    widget = DataVisualizationWidget()

    class Click:
        """Provide the minimal left-click interface expected by pyqtgraph."""

        def button(self):
            """Use the normal visibility-toggle button."""
            return Qt.LeftButton

        def accept(self):
            """Accept the fake event without a real mouse or network."""

    try:
        sample = widget.z_plot.plotItem.legend.items[0][0]
        sample.mouseClickEvent(Click())
        assert not widget.z_curve.isVisible()
        sample.mouseClickEvent(Click())
        assert widget.z_curve.isVisible()
    finally:
        widget.close()
