"""
Lean Sync G, rollout steps 1-2 (docs/Blueprint/sync-lean-g0-gatekeeper-design.md): one writer
thread per database; callers block and get the result or the job's own exception; nesting runs
inline; master -> raw order only; a dead writer thread is restarted and the in-flight job fails;
after three restarts in five minutes the writer stops. Sealing and sync apply run on it.
"""
import sqlite3
import threading
import time

import pytest

from sera_db import gatekeeper
from sera_db.common import DatabaseError


def _opener(path):
    def open_():
        conn = sqlite3.connect(str(path), isolation_level=None, check_same_thread=True)
        conn.execute("CREATE TABLE IF NOT EXISTS t (v INTEGER)")
        return conn
    return open_


@pytest.fixture
def gate(tmp_path):
    events = []
    g = gatekeeper.Gatekeeper({"master": _opener(tmp_path / "m.db"), "raw": _opener(tmp_path / "r.db")},
                              on_event=lambda *e: events.append(e))
    g.events = events
    yield g
    g.close()


def _count(gate, name="master"):
    return gate.run(name, lambda c: c.execute("SELECT COUNT(*) FROM t").fetchone()[0])


def test_a_write_commits_and_returns_on_the_writer_thread(gate):
    me = threading.current_thread()
    seen = gate.write("master", lambda c: (c.execute("INSERT INTO t VALUES (1)"), threading.current_thread())[1])
    assert seen is not me and seen.name == "sera-db-writer-master"
    assert _count(gate) == 1


def test_the_jobs_own_exception_reaches_the_caller_and_nothing_is_kept(gate):
    def bad(c):
        c.execute("INSERT INTO t VALUES (1)")
        raise ValueError("constraint")
    with pytest.raises(ValueError, match="constraint"):
        gate.write("master", bad)
    assert _count(gate) == 0
    gate.write("master", lambda c: c.execute("INSERT INTO t VALUES (2)"))   # the writer goes on
    assert _count(gate) == 1


def test_jobs_run_in_the_order_they_were_queued(gate):
    order = []
    threads = [threading.Thread(target=lambda i=i: gate.write("master", lambda c: order.append(i)))
               for i in range(20)]
    for t in threads:
        t.start()
        time.sleep(0.002)
    for t in threads:
        t.join()
    assert sorted(order) == list(range(20)) and len(order) == 20


def test_nesting_on_the_same_database_runs_inline_in_the_same_transaction(gate):
    def outer(c):
        c.execute("INSERT INTO t VALUES (1)")
        gate.write("master", lambda c2: c2.execute("INSERT INTO t VALUES (2)"))
        raise ValueError("roll back both")
    with pytest.raises(ValueError):
        gate.write("master", outer)
    assert _count(gate) == 0


def test_master_may_wait_on_raw_but_raw_may_not_wait_on_master(gate):
    got = gate.write("master", lambda c: gate.write("raw", lambda r: r.execute("INSERT INTO t VALUES (1)").rowcount))
    assert got == 1
    with pytest.raises(RuntimeError, match="master -> raw"):
        gate.write("raw", lambda r: gate.write("master", lambda c: None))


def test_a_dead_writer_fails_its_job_and_the_next_job_restarts_it(gate):
    with pytest.raises(DatabaseError, match="writer stopped"):
        gate.write("master", lambda c: (_ for _ in ()).throw(SystemExit(3)))
    assert gate.write("master", lambda c: c.execute("INSERT INTO t VALUES (1)").rowcount) == 1
    assert gate.events == [("restarted", "master", "the writer thread had stopped")]


def test_after_three_restarts_in_five_minutes_the_writer_stops(gate):
    die = lambda c: (_ for _ in ()).throw(KeyboardInterrupt())    # noqa: E731
    for _ in range(4):
        with pytest.raises(DatabaseError):
            gate.write("master", die)
    with pytest.raises(gatekeeper.WriterStopped, match="Restart Sera"):
        gate.write("master", lambda c: None)
    assert [e[0] for e in gate.events] == ["restarted", "restarted", "restarted", "stopped"]
    assert gate.writers["master"].stopped
    assert gate.write("raw", lambda c: 7) == 7                     # the other database is fine


def test_restarts_spread_over_more_than_five_minutes_do_not_stop_it(tmp_path):
    clock = [0.0]
    w = gatekeeper.Writer("master", _opener(tmp_path / "m.db"), clock=lambda: clock[0])
    for _ in range(8):
        with pytest.raises(DatabaseError):
            w.submit(lambda c: (_ for _ in ()).throw(SystemExit()))
        clock[0] += 200.0
    assert w.submit(lambda c: 1) == 1 and not w.stopped
    w.close()


def test_a_posted_job_is_not_queued_twice_while_it_waits(gate):
    release = threading.Event()
    gate.post("master", lambda c: release.wait(5))                 # keeps the writer busy
    ran = []
    j1 = gate.post("master", lambda c: ran.append(1), key="seal")
    j2 = gate.post("master", lambda c: ran.append(2), key="seal")
    assert j1 is j2
    release.set()
    assert j1.done.wait(5)
    j3 = gate.post("master", lambda c: ran.append(3), key="seal")  # the first one ran: queue again
    assert j3.done.wait(5) and ran == [1, 3]


def test_a_failed_posted_job_is_reported(tmp_path):
    errors = []
    g = gatekeeper.Gatekeeper({"master": _opener(tmp_path / "m.db")},
                              on_post_error=lambda name, e: errors.append((name, str(e))))
    job = g.post("master", lambda c: (_ for _ in ()).throw(ValueError("locked")))
    assert job.done.wait(5) and errors == [("master", "locked")]
    g.close()


# ---------------------------------------------------------------- SeraDatabase (steps 1-2)

def _office_db(tmp_path):
    from tests.test_sync_status_panel_ui import _office_db as make
    return make(tmp_path)


def _live(db):
    from sera_sync import identity as sync_identity
    dev = "c" * 32
    for opener in (db._connect, db._connect_raw):
        with opener() as conn:
            for k, v in (("device_id", dev), ("stream_id", "d" * 16)):
                conn.execute("INSERT INTO _sync_meta(key, value) VALUES (?, ?) "
                             "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (k, v))
    db.set_sync_mode("live")
    return sync_identity


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="DPAPI is Windows-only")
def test_seals_run_on_the_writer_and_a_busy_writer_never_loses_one(tmp_path, monkeypatch):
    import database
    db = _office_db(tmp_path)
    _live(db)
    gate = db._gatekeeper()
    seal_threads = []
    real = database.SeraDatabase._seal_one

    def spy(self, which, timeout, conn=None):
        seal_threads.append(threading.current_thread().name)
        return real(self, which, timeout, conn)
    monkeypatch.setattr(database.SeraDatabase, "_seal_one", spy)

    db.set_setting("g_test_1", "1")
    assert seal_threads and set(seal_threads) == {"sera-db-writer-master"}
    with db._connect() as c:
        assert c.execute("SELECT COUNT(*) FROM _sync_pending").fetchone()[0] == 0

    # The writer is busy (a long apply): the write returns after the 0.25 s wait, the seal stays
    # queued and runs once the writer is free.
    release = threading.Event()
    gate.post("master", lambda c: release.wait(10))
    t0 = time.monotonic()
    db.set_setting("g_test_2", "2")
    waited = time.monotonic() - t0
    assert waited < 2.0
    with db._connect() as c:
        assert c.execute("SELECT COUNT(*) FROM _sync_pending").fetchone()[0] > 0
    release.set()
    db.flush_writes()
    with db._connect() as c:
        assert c.execute("SELECT COUNT(*) FROM _sync_pending").fetchone()[0] == 0
        keys = [r[0] for r in c.execute("SELECT row_key FROM _sync_changes WHERE tbl = 'app_settings'")]
    assert any("g_test_2" in k for k in keys)
    db.close()


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="DPAPI is Windows-only")
def test_the_off_switch_seals_on_the_committing_thread(tmp_path, monkeypatch):
    import database
    monkeypatch.setattr(database, "LEAN_GATEKEEPER", False)
    db = _office_db(tmp_path)
    _live(db)
    db.set_setting("g_test_off", "1")
    assert db._gate is None
    with db._connect() as c:
        assert c.execute("SELECT COUNT(*) FROM _sync_pending").fetchone()[0] == 0


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="DPAPI is Windows-only")
def test_a_big_write_returns_fully_sealed(tmp_path):
    """The 0.25 s is how long a write waits for its seal to START (the old lock wait): a seal that
    takes longer still finishes before the write returns, as when it ran on the caller's thread."""
    db = _office_db(tmp_path)
    _live(db)
    with db._connect() as conn:
        conn.executemany(
            "INSERT INTO clients (notes, is_archived, created_at, updated_at, client_id_token) "
            "VALUES ('n', 0, '2026-12-05T10:00:00Z', '2026-12-05T10:00:00Z', ?)",
            [(f"G-{i:05d}",) for i in range(1500)])
    with db._connect() as c:
        assert c.execute("SELECT COUNT(*) FROM _sync_pending").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM _sync_changes WHERE tbl = 'clients'").fetchone()[0] >= 1500
    db.close()
