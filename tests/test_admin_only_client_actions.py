"""Edit, Services, Archive and Delete open or change the PIN-protected Manage Clients data: staff
(admin mode off) must not see them on the client panel or the grid, and the handlers in main.py
refuse them even if a signal still arrives."""
import types

import ui_lock_support as S

import pytest

import main
from ui.windows.client_detail_window import ClientDetailWindow


@pytest.fixture
def panel(tmp_path):
    db = S.make_db(tmp_path)
    S.seed_clients(db)
    w = ClientDetailWindow(db, actor="Admin")
    yield w
    S.dispose(w)


def test_panel_hides_edit_and_the_more_menu_for_staff(panel):
    panel.set_admin_mode(False)
    assert not panel.edit_btn.isVisibleTo(panel)
    assert not panel.more_btn.isVisibleTo(panel)
    for act in (panel.act_services, panel.act_archive, panel.act_delete):
        assert not act.isVisible()


def test_panel_shows_them_in_admin_mode_and_hides_them_again_on_exit(panel):
    panel.set_admin_mode(True)
    assert panel.edit_btn.isVisibleTo(panel) and panel.more_btn.isVisibleTo(panel)
    for act in (panel.act_services, panel.act_archive, panel.act_delete):
        assert act.isVisible()
    panel.set_admin_mode(False)
    assert not panel.edit_btn.isVisibleTo(panel) and not panel.more_btn.isVisibleTo(panel)


class _Boom:
    def __getattr__(self, name):
        raise AssertionError(f"admin action reached {name} without admin mode")


def _app(admin_active):
    a = main.SeraApp.__new__(main.SeraApp)
    a._admin_mode_active = admin_active
    a.db = _Boom()
    a.shell = _Boom()
    a._ensure_admin_win = lambda: (_ for _ in ()).throw(AssertionError("admin window opened"))
    a._refresh_all_screens = lambda: None
    return a


@pytest.mark.parametrize("handler", ["_open_client_editor", "_delete_client_from_search",
                                     "_manage_client_services_from_search", "_archive_client_from_search"])
def test_handlers_do_nothing_outside_admin_mode(handler):
    getattr(_app(False), handler)(1)                                      # no admin window, no db write


def test_open_client_editor_still_works_in_admin_mode():
    a = _app(True)
    seen = []
    admin = types.SimpleNamespace(open_client_editor=lambda cid: seen.append(cid) or True)
    a._ensure_admin_win = lambda: admin
    a.shell = types.SimpleNamespace(set_current_page=lambda p: seen.append(p),
                                    slide_panel=types.SimpleNamespace(slide_out=lambda: seen.append("out")))
    a._open_client_editor(7)
    assert seen == [7, admin, "out"]
