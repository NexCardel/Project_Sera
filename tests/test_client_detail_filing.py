"""Client panel: the Filing status card (the All Clients strip, one period per row) and its width."""
import threading
from datetime import date

import ui_lock_support as S

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QWidget

from core.drs.strip import MISSING, StripChip
from core.ltt.feed import LEVELS
from ui.components.kit import Card
from ui.shell.slide_panel import SlidePanel
from ui.utils.tokens import KIT
from ui.windows.client_detail_window import ClientDetailWindow


def _chips():
    # in the grid's order: newest of every form first, then the one before, the uncaptured last
    return [
        StripChip("ITR-4", "AY 26-27", LEVELS[3], 0, detail="ITR-4 · AY 26-27\nSubmitted & Verified",
                  end=date(2026, 3, 1)),
        StripChip("GSTR-1", "Oct 26", LEVELS[3], 0, detail="GSTR-1 · Oct 26\nSubmitted & Verified · ARN AA1",
                  end=date(2026, 10, 1)),
        StripChip("GSTR-3B", "Sep 26", LEVELS[1], 0, registrations=2,
                  detail="GSTR-3B · Sep 26\n19AAA: Draft\n29AAA: Submitted & Verified", end=date(2026, 9, 1)),
        StripChip("GSTR-1", "Sep 26", LEVELS[0], 1, detail="GSTR-1 · Sep 26\nNot Submitted",
                  end=date(2026, 9, 1)),
        StripChip("GSTR-3B", "Oct 26", MISSING, 2, detail="GSTR-3B · Oct 26\nNot captured", optional=True,
                  end=date(2026, 10, 1)),
        StripChip("GSTR-1", "Nov 26", MISSING, 2, detail="GSTR-1 · Nov 26\nNot captured", optional=True,
                  end=date(2026, 11, 1)),
    ]


class Provider:
    def __init__(self, cached=None, chips=None, gate=None):
        self.cached, self.chips, self.gate, self.built = cached, chips or [], gate, []

    def cached_filing_strips(self):
        return self.cached

    def filing_strips_for(self, client):
        if self.gate:
            self.gate.wait(5)
        self.built.append(client["id"])
        return self.chips


@pytest.fixture
def world(tmp_path):
    db = S.make_db(tmp_path)
    ids = S.seed_clients(db)
    wins = []

    def make(provider):
        w = ClientDetailWindow(db, actor="Admin")
        w.strips_provider = provider
        w.resize(800, 900)
        wins.append(w)
        return w

    yield db, ids, make
    S.dispose(*wins)


def _card(win):
    return next(c for c in win.filing_column.findChildren(Card) if c.title() == "Filing status")


def _pills(win):
    return [l for l in _card(win).findChildren(QLabel, "FilingPill")]


def _wait(cond):
    for _ in range(100):
        S.pump()
        if cond():
            return True
        QTest.qWait(20)
    return False


def test_cached_strips_fill_the_right_column_latest_period_first(world):
    db, ids, make = world
    win = make(Provider(cached={ids["A"]: _chips()}))
    win.load_client(ids["A"])
    card = _card(win)
    # its own column beside the cards, not one of them
    assert "Filing status" not in [c.title() for c in win.scroll_widget.findChildren(Card)]
    assert not win.filing_column.isHidden() and not card.isHidden()
    assert win.filing_column.width() == ClientDetailWindow.FILING_COLUMN_W
    # latest to oldest across every form; a shared period keeps the form order (GSTR-1 first)
    assert [p.text() for p in _pills(win)] == [
        "GSTR-1 · Nov 26", "GSTR-1 · Oct 26", "GSTR-3B · Oct 26",
        "GSTR-1 · Sep 26", "GSTR-3B · Sep 26 ×2", "ITR-4 · AY 26-27"]
    texts = [l.text() for l in card.findChildren(QLabel)]
    assert "ARN AA1" in texts                                                   # the level is not repeated
    assert "Submitted & Verified · ARN AA1" not in texts
    assert any("worst of 2 GSTINs" in t for t in texts)
    assert "19AAA: Draft" in texts and "29AAA: Submitted & Verified" in texts


def test_without_a_cache_the_card_loads_off_the_ui_thread_then_fills(world):
    db, ids, make = world
    gate = threading.Event()
    prov = Provider(cached=None, chips=_chips(), gate=gate)
    win = make(prov)
    win.load_client(ids["A"])                                                  # returns before the build
    assert any("Loading filing status" in l.text() for l in _card(win).findChildren(QLabel))
    gate.set()
    assert _wait(lambda: len(_pills(win)) == len(_chips()))
    assert prov.built == [ids["A"]]


def test_a_client_with_nothing_tracked_hides_the_card(world):
    db, ids, make = world
    win = make(Provider(cached={ids["A"]: []}))
    win.load_client(ids["A"])
    assert _card(win).isHidden() and win.filing_column.isHidden()


def test_a_missing_client_leaves_no_old_filing_column(world, monkeypatch):
    import ui.windows.client_detail_window as cdw
    db, ids, make = world
    win = make(Provider(cached={ids["A"]: _chips()}))
    win.load_client(ids["A"])
    monkeypatch.setattr(cdw.MessageBox, "warning", lambda *a, **k: None)
    win.load_client(9999)
    assert win.filing_column.isHidden() and win._filing_card is None


def test_a_late_result_for_the_previous_client_is_dropped(world):
    db, ids, make = world
    gate = threading.Event()
    prov = Provider(cached=None, chips=_chips(), gate=gate)
    win = make(prov)
    win.load_client(ids["A"])
    prov.cached = {ids["B"]: []}                                               # B comes from the cache
    win.load_client(ids["B"])
    gate.set()
    _wait(lambda: prov.built)
    QTest.qWait(100)
    S.pump()
    assert _card(win).isHidden() and not _pills(win)


def test_the_client_panel_is_wider_but_never_more_than_half_a_small_window(world):
    host = QWidget()
    panel = SlidePanel(host)
    wide = QWidget()
    wide.PANEL_WIDTH = ClientDetailWindow.PANEL_WIDTH
    panel.set_widget(wide, persistent=True)
    panel.set_compact(False)
    assert panel._calc_panel_width(1920) == ClientDetailWindow.PANEL_WIDTH > KIT["w_panel"]
    assert panel._calc_panel_width(1300) == 650                                # half the window
    assert panel._calc_panel_width(1000) == KIT["w_panel"]                     # never under the default
    panel.set_widget(QLabel("other"), "Other")                                 # other panels keep 540
    assert panel._calc_panel_width(1920) == KIT["w_panel"]
