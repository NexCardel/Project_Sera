"""
Leaving the Tracker Dump page frees it: the page and its full row list cost ~12-18 MB once
opened (memory.log, Nov-Dec 2026) and used to stay until Sera closed. These tests pin that the
page is released on leaving, rebuilt on the next open, kept while a dialog it opened is still on
screen, and that a re-resolve pass still running is not destroyed with the page.
Identifiers are fictional.
"""
import json
import os
import tempfile
import threading

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QWidget
from shiboken6 import isValid

import main as main_module
import security
import ui.windows.tracker_dump_window as tdw
from database import SeraDatabase
from ui.shell.app_shell import AppShell

APP = QApplication.instance() or QApplication([])


@pytest.fixture
def app(monkeypatch):
    tmp = tempfile.TemporaryDirectory()
    salt = os.path.join(tmp.name, "t.salt")
    security.generate_and_save_salt(salt)
    key = security.derive_key_hex("testpass123", security.load_salt(salt))
    db = SeraDatabase(os.path.join(tmp.name, "m.db"), key,
                      raw_db_path=os.path.join(tmp.name, "rawPayload.db"))
    db.insert_tracker_dump(portal="Income Tax (ITR-4)", period_label="AY 2025-26",
                           arn_number="123456789150920", capture_method="VSDC-X_itr_submitted",
                           status="Submitted", pan="ABCPD1234E", filing_type="ITR-4",
                           raw_payload_json=json.dumps({"pan": "ABCPD1234E"}))
    monkeypatch.setattr(main_module, "memory_mark", lambda *_a, **_k: None)
    monkeypatch.setattr(main_module.SeraApp, "TRACKER_RELEASE_RETRY_MS", 10**7)   # tests retry by hand

    a = main_module.SeraApp.__new__(main_module.SeraApp)
    a.db = db
    a.shell = AppShell()
    a.search_win = QWidget()
    a.tracker_dump_win = None
    a.shell.add_page(a.search_win)
    a.shell.content_area.currentChanged.connect(a._on_page_changed)
    yield a
    if a.tracker_dump_win is not None:
        a.tracker_dump_win.deleteLater()
    a.shell.deleteLater()
    APP.processEvents()
    tmp.cleanup()


def _open_tracker(a):
    a._show_tracker_dump_now()
    APP.processEvents()
    return a.tracker_dump_win


def _leave(a):
    a.shell.set_current_page(a.search_win)
    APP.processEvents()
    APP.processEvents()


def test_leaving_the_tracker_releases_it(app):
    win = _open_tracker(app)
    assert win is not None and len(win._dumps_cache) == 1
    _leave(app)
    assert app.tracker_dump_win is None
    assert app.shell.content_area.count() == 1          # only the search page is left
    APP.sendPostedEvents(None, 52)            # QEvent.DeferredDelete
    assert not isValid(win)


def test_the_next_open_builds_and_fills_a_fresh_page(app):
    first = _open_tracker(app)
    _leave(app)
    second = _open_tracker(app)
    assert second is not None and second is not first
    assert app.shell.content_area.currentWidget() is second
    assert len(second._dumps_cache) == 1


def test_a_dialog_still_open_keeps_the_page_until_it_closes(app):
    win = _open_tracker(app)
    dlg = QDialog(win)                         # e.g. Sera Distill, which is non-modal
    dlg.show()
    APP.processEvents()
    _leave(app)
    assert app.tracker_dump_win is win         # kept: deleting it would close the dialog
    dlg.close()
    APP.processEvents()
    app._release_tracker_dump_win()            # the retry timer's call
    assert app.tracker_dump_win is None


def test_coming_back_before_the_release_runs_keeps_the_page(app):
    win = _open_tracker(app)
    app.shell.set_current_page(app.search_win)   # the release is queued...
    app.shell.set_current_page(win)              # ...but the user is back first
    APP.processEvents()
    assert app.tracker_dump_win is win


def test_a_running_re_resolve_pass_outlives_the_page(app, monkeypatch):
    gate = threading.Event()
    db = app.db
    monkeypatch.setattr(db, "re_resolve_all_tracker_dumps", lambda: (gate.wait(5), 0)[1])
    win = _open_tracker(app)
    win._start_periodic_resolve()
    thread = win._resolve_thread
    assert thread.isRunning()
    _leave(app)
    APP.sendPostedEvents(None, 52)
    assert not isValid(win)
    assert isValid(thread) and thread.parent() is None and thread in tdw._LIVE_RESOLVE_THREADS
    gate.set()
    assert thread.wait(5000)
    APP.processEvents()
