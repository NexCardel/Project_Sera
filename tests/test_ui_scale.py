"""
Per-PC UI scale (ui/utils/ui_scale.py). The scale is chosen before QApplication, so these tests cover the
pure rules, the env var handling, the probe's fallbacks, and the rule that the scale never reaches the
synced app_settings table. QSettings is pointed at a temporary INI file, so the registry is never touched.
"""
import ctypes
import os
import sys
from pathlib import Path

import pytest

from ui.utils import ui_scale
from ui.utils.ui_scale import ScreenProbe, compute_auto_scale, resolve_scale

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def ini_settings(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    path = str(tmp_path / "scale.ini")
    monkeypatch.setattr(ui_scale, "_settings", lambda: QSettings(path, QSettings.IniFormat))
    return path


@pytest.mark.parametrize("width, expected", [
    (1920, 1.00), (1366, 1.00), (1280, 1.00),   # at or above the target: no change
    (1152, 0.90), (1024, 0.80), (800, 0.80),    # 0.05 steps, clamped to 0.80 at the bottom
])
def test_auto_scale_table(width, expected):
    assert compute_auto_scale(width) == pytest.approx(expected)


def test_auto_scale_rounds_down_to_a_0_05_step():
    assert compute_auto_scale(1200) == pytest.approx(0.90)     # 0.9375 -> 0.90
    assert compute_auto_scale(1100) == pytest.approx(0.85)     # 0.859 -> 0.85


def test_auto_scale_never_goes_above_100_percent():
    assert compute_auto_scale(10_000) == 1.0


def test_manual_value_is_clamped_to_80_and_125_percent():
    assert resolve_scale("manual", 1.5, None) == pytest.approx(1.25)
    assert resolve_scale("manual", 0.5, None) == pytest.approx(0.80)
    assert resolve_scale("manual", 0.9, None) == pytest.approx(0.90)


def test_manual_mode_ignores_the_screen():
    probe = ScreenProbe(work_width_px=1024, dpi=96)
    assert resolve_scale("manual", 1.1, probe) == pytest.approx(1.10)


def test_auto_without_a_probe_is_100_percent():
    assert resolve_scale("auto", None, None) == 1.0


def test_auto_uses_the_probe_logical_width():
    probe = ScreenProbe(work_width_px=1280, dpi=120)     # 1280 physical at 125 % = 1024 logical
    assert probe.logical_work_width == pytest.approx(1024.0)
    assert resolve_scale("auto", None, probe) == pytest.approx(0.80)


def test_manual_with_no_saved_value_falls_back_to_auto():
    probe = ScreenProbe(work_width_px=1152, dpi=96)
    assert resolve_scale("manual", None, probe) == pytest.approx(0.90)


def test_apply_sets_the_env_var_only_when_scale_differs(monkeypatch):
    monkeypatch.delenv("QT_SCALE_FACTOR", raising=False)
    assert ui_scale.apply_scale_env(1.0) is False
    assert "QT_SCALE_FACTOR" not in os.environ
    assert ui_scale.apply_scale_env(0.8) is True
    assert os.environ["QT_SCALE_FACTOR"] == "0.80"


def test_a_scale_the_user_set_is_respected(monkeypatch):
    monkeypatch.setenv("QT_SCALE_FACTOR", "1.5")
    assert ui_scale.apply_scale_env(0.8) is False
    assert os.environ["QT_SCALE_FACTOR"] == "1.5"


def test_probe_is_none_off_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert ui_scale.probe_primary_screen() is None


def test_probe_is_none_when_the_win32_calls_fail(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", None, raising=False)     # any call now raises
    assert ui_scale.probe_primary_screen() is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only probe")
def test_probe_reads_this_pc_sensibly():
    probe = ui_scale.probe_primary_screen()
    assert probe is not None
    assert probe.work_width_px >= 800 and probe.dpi >= 96


def test_startup_choice_never_raises(monkeypatch):
    def boom():
        raise RuntimeError("registry unavailable")
    monkeypatch.setattr(ui_scale, "read_settings", boom)
    scale, note = ui_scale.choose_startup_scale()
    assert scale == 1.0 and "fallback" in note


def test_saved_choice_round_trips_per_pc(ini_settings):
    ui_scale.write_settings(ui_scale.MODE_MANUAL, 0.85)
    assert ui_scale.read_settings() == (ui_scale.MODE_MANUAL, 0.85)
    ui_scale.write_settings(ui_scale.MODE_AUTO)
    assert ui_scale.read_settings() == (ui_scale.MODE_AUTO, None)


def test_next_manual_value_steps_and_clamps():
    assert ui_scale.next_manual_value(0.80, 0.05) == pytest.approx(0.85)
    assert ui_scale.next_manual_value(0.80, -0.05) == pytest.approx(0.80)
    assert ui_scale.next_manual_value(1.25, 0.05) == pytest.approx(1.25)


def test_the_scale_is_never_written_to_the_synced_settings_table():
    """app_settings syncs to every PC (sera_sync/schema.py), so a per-PC scale must never land there."""
    checked = [ROOT / "database.py", ROOT / "sera_sync" / "schema.py"] + list((ROOT / "sera_db").glob("*.py"))
    for path in checked:
        if path.exists():
            assert "ui_scale" not in path.read_text(encoding="utf-8"), path.name


def test_the_display_control_saves_on_this_pc_only(ini_settings):
    from PySide6.QtWidgets import QApplication
    from ui.dialogs.display_scale_dialog import DisplayScaleControl
    QApplication.instance() or QApplication([])
    control = DisplayScaleControl()
    control.combo.setCurrentIndex(2)                # "90 %"
    control._apply()
    assert ui_scale.read_settings() == (ui_scale.MODE_MANUAL, 0.9)
    control.combo.setCurrentIndex(0)                # "Automatic"
    control._apply()
    assert ui_scale.read_settings() == (ui_scale.MODE_AUTO, None)


def test_the_display_control_is_a_setting_row_with_two_actions(ini_settings):
    from PySide6.QtWidgets import QApplication
    from ui.components.kit import LabelledAction, SettingRow
    from ui.dialogs.display_scale_dialog import DisplayScaleControl, DisplayScaleDialog
    QApplication.instance() or QApplication([])
    control = DisplayScaleControl()
    assert isinstance(control, SettingRow)
    assert isinstance(control.btn_apply, LabelledAction) and isinstance(control.btn_restart, LabelledAction)
    dialog = DisplayScaleDialog()
    assert dialog.frame.title() == "Display scale"
    assert dialog.frame.body_layout.indexOf(dialog.control) >= 0


def test_the_display_scale_dialog_has_no_literal_styles():
    source = (ROOT / "ui" / "dialogs" / "display_scale_dialog.py").read_text(encoding="utf-8")
    assert "setStyleSheet(" not in source


# --- Text rendering ---------------------------------------------------------------------------------

def test_text_rendering_defaults_to_clean_and_round_trips(ini_settings):
    assert ui_scale.read_text_rendering() == ui_scale.TEXT_CLEAN
    for mode in ui_scale.TEXT_MODES:
        ui_scale.write_text_rendering(mode)
        assert ui_scale.read_text_rendering() == mode


def test_text_rendering_rejects_unknown_modes(ini_settings):
    with pytest.raises(ValueError):
        ui_scale.write_text_rendering("blurry")
    ui_scale._settings().setValue(ui_scale.KEY_TEXT_RENDERING, "blurry")
    assert ui_scale.read_text_rendering() == ui_scale.TEXT_DEFAULT


@pytest.mark.parametrize("old, expected", [
    (False, "system"), ("false", "system"), (True, "clean"), ("true", "clean"),
])
def test_the_old_sharp_text_switch_is_migrated(ini_settings, old, expected):
    ui_scale._settings().setValue(ui_scale.KEY_SHARP_TEXT, old)
    assert ui_scale.read_text_rendering() == expected


def test_text_rendering_reads_the_default_when_settings_fail(monkeypatch):
    def boom():
        raise RuntimeError("registry unavailable")
    monkeypatch.setattr(ui_scale, "_settings", boom)
    assert ui_scale.read_text_rendering() == ui_scale.TEXT_DEFAULT


@pytest.mark.parametrize("mode, engine", [("clean", "freetype"), ("smooth", "directwrite"), ("sharp", "gdi")])
def test_platform_args_ask_for_the_mode_font_engine_on_windows(mode, engine):
    assert ui_scale.platform_args(["sera"], mode, "win32", {}) == ["sera", "-platform", f"windows:fontengine={engine}"]


@pytest.mark.parametrize("mode, platform, env, argv", [
    ("system", "win32", {}, ["sera"]),                                   # left to Qt
    ("clean", "linux", {}, ["sera"]),                                    # not Windows
    ("clean", "win32", {"QT_QPA_PLATFORM": "offscreen"}, ["sera"]),      # user / tests chose a platform
    ("clean", "win32", {}, ["sera", "-platform", "windows"]),            # already on the command line
])
def test_platform_args_leave_argv_alone(mode, platform, env, argv):
    assert ui_scale.platform_args(argv, mode, platform, env) == argv


def test_platform_args_never_touch_the_environment(monkeypatch):
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    ui_scale.platform_args(["sera"], "clean", "win32")
    assert "QT_QPA_PLATFORM" not in os.environ


def test_app_font_is_whole_pixel_and_hinted_per_mode():
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    clean = ui_scale.make_app_font("clean")
    assert clean.family() == "Segoe UI" and clean.pixelSize() == 13
    assert clean.hintingPreference() == QFont.PreferFullHinting
    assert clean.styleStrategy() & QFont.NoSubpixelAntialias
    assert ui_scale.make_app_font("sharp").hintingPreference() == QFont.PreferFullHinting
    smooth = ui_scale.make_app_font("smooth")
    assert smooth.hintingPreference() == QFont.PreferDefaultHinting
    assert not smooth.styleStrategy() & QFont.NoSubpixelAntialias


def test_the_text_rendering_picker_saves_on_this_pc_only(ini_settings):
    from PySide6.QtWidgets import QApplication
    from ui.dialogs.display_scale_dialog import DisplayScaleDialog, TextRenderingControl
    QApplication.instance() or QApplication([])
    control = TextRenderingControl()
    assert control.combo.currentData() == ui_scale.TEXT_CLEAN
    assert [control.combo.itemData(i) for i in range(control.combo.count())] == list(ui_scale.TEXT_MODES)
    control.combo.setCurrentIndex(control.combo.findData(ui_scale.TEXT_SMOOTH))
    assert ui_scale.read_text_rendering() == ui_scale.TEXT_SMOOTH
    assert "restart" in control.sub_label.text().lower()
    dialog = DisplayScaleDialog()
    assert dialog.text_rendering.combo.currentData() == ui_scale.TEXT_SMOOTH
    assert dialog.frame.body_layout.indexOf(dialog.text_rendering) >= 0
