"""S-6: the Columns menu on All Clients is admin-only and writes the admin-screen column flags
(the staff screen is set in Settings -> Main screen, which is admin-only too)."""
import ui_lock_support as S

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from ui.components.kit import Switch
from ui.windows.search_window import SearchWindow


@pytest.fixture
def world(tmp_path):
    db = S.make_db(tmp_path)
    S.seed_clients(db)
    win = SearchWindow(db)
    win.resize(1100, 600)
    win.show()
    S.pump()
    yield db, win
    S.dispose(win)


def _open_menu(win, act):
    """Open the menu (it blocks), run act(switches) once it is up, then close it."""
    def run():
        menu = win._columns_menu
        act(menu.findChildren(Switch))
        menu.close()
    QTimer.singleShot(150, run)
    win._show_columns_menu()


def _flags(db, field):
    return {c["id"]: bool(c[field]) for c in db.get_mcl_columns()}


def test_staff_cannot_see_or_open_the_columns_menu(world):
    db, win = world
    assert not win.btn_columns.isVisibleTo(win)
    staff_before = _flags(db, "show_in_search")
    admin_before = _flags(db, "admin_show_in_search")
    win._show_columns_menu()                                  # returns at once: no menu, no write
    assert not hasattr(win, "_columns_menu")
    assert _flags(db, "show_in_search") == staff_before
    assert _flags(db, "admin_show_in_search") == admin_before
    assert db.get_setting("show_filing_status") is None


def test_the_columns_button_follows_admin_mode(world):
    db, win = world
    win.set_admin_mode(True)
    assert win.btn_columns.isVisibleTo(win)
    win.set_admin_mode(False)
    assert not win.btn_columns.isVisibleTo(win)


def test_admin_mode_writes_the_admin_flag_only(world):
    db, win = world
    win.set_admin_mode(True)
    staff_before = _flags(db, "show_in_search")
    admin_before = _flags(db, "admin_show_in_search")
    seen = []
    win.columns_changed.connect(lambda: seen.append(1))
    target = next(cid for cid, on in admin_before.items() if on)

    def act(switches):
        assert len(switches) == len(admin_before) + 1       # one per column, plus the Filing status switch
        switches[list(admin_before).index(target)].setChecked(False)
        QApplication.processEvents()

    _open_menu(win, act)
    after = _flags(db, "admin_show_in_search")
    assert after[target] is False
    assert {k: v for k, v in after.items() if k != target} == {k: v for k, v in admin_before.items() if k != target}
    assert _flags(db, "show_in_search") == staff_before
    assert seen == [1]


def test_last_visible_column_cannot_be_switched_off(world):
    db, win = world
    win.set_admin_mode(True)
    ids = list(_flags(db, "admin_show_in_search"))
    keep = ids[0]
    db.bulk_update_mcl_admin_visibility([keep])

    def act(switches):
        sw = switches[0]
        assert not sw.isEnabled()
        assert sw.isChecked()

    _open_menu(win, act)
    assert [cid for cid, on in _flags(db, "admin_show_in_search").items() if on] == [keep]


def test_filing_status_switch_is_off_by_default_and_swaps_the_last_column(world):
    db, win = world
    win.set_admin_mode(True)
    t = win.results_table
    last = lambda: t.horizontalHeaderItem(t.columnCount() - 1).text()
    assert db.get_setting("show_filing_status") is None and last() == "Services"
    seen = []
    win.columns_changed.connect(lambda: seen.append(1))
    n = len(_flags(db, "admin_show_in_search"))

    def act(switches):
        assert not switches[n].isChecked()
        switches[n].setChecked(True)
        QApplication.processEvents()

    _open_menu(win, act)
    assert db.get_setting("show_filing_status") == "1" and last() == "Filing status" and seen == [1]

    def act_off(switches):
        assert switches[n].isChecked()
        switches[n].setChecked(False)
        QApplication.processEvents()

    _open_menu(win, act_off)
    assert db.get_setting("show_filing_status") == "0" and last() == "Services" and seen == [1, 1]
