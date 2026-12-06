"""SDISv2 tap: what SGT hands over is read, recorded, and its fields handed back; nothing raises to SGT."""
from datetime import datetime

import pytest

import tests.sdisv2_fixtures as fx

from tools.SDISv2 import published, publishing
from tools.SDISv2.reader import FieldReader
from tools.SDISv2.recording import ChangelogDayWriter
from tools.SDISv2.tap import SdisV2Tap

NOW = datetime(2026, 12, 5, 11, 0, 0)


@pytest.fixture(scope="module")
def local(tmp_path_factory):
    root = tmp_path_factory.mktemp("tap")
    c, _ = fx.itr_catalog(root / "catalog")
    p = root / published.LOCAL_FILE
    publishing.publish(c, local_file=p)
    c.close()
    return p


def _tap(tmp_path, docs, ms=20, **kw):
    kw.setdefault("browser_of", lambda h: "chrome")
    kw.setdefault("window_title", lambda h: "ITR")
    return SdisV2Tap(writer=ChangelogDayWriter(tmp_path / "cap"), read_nodes=lambda h: {"docs": docs, "ms": ms}, **kw)


def _docs():
    return fx.snapshots(fx.ITR_CAPTURES[1])[-1]["docs"]


def test_reads_records_and_hands_back(local, tmp_path):
    got, asked = [], []
    tap = _tap(tmp_path, _docs(), reader=FieldReader(source=local, log=False),
               client_of=lambda s: asked.append(s) or {"pan": "ABCDE1234F"},
               on_result=lambda *a: got.append(a))
    rec = tap.take(1, "sess", "Income Tax", fx.ITR_URL, "ITR status", now=NOW)
    assert rec["link"] == fx.ITR_LINK and rec["browser"] == "chrome"
    assert tap.stats["written"] == 1 and tap.stats["fields_read"] == 1
    assert asked == ["sess"] and len(got) == 1
    session, portal, link, res = got[0]
    assert (session, portal, link) == ("sess", "Income Tax", fx.ITR_LINK) and res["values"]
    assert (tmp_path / "cap" / "sdis_2026-12-05.jsonl").exists()


def test_drops_slow_empty_moved(tmp_path):
    tap = _tap(tmp_path, _docs(), ms=5000)
    assert tap.take(1, "s", "p", fx.ITR_URL, "t", now=NOW) is None and tap.stats["slow"] == 1
    tap = _tap(tmp_path, [[]])
    assert tap.take(1, "s", "p", fx.ITR_URL, "t", now=NOW) is None and tap.stats["empty"] == 1
    tap = _tap(tmp_path, _docs(), window_title=lambda h: "elsewhere")
    assert tap.take(1, "s", "p", fx.ITR_URL, "t", caption="ITR", now=NOW) is None and tap.stats["moved"] == 1
    assert not (tmp_path / "cap").exists()


def test_failures_are_counted_not_raised(local, tmp_path):
    def boom(h):
        raise RuntimeError("uia")
    tap = SdisV2Tap(writer=ChangelogDayWriter(tmp_path / "c"), read_nodes=boom)
    assert tap.take(1, "s", "p", fx.ITR_URL, "t", now=NOW) is None and tap.stats["failed"] == 1

    def bad_cb(*a):
        raise ValueError("sgt")
    tap = _tap(tmp_path, _docs(), reader=FieldReader(source=local, log=False), on_result=bad_cb,
               browser_of=lambda h: 1 / 0)
    rec = tap.take(1, "s", "Income Tax", fx.ITR_URL, "t", now=NOW)
    assert rec["browser"] == "" and tap.stats["read_failed"] == 1


def test_no_reader_or_no_fields(local, tmp_path):
    tap = _tap(tmp_path, _docs())
    assert tap.take(1, "s", "p", fx.ITR_URL, "t", now=NOW) and tap.stats["fields_read"] == 0
    got = []
    tap = _tap(tmp_path, _docs(), reader=FieldReader(source=local, log=False), on_result=lambda *a: got.append(a))
    tap.take(1, "s", "p", "https://example.com/other", "t", now=NOW)
    assert got == [] and tap.stats["fields_read"] == 0


def test_disabled_offer_is_a_no_op(tmp_path):
    tap = _tap(tmp_path, _docs(), enabled=False)
    tap.offer(1, "s", "p", fx.ITR_URL, "t")
    assert tap.stats["offered"] == 0 and tap._thread is None


def test_offer_runs_on_its_thread(tmp_path):
    import threading
    done = threading.Event()
    tap = _tap(tmp_path, _docs())     # recording on: with it off and no reader, offer() skips the page
    real = tap.take

    def take(*a, **k):
        r = real(*a, **k)
        done.set()
        return r
    tap.take = take
    tap.offer(1, "s", "p", fx.ITR_URL, "t")
    assert done.wait(10) and tap.stats["offered"] == 1
