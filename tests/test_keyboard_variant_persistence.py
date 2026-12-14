"""Fish variants keep independent keyboard files and never rewrite the legacy seed."""
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from controllers.base import KeyboardController
from controllers.xbox import XboxInputState
from config import KEYBOARD_CONTROL_DEFAULTS
from test_last_connection import windows
from test_ui_state_machine import ensure_app


@pytest.fixture
def store(monkeypatch, tmp_path):
    """Provide a legacy seed and paths that cannot reach user configuration."""
    ensure_app()
    legacy = tmp_path/'keyboard_params.json'
    seed = dict(KEYBOARD_CONTROL_DEFAULTS, slow_frequency=1.23, fast_frequency=2.34)
    legacy.write_text(json.dumps(seed), encoding='utf-8')
    monkeypatch.setattr('controllers.base.PARAMS_FILE', str(legacy))
    return legacy, seed


def test_first_migration_seeds_both_files_without_rewriting_legacy(store):
    """The other fish's initial state is frozen before either side starts editing."""
    legacy, seed = store
    before = legacy.read_bytes()
    single = KeyboardController(variant='single')
    for variant in ('single', 'dual'):
        path = legacy.with_name(f'keyboard_params_{variant}.json')
        assert json.loads(path.read_text(encoding='utf-8')) == seed
    assert single._keyboard_params['slow_frequency'] == 1.23
    assert legacy.read_bytes() == before


def test_edits_and_restarts_are_independent(store):
    """Alternating applications and restarts cannot transfer frequency or phase."""
    legacy, _ = store
    before = legacy.read_bytes()
    for variant, frequency in (('single', 1.7), ('dual', 2.7)):
        controller = KeyboardController(variant=variant,
            enable_kappa=variant == 'dual', enable_phase=variant == 'dual',
            enable_experiments=variant == 'dual')
        widget = controller.get_control_widget()
        controller._param_inputs['slow_frequency'].setValue(frequency)
        controller._apply_parameters_from_widget()
        widget.close()
    assert KeyboardController(variant='single')._keyboard_params['slow_frequency'] == 1.7
    assert KeyboardController(variant='dual')._keyboard_params['slow_frequency'] == 2.7
    assert legacy.read_bytes() == before


def test_existing_variant_wins_and_missing_one_is_initialized(store):
    """Migration never replaces a fish's already customized file."""
    legacy, seed = store
    path = legacy.with_name('keyboard_params_dual.json')
    customized = dict(seed, slow_frequency=3.3)
    path.write_text(json.dumps(customized), encoding='utf-8')
    before = path.read_bytes()
    KeyboardController(variant='single')
    assert path.read_bytes() == before
    assert KeyboardController(variant='dual')._keyboard_params['slow_frequency'] == 3.3


def test_later_legacy_changes_cannot_change_either_variant(store):
    """Old UI processes may edit the seed; new UIs never use it again after migration."""
    legacy, seed = store
    KeyboardController(variant='single')
    legacy.write_text(json.dumps(dict(seed, slow_frequency=3.9)), encoding='utf-8')
    assert KeyboardController(variant='dual')._keyboard_params['slow_frequency'] == 1.23


def test_corrupt_variant_does_not_fall_back_to_another_fish(store):
    """Bad local data uses defaults and is preserved until an explicit save."""
    legacy, _ = store
    KeyboardController(variant='dual')
    path = legacy.with_name('keyboard_params_single.json')
    path.write_bytes(b'broken-json')
    controller = KeyboardController(variant='single')
    assert controller._keyboard_params['slow_frequency'] == KEYBOARD_CONTROL_DEFAULTS['slow_frequency']
    assert path.read_bytes() == b'broken-json'


def test_failed_atomic_save_preserves_previous_file(store, monkeypatch):
    """A replace failure cannot truncate the previous valid parameters."""
    legacy, _ = store
    controller = KeyboardController(variant='single')
    path = legacy.with_name('keyboard_params_single.json')
    before = path.read_bytes()
    monkeypatch.setattr('controllers.base.os.replace', Mock(side_effect=OSError('locked')))
    assert controller._save_parameters() is False
    assert path.read_bytes() == before
    assert not list(legacy.parent.glob('.*.tmp'))


def test_main_windows_pass_their_variant_to_keyboard(windows, store, monkeypatch):
    """The real UI factory, not only direct controller tests, selects separate files."""
    monkeypatch.setattr('controllers.xbox.XInputBackend', lambda: Mock(
        available=False, poll=Mock(return_value=XboxInputState())))
    make, _, _ = windows
    single = make('single').controllers['keyboard']
    dual = make('dual').controllers['keyboard']
    assert Path(single._params_path).name == 'keyboard_params_single.json'
    assert Path(dual._params_path).name == 'keyboard_params_dual.json'


def test_invalid_variant_cannot_choose_arbitrary_paths(store):
    """Only known fish variants are accepted as filename suffixes."""
    with pytest.raises(ValueError):
        KeyboardController(variant='../other')


def test_experiment_survives_restart_without_apply_or_motion(windows, store):
    """Five independent inputs survive closing the window without applying or starting."""
    make, _, _ = windows
    first = make('dual')
    keyboard = first.controllers['keyboard']
    keyboard.get_control_widget()
    sent = []
    keyboard.control_command_generated.connect(sent.append)
    before = keyboard._params_path.read_bytes()
    keyboard._param_inputs['slow_frequency'].setValue(3.5)
    keyboard._experiment_speed.setCurrentIndex(1)
    keyboard._experiment_kind.setCurrentIndex(1)
    keyboard._experiment_direction.setCurrentIndex(1)
    keyboard._experiment_straight.setValue(8.25)
    keyboard._experiment_turn.setValue(100.)
    assert not sent and keyboard._params_path.read_bytes() == before
    first.close()
    second = make('dual')
    restored = second.controllers['keyboard']
    restored.get_control_widget()
    assert restored._experiment_speed.currentData() == 'fast'
    assert restored._experiment_kind.currentData() == 'kappa'
    assert restored._experiment_direction.currentData() == 1
    assert restored._experiment_straight.value() == 8.25
    assert restored._experiment_turn.value() == 100.
    assert restored._param_inputs['slow_frequency'].value() == 1.23
    assert not restored.active and restored._experiment is None and restored._motion_state == 'stop'
    assert second.communication is None
    single = make('single').controllers['keyboard']
    single.get_control_widget()
    assert not hasattr(single, '_experiment_kind')


def test_experiment_invalid_fields_are_ignored_and_file_preserved(store):
    """Reject dangerous runtime fields, unsupported modes, nonfinite or out-of-range values."""
    path = store[0].with_name('keyboard_params_dual_experiment.json')
    path.write_text(json.dumps(dict(speed='fast', kind='missing', direction=True,
                                   straight=301., turn=float('nan'), started=1)), encoding='utf-8')
    before = path.read_bytes()
    c = KeyboardController(variant='dual')
    c.get_control_widget()
    assert c._experiment_speed.currentData() == 'fast'
    assert c._experiment_kind.currentData() == 'bias'
    assert c._experiment_direction.currentData() == -1
    assert c._experiment_straight.value() == c._experiment_turn.value() == 5.
    assert c._experiment is None and path.read_bytes() == before


def test_experiment_corrupt_json_and_write_failure(store, monkeypatch):
    """A corrupt local file cannot prevent startup; failed replacement leaves it intact."""
    path = store[0].with_name('keyboard_params_dual_experiment.json')
    path.write_bytes(b'bad')
    c = KeyboardController(variant='dual')
    c.get_control_widget()
    assert c._experiment_turn.value() == 5.
    messages = []
    c.status_changed.connect(messages.append)
    monkeypatch.setattr('controllers.base.os.replace', Mock(side_effect=OSError('locked')))
    c._experiment_turn.setValue(12.)
    assert path.read_bytes() == b'bad' and not list(path.parent.glob('.*.tmp'))
    assert any('保存失败' in msg for msg in messages)


def test_experiment_changes_only_the_next_run(store):
    """A running experiment keeps its snapshot and never replays on restart."""
    c = KeyboardController(variant='dual')
    c.get_control_widget()
    c._experiment_straight.setValue(8.)
    c._experiment_turn.setValue(100.)
    c._experiment_kind.setCurrentIndex(1)
    c._active = True  # isolated controller; no timer, TCP or hardware
    c._start_experiment_from_widget()
    snapshot = dict(c._experiment)
    c._experiment_turn.setValue(15.)
    assert c._experiment == snapshot and snapshot['turn'] == 100.
    c.deactivate()
    c._apply_parameters_from_widget()
    fresh = KeyboardController(variant='dual')
    fresh.get_control_widget()
    assert fresh._experiment_inputs() == dict(speed='slow', kind='kappa',
                                             direction=-1, straight=8., turn=15.)
    assert fresh._experiment is None and not fresh.active
