"""SyncPill: the sidebar's Auto-sync pill and its ten state-tied motion effects."""
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from ui.components import kit

# module-level, like the other UI test modules: a fixture-held app is dropped (and destroyed) when
# this module ends while later modules' widgets still need it, which corrupted the heap
APP = QApplication.instance() or QApplication([])


@pytest.fixture
def pill():
    w = kit.SyncPill("Auto-sync active", tooltip="tip")
    w.resize(215, 28)
    w.show()
    QApplication.processEvents()
    yield w
    kit.MOTION = None
    w.close()
    w.deleteLater()                    # delete in Qt now, not whenever Python's GC gets to it
    QApplication.sendPostedEvents(None, 0)
    QApplication.processEvents()


def test_is_a_soft_labelled_action(pill):
    assert isinstance(pill, kit.LabelledAction) and pill.variant == "soft" and pill.state == "idle"


def test_unknown_state_and_variant_raise(pill):
    with pytest.raises(ValueError):
        pill.set_state("busy")
    with pytest.raises(ValueError):
        pill.set_variant("danger")


def test_motion_off_lands_on_end_states_with_no_clock(pill):
    kit.MOTION = False
    pill.set_state("syncing", "Syncing LAN mesh…")
    assert pill._tone == 1.0 and pill._spin.x == 1.0 and not pill._fx and not pill._frame.isActive()
    pill.set_state("sent", "Synced 2 PCs")
    assert pill._check_level() == 1.0 and pill._spin.x == 0.0 and not pill._fx
    pill.set_state("idle", "Auto-sync active")
    assert pill._tone == 0.0 and not pill._ping_timer.isActive() and not pill._frame.isActive()


def test_motion_on_runs_then_the_clock_stops_at_rest(pill):
    kit.MOTION = True
    pill._schedule_ping = lambda ms=None: pill._ping_timer.stop()   # no heartbeat in this test
    pill.set_state("syncing", "Syncing LAN mesh…")
    assert pill.variant == "primary" and pill.text() == "Syncing LAN mesh…"
    assert {"fill", "text"} <= set(pill._fx) and pill._frame.isActive()
    QTest.qWait(900)
    assert pill._frame.isActive()                       # syncing keeps the comet moving
    pill._ping_timer.stop()
    pill.state = "idle"
    pill.set_variant("soft")
    pill._aim(pill._spin, 0.0)
    QTest.qWait(1200)
    assert not pill._fx and not pill._frame.isActive()  # nothing moving: no frames at all


def test_heartbeat_runs_at_the_calm_rate(pill):
    kit.MOTION = True
    QTest.qWait(700)                                    # let the opening effects settle
    pill._ping()
    QTest.qWait(80)
    assert "beat" in pill._fx and pill._frame.interval() == kit.SyncPill._CALM_MS


def test_heartbeat_beats_only_while_in_view(pill):
    kit.MOTION = True
    pill.set_state("idle")
    assert pill._ping_timer.isActive()
    pill.hide()
    pill._fx.clear()
    pill._ping()
    assert "beat" not in pill._fx
    pill._schedule_ping()
    assert not pill._ping_timer.isActive()                          # no timer for a hidden pill
    pill._tick()
    assert not pill._frame.isActive()                               # and no frames
    pill.show()
    pill.grab()                                                     # a paint re-arms it
    assert pill._ping_timer.isActive()


def test_click_ripples_squishes_and_still_clicks(pill):
    kit.MOTION = True
    seen = []
    pill.clicked.connect(lambda: seen.append(1))
    QTest.mousePress(pill, Qt.LeftButton)
    assert "ripple" in pill._fx and pill._press.target < 1.0
    QTest.mouseRelease(pill, Qt.LeftButton)
    assert seen == [1] and pill._press.target == 1.0


def test_click_adds_one_random_extra_never_twice_running(pill):
    kit.MOTION = True
    seen, last = set(), None
    for _ in range(40):
        QTest.mousePress(pill, Qt.LeftButton)
        extras = [n for n in kit.SyncPill.CLICK_FX if "c_" + n in pill._fx]
        assert len(extras) == 1 and extras[0] != last
        last = extras[0]
        seen.add(last)
        QTest.mouseRelease(pill, Qt.LeftButton)
    assert seen == set(kit.SyncPill.CLICK_FX)


def test_every_click_extra_paints_through(pill):
    kit.MOTION = True
    for name in kit.SyncPill.CLICK_FX:
        pill._last_click_fx = None
        pill._rng.choice = lambda options, n=name: n
        QTest.mousePress(pill, Qt.LeftButton)
        QTest.mouseRelease(pill, Qt.LeftButton)
        assert "c_" + name in pill._fx
        for _ in range(4):
            QTest.qWait(120)
            assert not pill.grab().isNull()


def test_click_extras_move_the_whole_pill_but_keep_it_in_its_rect(pill):
    from PySide6.QtCore import QRectF
    kit.MOTION = True
    full = QRectF(0, 0, pill.width(), pill.height())
    for name in kit.SyncPill.CLICK_FX:
        pill._fx.clear()
        pill._last_click_fx = None
        pill._rng.choice = lambda options, n=name: n
        QTest.mousePress(pill, Qt.LeftButton)
        QTest.mouseRelease(pill, Qt.LeftButton)
        moved = False
        for _ in range(8):
            QTest.qWait(40)
            body = pill._body_transform(pill.width(), pill.height())
            if body is not None and not body.isIdentity():
                moved = True
                box = body.mapRect(full)
                assert box.left() >= -0.01 and box.top() >= -0.01
                assert box.right() <= full.right() + 0.01 and box.bottom() <= full.bottom() + 0.01
        assert moved, name


def test_motion_off_click_adds_no_extra(pill):
    kit.MOTION = False
    QTest.mousePress(pill, Qt.LeftButton)
    assert not any(k.startswith("c_") for k in pill._fx)
    QTest.mouseRelease(pill, Qt.LeftButton)


def test_received_thumps_the_dot(pill):
    kit.MOTION = True
    pill.set_state("received", "Live sync · 14:06")
    QTest.qWait(700)
    assert pill._fx["inbound"][2].get("thumped")


def test_every_state_paints_through_its_motion(pill):
    kit.MOTION = True
    for state in kit.SyncPill.STATES:
        pill.set_state(state, state.title())
        for _ in range(4):
            QTest.qWait(90)
            assert not pill.grab().isNull()


def test_user_switch_off_stops_motion_and_on_restores_it(pill, monkeypatch):
    saved = []

    class _FakeSettings:
        def setValue(self, key, value):
            saved.append((key, value))

        def sync(self):
            pass

    from ui.utils import ui_scale
    monkeypatch.setattr(ui_scale, "_settings", lambda: _FakeSettings())
    monkeypatch.setattr(kit, "_motion_pref", None)
    kit.MOTION = None
    kit.write_motion_pref(False)
    assert saved[-1] == (kit.KEY_SYNC_PILL_MOTION, False)
    assert kit.motion_enabled() is False
    pill.set_state("syncing", "Syncing LAN mesh…")
    assert not pill._fx and not pill._frame.isActive()
    kit.write_motion_pref(True)
    assert kit.read_motion_pref() is True
    kit.MOTION = False                                  # the test override still wins over the switch
    assert kit.motion_enabled() is False


@pytest.mark.parametrize("state", kit.SyncPill.STATES)
def test_motion_off_paints_one_still_frame(pill, state):
    """Off: no frozen comet / shimmer / spotlight / squish, so time, cursor and press change nothing."""
    from PySide6.QtCore import QPointF
    kit.MOTION = False
    pill.set_state(state, "Syncing LAN mesh…")
    first = pill.grab().toImage()
    pill._clock.restart()                       # a different "now" for the time-driven effects
    QTest.qWait(120)
    pill._mouse = pill._mouse_to = QPointF(150.0, 10.0)
    pill._press.x = 0.93                         # as if held down
    pill._spin.x = 1.0
    assert pill.grab().toImage() == first
    QTest.mouseMove(pill, pill.rect().center())
    assert not pill._frame.isActive()           # cursor moves start no clock


def test_switch_off_mid_sync_settles_and_on_restarts(pill, monkeypatch):
    class _FakeSettings:
        def setValue(self, key, value):
            pass

        def sync(self):
            pass

    from ui.utils import ui_scale
    monkeypatch.setattr(ui_scale, "_settings", lambda: _FakeSettings())
    monkeypatch.setattr(kit, "_motion_pref", None)
    kit.MOTION = None
    monkeypatch.setattr(kit, "motion_enabled", lambda: kit._motion_pref is not False)  # no Windows read
    kit.write_motion_pref(True)
    pill.set_state("syncing", "Syncing LAN mesh…")
    assert pill._frame.isActive()
    kit.write_motion_pref(False)
    assert not pill._frame.isActive() and not pill._fx
    kit.write_motion_pref(True)
    assert pill._frame.isActive()
