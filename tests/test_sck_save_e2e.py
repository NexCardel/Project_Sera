"""
SCK end to end: a new password entered on the card reaches the vault.

Runs the app's real handlers (main.SeraApp's SCK methods), the real SckWatcher, the real OS-mode
SckEngine with a real SckCard, and a real SeraDatabase. Only the browser is faked: the extension
bridge, the card's window/locator and the portal-box filler. Page outcomes come from a tiny rule
set, so this checks the save path, not SCC's wording rules.
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import shutil
import tempfile
import time
import types
from concurrent.futures import Future

import pytest
from PySide6.QtWidgets import QApplication

import automation
import main
from core.os_assist import sck_engine
from core.rotation import attempts as att_mod
from core.scc.scc_rules import Outcome
from database import SeraDatabase
from ui import ws_bridge
from ui.os_assist import sck_card as card_mod

LOGIN, DASH = "https://p.example.test/login", "https://p.example.test/dashboard"
QLOGIN = "https://q.example.test/login"
H = 500                 # a browser window SGT reports in extension mode
BROWSER = 0x1234        # the browser window the OS card docks on


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def spin(ms=50):
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.005)


class _Rules:
    T = {"Invalid password": "wrong_password", "Welcome back": "worked"}

    def classify(self, lines, url, portal):
        for line in lines:
            if line in self.T:
                return Outcome(self.T[line], "r", line=line)
        return None


class _FakeWin:
    def is_window(self, h): return h == BROWSER
    def is_iconic(self, h): return False
    def window_rect(self, h): return (100, 50, 1300, 850)
    def add_ex_style(self, h, b): pass
    def set_owner(self, h, o): pass


class _FakeLoc:
    def probe(self, hwnd, service): return (True, (108, 130, 1292, 842))


def _done(value):
    f = Future()
    f.set_result(value)
    return f


class Rig:
    def __init__(self, monkeypatch, mode="extension"):
        self.mode = [mode]
        self.sent = []
        self.fills = []
        monkeypatch.setattr(automation, "assist_engine", lambda: self.mode[0])
        rig = self

        class Bridge:
            def broadcast(self, payload):
                rig.sent.append(payload)
                return 1
        monkeypatch.setattr(ws_bridge, "get_active_bridge", lambda: Bridge())

        self.tmp = tempfile.mkdtemp()
        db = self.db = SeraDatabase(os.path.join(self.tmp, "t.db"), "0" * 64,
                                    raw_db_path=os.path.join(self.tmp, "raw.db"))
        cols = db.get_mcl_columns()
        self.pk = next(c["id"] for c in cols if c.get("is_internal_pk"))
        self.name = next(c["id"] for c in cols if c["label"] == "NAME OF COMPANY")
        uid = next(c["id"] for c in cols if c["label"] == "USER ID")
        self.pwd = next(c["id"] for c in cols if c["label"] == "IT_Password")
        self.sid = db.create_service(name="Fict Portal", login_page_link=LOGIN, dashboard_page_link=DASH,
                                     userid_column_id=uid, password_column_id=self.pwd,
                                     username_selector="#u", password_selector="#p", automation_mode="manual")
        self.sid2 = db.create_service(name="NoDash Portal", login_page_link=QLOGIN,
                                      userid_column_id=uid, password_column_id=self.pwd,
                                      username_selector="#u", password_selector="#p", automation_mode="manual")

        a = self.app = main.SeraApp.__new__(main.SeraApp)
        a.db, a.actor, a.tray_icon, a.clipboard_watcher = db, "Tester", None, None
        a._refresh_client_views = lambda cid: None
        a.bridge = types.SimpleNamespace(sck_outcome_received=types.SimpleNamespace(
            emit=lambda *args: a._handle_sck_outcome(*args)))
        self.watcher = a._ensure_sck()
        self.watcher._rules = lambda: _Rules()

        # a fresh attempts registry and engine for this test (both are app-wide singletons)
        self.attempts = att_mod.SckAttempts()
        monkeypatch.setattr(att_mod, "_default", self.attempts)
        monkeypatch.setattr(sck_engine, "_engine", None)
        self.engine = sck_engine.install(
            self.attempts, commit=a._sck_commit_requested, closed=a._sck_card_closed,
            fill_started=a._sck_fill_started, submit=lambda fn, *args: _done(fn(*args)),
            filler=self._filler, card_factory=self._factory, front=lambda h: None)

    def _filler(self, hwnd, service, password, selector):
        self.fills.append(password)
        return types.SimpleNamespace(outcome="filled", reason="", late=None)

    def _factory(self, attempt, service, edit):
        class C(card_mod.SckCard):
            def _native_hwnd(self): return 0xBEEF
        return C(attempt.attempt_id, service, client_id=attempt.client_id, client_name=attempt.client_name,
                 portal=attempt.portal, kind=attempt.kind, identity=attempt.identity, edit=edit,
                 win=_FakeWin(), locator=_FakeLoc())

    def close(self):
        self.engine.close_all()
        spin()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # helpers
    def client(self, pan, name="Fict Client", pw="Old#Pw0"):
        return self.db.add_client(values={self.pk: pan, self.name: name, self.pwd: pw}, notes="",
                                  service_ids=[self.sid, self.sid2], actor="t")

    def password(self, client_id):
        return (self.db.get_client(client_id) or {}).get("values", {}).get(self.pwd)

    def see(self, url, lines=(), hwnd=H, profile=None, portal="Fict Portal"):
        self.watcher.observe(types.SimpleNamespace(url=url, lines=list(lines), profile=profile or {},
                                                   result={}, portal=portal), hwnd)
        spin()

    def card(self):
        return next(iter(self.engine.cards.values()), None)

    def audit_holds(self, secret):
        return any(secret in str(row) for row in (self.db.get_audit_logs() or []))


@pytest.fixture
def rig(app, monkeypatch):
    r = Rig(monkeypatch)
    yield r
    r.close()


# ── extension mode (in-page card) ─────────────────────────────────────────────────────────────
def test_ext_fill_and_test_then_dashboard_saves_verified(rig):
    cid = rig.client("AAAAA1111A")
    rig.see(LOGIN, ["Invalid password"], profile={"pan": "AAAAA1111A"})
    shown = [p for p in rig.sent if p["type"] == "sck_failed_login"]
    assert shown and shown[-1]["client_id"] == cid
    rig.app._handle_sck_candidate({"service_id": rig.sid, "password": "New#Alpha1", "client_id": cid})
    rig.see(DASH, ["Dashboard"])
    assert rig.password(cid) == "New#Alpha1"
    assert rig.db.is_client_scc_verified(client_id=cid)
    assert not rig.audit_holds("New#Alpha1")


def test_ext_save_directly_saves_untested(rig):
    cid = rig.client("BBBBB2222B")
    rig.see(LOGIN, ["Invalid password"], profile={"pan": "BBBBB2222B"})
    rig.app._handle_sck_save_password({"service_id": rig.sid, "password": "New#Beta2", "client_id": cid})
    assert rig.password(cid) == "New#Beta2"
    assert not rig.db.is_client_scc_verified(client_id=cid)
    assert not rig.audit_holds("New#Beta2")


def test_ext_logged_in_wording_saves_without_a_dashboard_link(rig):
    cid = rig.client("CCCCC3333C")
    rig.see(QLOGIN, ["Invalid password"], profile={"pan": "CCCCC3333C"}, portal="NoDash Portal")
    rig.app._handle_sck_candidate({"service_id": rig.sid2, "password": "New#Gamma3", "client_id": cid})
    rig.see("https://q.example.test/home", ["Welcome back"], portal="NoDash Portal")
    assert rig.password(cid) == "New#Gamma3"


def test_ext_card_closed_on_dashboard_saves(rig):
    cid = rig.client("DDDDD4444D")
    rig.see(LOGIN, ["Invalid password"], profile={"pan": "DDDDD4444D"})
    rig.app._handle_sck_candidate({"service_id": rig.sid, "password": "New#Delta4", "client_id": cid})
    rig.app._handle_sck_widget_closed({"service_id": rig.sid, "reason": "dashboard"})
    assert rig.password(cid) == "New#Delta4"


def test_ext_after_a_wrong_retry_the_password_that_worked_is_saved(rig):
    cid = rig.client("EEEEE5555E")
    rig.see(LOGIN, ["Invalid password"], profile={"pan": "EEEEE5555E"})
    rig.app._handle_sck_candidate({"service_id": rig.sid, "password": "Wrong#1", "client_id": cid})
    rig.see(LOGIN, ["Loading"])
    rig.see(LOGIN, ["Invalid password"], profile={"pan": "EEEEE5555E"})
    rig.app._handle_sck_candidate({"service_id": rig.sid, "password": "Right#2", "client_id": cid})
    rig.see(DASH, ["Dashboard"])
    assert rig.password(cid) == "Right#2"


def test_ext_pencil_edit_then_save_directly_saves(rig):
    cid = rig.client("IIIII9999I")
    rig.app._handle_sck_edit_requested({"service_id": rig.sid, "client_id": cid, "portal": "Fict Portal"})
    rig.app._handle_sck_save_password({"service_id": rig.sid, "password": "New#India9", "client_id": cid})
    assert rig.password(cid) == "New#India9"


# ── OS mode (docked desktop card) ─────────────────────────────────────────────────────────────
def test_os_fill_and_test_then_dashboard_saves_and_closes(rig):
    rig.mode[0] = "os"
    cid = rig.client("FFFFF6666F")
    rig.see(LOGIN, ["Invalid password"], hwnd=BROWSER, profile={"pan": "FFFFF6666F"})
    card = rig.card()
    assert card is not None
    card.pwd.setText("New#Fox6")
    card.fill_btn.click()
    spin()
    assert rig.fills == ["New#Fox6"]
    rig.see(DASH, ["Dashboard"], hwnd=BROWSER)
    spin(1800)                                  # the card shows "saved" for 1.5 s, then closes
    assert rig.password(cid) == "New#Fox6"
    assert rig.db.is_client_scc_verified(client_id=cid)
    assert not rig.engine.cards
    assert not rig.audit_holds("New#Fox6")


def test_os_save_directly_saves(rig):
    rig.mode[0] = "os"
    cid = rig.client("GGGGG7777G")
    rig.see(LOGIN, ["Invalid password"], hwnd=BROWSER, profile={"pan": "GGGGG7777G"})
    card = rig.card()
    assert card is not None
    card.pwd.setText("New#Golf7")
    card.save_btn.click()
    spin(1800)
    assert rig.password(cid) == "New#Golf7"
    assert not rig.db.is_client_scc_verified(client_id=cid)


def test_os_unknown_id_creates_the_client_with_the_password(rig):
    rig.mode[0] = "os"
    profile = {"pan": "HHHHH8888H", "company_name": "Hotel Pvt Ltd"}
    rig.see(LOGIN, ["Invalid password"], hwnd=BROWSER, profile=profile)
    card = rig.card()
    assert card is not None and card.kind == "new_client"
    card.pwd.setText("New#Hotel8")
    card.fill_btn.click()
    spin()
    rig.see(DASH, ["Dashboard"], hwnd=BROWSER, profile=profile)
    spin(1800)
    created = rig.db.get_client_by_pan("HHHHH8888H")
    assert created is not None
    assert rig.password(created["id"]) == "New#Hotel8"
    assert not rig.audit_holds("New#Hotel8")
