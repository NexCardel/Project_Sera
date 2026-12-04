"""core/hang_watchdog.py while the window is minimised / in the tray: the heartbeat slows from 0.5 s
to 2 s, and the stall threshold grows by the same slack so the slower beat is never itself a stall."""

import os
import sys
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import hang_watchdog


def test_stall_threshold_allows_for_the_slower_heartbeat():
    assert hang_watchdog.stall_threshold(hang_watchdog.BEAT_S) == hang_watchdog.STALL_S
    bg = hang_watchdog.stall_threshold(hang_watchdog.BACKGROUND_BEAT_S)
    assert bg == hang_watchdog.STALL_S + hang_watchdog.BACKGROUND_BEAT_S - hang_watchdog.BEAT_S
    assert bg - hang_watchdog.BACKGROUND_BEAT_S >= hang_watchdog.STALL_S - hang_watchdog.BEAT_S


def test_set_background_changes_the_heartbeat_timer_and_back(monkeypatch):
    timer = MagicMock()
    monkeypatch.setattr(hang_watchdog, "_timer", timer)
    monkeypatch.setattr(hang_watchdog, "_period", [hang_watchdog.BEAT_S])
    hang_watchdog.set_background(True)
    timer.setInterval.assert_called_once_with(2000)
    hang_watchdog.set_background(True)                    # already there: no restart
    assert timer.setInterval.call_count == 1
    hang_watchdog.set_background(False)
    timer.setInterval.assert_called_with(500)
    assert hang_watchdog._period[0] == hang_watchdog.BEAT_S


def test_set_background_before_start_is_safe(monkeypatch):
    monkeypatch.setattr(hang_watchdog, "_timer", None)
    monkeypatch.setattr(hang_watchdog, "_period", [hang_watchdog.BEAT_S])
    hang_watchdog.set_background(True)
    assert hang_watchdog._period[0] == hang_watchdog.BACKGROUND_BEAT_S
