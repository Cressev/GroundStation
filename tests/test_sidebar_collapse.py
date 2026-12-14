"""Verify sidebar visibility and persistence without connecting to any hardware."""

from unittest.mock import Mock

import pytest
from PyQt5.QtCore import Qt, QSettings
from PyQt5.QtTest import QTest
from PyQt5.QtGui import QKeyEvent

from test_last_connection import windows
from test_ui_state_machine import ensure_app


def show_window(make, variant='dual'):
    """Finish deferred layout restoration before manipulating the splitter."""
    window = make(variant)
    window.resize(1400, 900)
    window.show()
    ensure_app().processEvents()
    return window


def test_system_info_contains_keyboard_state_and_keeps_shortcuts(windows):
    """The removed tab keeps key handling without touching a real connection."""
    make, _, _ = windows
    window = show_window(make)
    assert [window.right_tabs.tabText(i) for i in range(window.right_tabs.count())] == ['深度']
    assert window.system_info_group.geometry().top() >= window.right_tabs.geometry().bottom()
    assert not window.keyboard_status_widget.update_timer.isActive()
    window._control_armed = True
    window.current_controller.handle_key_press = Mock()
    window.current_controller.handle_key_release = Mock()
    special = Mock(wraps=window.keyboard_status_widget.handle_special_keys)
    window.keyboard_status_widget.handle_special_keys = special
    window.keyPressEvent(QKeyEvent(QKeyEvent.KeyPress, Qt.Key_W, Qt.NoModifier, 'w'))
    assert 'W' in window.key_status_label.text()
    window.keyReleaseEvent(QKeyEvent(QKeyEvent.KeyRelease, Qt.Key_W, Qt.NoModifier, 'w'))
    assert window.key_status_label.text() == '当前按键：无'
    window.keyPressEvent(QKeyEvent(QKeyEvent.KeyPress, Qt.Key_P, Qt.NoModifier, 'p'))
    special.assert_any_call('P', True)
    window._set_control_armed(False, send_stop=False)
    assert window.key_status_label.text() == '当前按键：无'


@pytest.mark.parametrize('variant', ['dual', 'single'])
def test_toggle_releases_center_space_and_restores_width(windows, variant):
    """Both variants retain their left width and original right width."""
    make, _, _ = windows
    window = show_window(make, variant)
    window.main_splitter.setSizes([400, 650, 300])
    before = window.main_splitter.sizes()
    QTest.mouseClick(window.right_sidebar_toggle, Qt.LeftButton)
    ensure_app().processEvents()
    collapsed = window.main_splitter.sizes()
    assert collapsed[0] == before[0]
    assert collapsed[2] == 28
    assert collapsed[1] == before[1] + before[2] - 28
    assert window.right_sidebar_toggle.isVisible()
    assert window.right_sidebar_content.isHidden()
    assert window.right_sidebar_toggle.arrowType() == Qt.LeftArrow
    window.right_sidebar_toggle.setFocus()
    QTest.keyClick(window.right_sidebar_toggle, Qt.Key_Space)
    assert window.main_splitter.sizes() == before
    assert window.right_sidebar_content.isVisible()


def test_repeated_requests_keep_tabs_logs_and_connection_untouched(windows):
    """Collapsing is idempotent and never invokes a service or control command."""
    make, _, _ = windows
    window = show_window(make)
    communication = Mock()
    window.communication = communication
    window.right_tabs.setCurrentIndex(0)
    window.info_text.setPlainText('sidebar state marker')
    depth = window.depth_panel
    before = window.main_splitter.sizes()
    for _ in range(5):
        window.set_right_sidebar_collapsed(True)
        window.set_right_sidebar_collapsed(True)
        assert window.main_splitter.sizes()[2] == 28
        window.set_right_sidebar_collapsed(False)
        window.set_right_sidebar_collapsed(False)
        assert window.main_splitter.sizes() == before
    assert window.depth_panel is depth
    assert window.right_tabs.currentIndex() == 0
    assert window.info_text.toPlainText() == 'sidebar state marker'
    assert window.communication is communication
    assert communication.mock_calls == []
    window.communication = None


def test_restart_retains_collapsed_state_and_expanded_width(windows):
    """Closing while folded must not replace the remembered width with 28px."""
    make, _, _ = windows
    first = show_window(make)
    first.main_splitter.setSizes([400, 650, 330])
    width = first.main_splitter.sizes()[2]
    first.set_right_sidebar_collapsed(True)
    first.close()
    second = show_window(make)
    assert second._right_sidebar_collapsed
    assert second.main_splitter.sizes()[2] == 28
    second.set_right_sidebar_collapsed(False)
    assert abs(second.main_splitter.sizes()[2] - width) <= 2


def test_variants_have_independent_collapse_settings(windows):
    """Pico sidebar preferences must not collapse the OrangePi sidebar."""
    make, _, _ = windows
    show_window(make).set_right_sidebar_collapsed(True)
    single = show_window(make, 'single')
    assert not single._right_sidebar_collapsed
    assert single.main_splitter.sizes()[2] >= 220


def test_restart_retains_manually_narrowed_sidebar(windows):
    """A width below the default must also survive a folded restart."""
    make, _, _ = windows
    first = show_window(make)
    first.main_splitter.setSizes([400, 800, 180])
    width = first.main_splitter.sizes()[2]
    first.set_right_sidebar_collapsed(True)
    first.close()
    second = show_window(make)
    second.set_right_sidebar_collapsed(False)
    assert abs(second.main_splitter.sizes()[2] - width) <= 2


def test_parallel_controller_layout_does_not_reopen_sidebar(windows):
    """Selecting two-column PID must retain the narrow right rail."""
    make, _, _ = windows
    window = show_window(make)
    window.set_right_sidebar_collapsed(True)
    window.depth_controller_combo.setCurrentIndex(
        window.depth_controller_combo.findData('parallel_pid'))
    ensure_app().processEvents()
    assert window._right_sidebar_collapsed
    assert window.main_splitter.sizes()[2] == 28
    assert window.right_sidebar_content.isHidden()


@pytest.mark.parametrize('value', ['false', 'broken', None])
def test_invalid_or_false_preference_keeps_sidebar_open(windows, value):
    """Text false and corrupt preferences must not accidentally hide the sidebar."""
    make, settings, _ = windows
    settings.setValue('layout/right_sidebar_collapsed/dual', value)
    settings.sync()
    window = show_window(make)
    assert not window._right_sidebar_collapsed


def test_expanding_after_small_window_resize_is_bounded(windows):
    """The rail remains reachable after resizing and expansion remains usable."""
    make, _, _ = windows
    window = show_window(make)
    window.set_right_sidebar_collapsed(True)
    window.resize(1000, 700)
    ensure_app().processEvents()
    assert window.right_sidebar_toggle.isVisible()
    assert window.main_splitter.sizes()[2] == 28
    window.set_right_sidebar_collapsed(False)
    assert 170 <= window.main_splitter.sizes()[2] <= 300
    assert window.main_splitter.sizes()[1] >= 300


def test_legacy_compressed_sidebar_recovers_on_wide_screen(windows):
    make, settings, _ = windows
    settings.setValue('layout/main_splitter/dual', '170,292,170')
    settings.setValue('layout/right_sidebar_default_revision/dual', 2)
    w = show_window(make)
    assert w.main_splitter.sizes()[2] >= 350
    assert w.right_sidebar_scroll.horizontalScrollBar().maximum() == 0
    w.resize(1024, 680)
    ensure_app().processEvents()
    assert w.main_splitter.sizes()[2] >= 300
    assert w.right_sidebar_scroll.horizontalScrollBar().maximum() == 0


@pytest.mark.parametrize('variant', ['dual', 'single'])
def test_drag_saves_before_close_and_survives_small_window(windows, variant):
    make, settings, _ = windows
    w = show_window(make, variant)
    splitter = w.main_splitter
    splitter.moveSplitter(385, 1)
    splitter.moveSplitter(splitter.width() - splitter.handleWidth() - 397, 2)
    expected = splitter.sizes()[::2]
    assert expected == [385, 397]
    disk = QSettings(settings.fileName(), QSettings.IniFormat)
    assert disk.value(f'layout/sidebar_widths/{variant}') == '385,397'
    w.resize(970, 690)
    ensure_app().processEvents()
    assert splitter.sizes()[1] >= 300
    w.set_right_sidebar_collapsed(True)
    w.close()
    restored = make(variant)
    restored.resize(970, 690)
    restored.show()
    ensure_app().processEvents()
    assert restored._right_sidebar_collapsed
    restored.set_right_sidebar_collapsed(False)
    restored.resize(1600, 900)
    ensure_app().processEvents()
    assert restored.main_splitter.sizes()[::2] == expected
    restored.resize(970, 690)
    ensure_app().processEvents()
    restored.close()
    assert show_window(make, variant).main_splitter.sizes()[::2] == expected


def test_new_narrow_preference_is_not_migrated(windows):
    make, _, _ = windows
    first = show_window(make)
    splitter = first.main_splitter
    splitter.moveSplitter(splitter.width() - splitter.handleWidth() - 170, 2)
    first.close()
    assert show_window(make).main_splitter.sizes()[2] == 170
    assert show_window(make, 'single').main_splitter.sizes()[2] != 170


def test_parallel_auto_fit_does_not_replace_dragged_widths(windows):
    make, _, _ = windows
    first = show_window(make)
    splitter = first.main_splitter
    splitter.moveSplitter(388, 1)
    splitter.moveSplitter(splitter.width() - splitter.handleWidth() - 370, 2)
    first.depth_controller_combo.setCurrentIndex(1)
    ensure_app().processEvents()
    first.close()
    assert show_window(make).main_splitter.sizes()[::2] == [388, 370]
