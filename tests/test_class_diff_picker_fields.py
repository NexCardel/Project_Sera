"""
SDIS pre-dev prototypes: the HTML picker (tools/pre_dev/class_diff/picker.py) and the fields.json tester
(fields_live.py). Fictional fixtures only (the dashboard of test_class_diff_max_page.py); the live capture
worker is replaced by a fake reader.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tools" / "pre_dev" / "class_diff", ROOT / "tests"):
    sys.path.insert(0, str(p))

import fields_live as fl  # noqa: E402
import max_page_serial as mps  # noqa: E402
import picker  # noqa: E402
from core.capture.reader import ReadResult  # noqa: E402
from test_class_diff_max_page import PAGE, PERIODS, _read, _rec  # noqa: E402


def _cap(session, name="Asha Traders", cards=3):
    return mps.SerialCapture(_rec(_read(name, cards), session), session, sessions_are_clients=True)


def _built():
    caps = [_cap("s1", cards=3), _cap("s2", name="Bharat Steel Works", cards=5)]
    return mps.build(caps, PAGE), caps


def _front(v, test):
    hits = [n for n in v["nodes"] if test(n, mps.chains(v)[n["front"]])]
    assert len(hits) == 1, len(hits)
    return hits[0]["front"]


def _doc(mp):
    v = mp["variants"][0]
    period = lambda nth: _front(v, lambda n, ch: ch == [f"record set #{nth} of 5"] and n["path"].endswith("Text.val[1]"))
    arn = _front(v, lambda n, ch: ch == ["record set #1 of 5"] and n["path"].endswith("Text.val[2]"))
    name = _front(v, lambda n, ch: n["path"].endswith("Group.who[1] / Text.val[1]"))
    return {"version": 1, "link": PAGE, "fields": [
        {"name": "t.period_2", "front": period(2), "cards": "this", "mcl": None, "tracker": None},
        {"name": "t.period", "front": period(1), "cards": "all", "mcl": None, "tracker": "period_label"},
        {"name": "t.arn", "front": arn, "cards": "all", "mcl": None, "tracker": "arn_number"},
        {"name": "t.name", "front": name, "cards": "this", "mcl": "Name", "tracker": "profile.name"}]}


# ---------------------------------------------------------------- the picker page

def test_picker_shows_real_texts_and_every_node():
    mp, caps = _built()
    d = picker.page_data(mp, caps)
    nodes = d["variants"][0]["nodes"]
    assert len(nodes) == len(mp["variants"][0]["nodes"]), "every node can be picked"
    texts = {n["x"] for n in nodes}
    assert "Taxpayer dashboard" in texts and "Bharat Steel Works" in texts, "the base client's own texts"
    assert all(n["b"] for n in nodes), "every node has a box"
    assert {n["ch"][0] for n in nodes if n["keyed"]} == {f"record set #{k} of 5" for k in range(1, 6)}


def test_picker_mask_hides_values_not_labels():
    mp, caps = _built()
    texts = {n["x"] for n in picker.page_data(mp, caps, mask=True)["variants"][0]["nodes"]}
    assert "Bharat Steel Works" not in texts, "a value only one client shows is hidden"
    assert not any(t.startswith("AA19") for t in texts), "ARNs differ per card: hidden"
    assert {"Period", "ARN", "Legal name"} <= texts, "texts repeated in every card, or shared by both clients, stay"


def test_picker_targets_join_tracker_sgt_and_mcl():
    mp, caps = _built()
    t = picker.page_data(mp, caps, mcl=["PAN", "Trade Name"])["targets"]
    keys = [x["key"] for x in t["tracker"]]
    assert keys[:6] == [k for k, _ in picker.TRACKER_COLUMNS]
    assert "dataset.form" in keys and "profile.pan" in keys, "SGT's own field names (sgt_fields.json)"
    assert t["mcl"] == ["PAN", "Trade Name"]


def test_picker_page_embeds_its_data():
    mp, caps = _built()
    html = picker.build_html(picker.page_data(mp, caps, fields={"fields": [{"name": "x", "front": "f1"}]}))
    assert "/*DATA*/null" not in html and '"name":"x"' in html
    assert "Download fields.json" in html


# ---------------------------------------------------------------- reading the fields

def test_this_card_and_every_card():
    mp, caps = _built()
    doc = _doc(mp)
    res = fl.resolve(mp, doc, caps[1])
    assert res["variant"] == 0 and not res["absent"]
    assert res["values"]["t.period_2"] == PERIODS[1]
    assert res["values"]["t.period"] == {k: PERIODS[k - 1] for k in range(1, 6)}
    assert res["values"]["t.name"] == "Bharat Steel Works"


def test_fewer_cards_give_fewer_rows():
    mp, _ = _built()
    doc = _doc(mp)
    small = _cap("s3", name="Chitra Agencies", cards=3)
    res = fl.resolve(mp, doc, small)
    assert set(res["values"]["t.period"]) == {1, 2, 3}
    out = fl.would_write(doc, res, portal="GST")
    assert out["mcl"] == {"Name": "Chitra Agencies"}
    assert [r["card"] for r in out["rows"]] == [1, 2, 3]
    assert all(r["profile.name"] == "Chitra Agencies" for r in out["rows"]), "a single value goes into every row"
    assert out["rows"][0]["dataset_key"].startswith("GST:UNKNOWN:")
    assert out["rows"][0]["dataset_key"] != out["rows"][1]["dataset_key"], "one dataset per card"


def test_page_of_another_link_is_skipped(capsys):
    mp, caps = _built()
    doc = dict(_doc(mp), link="other.example/page")

    class A:
        json = False
        log = False
    assert fl.run_one(doc, mp, caps[0], "t", A) == 2
    assert "skipped" in capsys.readouterr().out


def test_reads_merge_into_one_capture():
    r = _read("Asha Traders", 2)
    cap = fl.capture_from_reads([{"docs": r["docs"]}, {"docs": r["docs"]}], PAGE, "live_x", "chrome")
    assert cap.page == PAGE
    assert sum(1 for c in cap.cards.values() if c["repeat"] in mps.KEYED) == 2


def test_page_read_opens_the_lane_and_returns_its_result():
    class Fake:
        def __init__(self):
            self.asked, self.out = None, []

        def request(self, ctx):
            self.asked = ctx
            self.out.append(ReadResult(ctx=ctx, url_after="https://fictional.example/dashboard", scope_rule="document"))
            return "started"

        def results(self):
            out, self.out = self.out, []
            return out
    f = Fake()
    r = fl.page_read(f, 42, "T", wait=1)
    assert f.asked.hwnd == 42 and f.asked.reason == "frame"
    assert r.scope_rule == "document" and r.url_after.endswith("/dashboard")


def test_fields_json_round_trip(tmp_path):
    mp, _ = _built()
    p = tmp_path / "f.json"
    p.write_text(json.dumps(_doc(mp)), encoding="utf-8")
    assert len(fl.load_fields(p)["fields"]) == 4
    p.write_text("{}", encoding="utf-8")
    try:
        fl.load_fields(p)
    except ValueError:
        pass
    else:
        raise AssertionError("a file with no link and fields is refused")


# ---------------------------------------------------------------- --live with the recorder's reader

def _live(monkeypatch, tmp_path, shown_link, name="Chitra Agencies", cards=4):
    """main(--live --reader probe) on a fake browser: the recorder's reader returns the fixture page as raw
    nodes (a control-type number, no type name), the address bar shows shown_link."""
    import key_probe
    from tools.vsdc_uia_probe import CONTROL_TYPE_NAMES
    ctype = {v: k for k, v in CONTROL_TYPE_NAMES.items()}
    mp, _ = _built()
    (tmp_path / "mp.json").write_text(json.dumps(mp), encoding="utf-8")
    (tmp_path / "f.json").write_text(json.dumps(_doc(mp)), encoding="utf-8")
    raw = [[{k: v for k, v in dict(n, ctype=ctype[n["type_name"]]).items() if k != "type_name"} for n in d]
           for d in _read(name, cards)["docs"]]
    calls = []
    monkeypatch.setattr(fl, "find_window", lambda title, delay: (7, "T", "chrome"))
    monkeypatch.setattr(key_probe, "read_url", lambda hwnd: "https://" + shown_link)
    monkeypatch.setattr(key_probe, "read_keys", lambda hwnd, raw_view: calls.append(hwnd) or raw)
    rc = fl.main([str(tmp_path / "f.json"), "--maxpage", str(tmp_path / "mp.json"), "--live",
                  "--reads", "2", "--every", "0", "--json"])
    return rc, calls


def test_live_probe_reads_the_fields(monkeypatch, tmp_path, capsys):
    rc, calls = _live(monkeypatch, tmp_path, PAGE)
    out = capsys.readouterr().out
    assert rc == 0 and calls == [7, 7], out
    assert "recorder's reader" in out and "Chitra Agencies" in out and "fits no variant" not in out


def test_live_probe_reads_nothing_on_another_page(monkeypatch, tmp_path, capsys):
    rc, calls = _live(monkeypatch, tmp_path, "other.example/page")
    assert rc == 2 and calls == [], "the link is checked before the window is read"
    assert "nothing is read" in capsys.readouterr().out
