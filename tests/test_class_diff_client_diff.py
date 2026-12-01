"""
SDIS pre-dev: the client diff (tools/pre_dev/class_diff/client_diff.py) - one page link, two clients,
compared on two vectors (node changes, value changes) - and the page structure file it feeds
(page_structure.py), the picker's data. Fictional fixtures only.

The fixture: a dashboard with a name (a value), a list of notice lines, a column of return cards, and a
Pay button. Client B has one more notice line, one more card, a banner no other part of the page looks
like, and a disabled Pay button.
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "pre_dev" / "class_diff"))

import client_diff as cd  # noqa: E402
import page_structure  # noqa: E402
import snapshot_diff as sd  # noqa: E402

PAGE = "fictional.example/dashboard"
PERIODS = ["Apr 2026", "May 2026", "Jun 2026", "Jul 2026"]


def _read(name, notices, cards, banner=False, pay_disabled=False, dy=0):
    n = [{"parent": -1, "type_name": "Group", "name": "", "cls": "page", "rect": [0, dy, 1000, 1400]},
         {"parent": 0, "type_name": "Text", "name": "Taxpayer dashboard", "cls": "title", "rect": [50, 10 + dy, 400, 30]},
         {"parent": 0, "type_name": "Group", "name": "", "cls": "who", "rect": [50, 50 + dy, 600, 30]}]
    n += [{"parent": 2, "type_name": "Text", "name": "Legal name", "cls": "lbl", "rect": [50, 55 + dy, 150, 20]},
          {"parent": 2, "type_name": "Text", "name": name, "cls": "val", "rect": [210, 55 + dy, 300, 20]}]
    n.append({"parent": 0, "type_name": "Group", "name": "", "cls": "notices",
              "rect": [50, 100 + dy, 600, 10 + 25 * notices]})
    box = len(n) - 1
    for i in range(notices):
        n.append({"parent": box, "type_name": "Text", "name": f"Notice {i + 1}: return pending for {PERIODS[i]}",
                  "cls": "line", "rect": [55, 105 + 25 * i + dy, 500, 20]})
    top = 120 + 25 * notices
    if banner:
        n.append({"parent": 0, "type_name": "Group", "name": "", "cls": "banner", "rect": [700, 100 + dy, 250, 60]})
        b = len(n) - 1
        n.append({"parent": b, "type_name": "Text", "name": "Pay your dues", "cls": "", "rect": [710, 105 + dy, 200, 20]})
        n.append({"parent": b, "type_name": "Hyperlink", "name": "Pay now", "cls": "", "rect": [710, 130 + dy, 100, 20]})
    for c in range(cards):
        y = top + 90 * c + dy
        n.append({"parent": 0, "type_name": "Group", "name": "", "cls": "card", "rect": [50, y, 400, 80]})
        k = len(n) - 1
        n += [{"parent": k, "type_name": "Text", "name": "Period", "cls": "lbl", "rect": [60, y + 5, 100, 20]},
              {"parent": k, "type_name": "Text", "name": PERIODS[c], "cls": "val", "rect": [170, y + 5, 150, 20]},
              {"parent": k, "type_name": "Text", "name": "ARN", "cls": "lbl", "rect": [60, y + 35, 100, 20]},
              {"parent": k, "type_name": "Text", "name": f"AA19{c}{len(name)}0000{c}", "cls": "val",
               "rect": [170, y + 35, 200, 20]}]
    n.append({"parent": 0, "type_name": "Button", "name": "Pay", "cls": "btn", "disabled": pay_disabled,
              "rect": [50, top + 90 * cards + 20 + dy, 90, 30]})
    return {"page": PAGE, "title": "T", "docs": [n]}


def _comp(read, session):
    ap = sd.AnchorPage(PAGE, session, "chrome")
    ap.add(read, "+0.0s", quiet_before=False)
    return sd.comp_record(ap)


A_READ = _read("Asha Traders", notices=2, cards=3)
B_READ = _read("Bharat Steel Works", notices=3, cards=4, banner=True, pay_disabled=True)


def _diff(a_read=A_READ, b_read=B_READ):
    a, b = cd.Side(_comp(a_read, "s1"), "A"), cd.Side(_comp(b_read, "s2"), "B")
    return a, b, cd.diff(a, b)


def _text(side, k):
    return side.fl[k]["text"]


def _change(side, d, text):
    hits = [c for c in d["changes"] if c["side"] == side.name and text in (side.fl[c["k"]]["text"] or "")]
    assert len(hits) == 1, (text, [(c["what"], side.fl[c["k"]]["text"]) for c in d["changes"]])
    return hits[0]


# ---------------------------------------------------------------- vector 2: values

def test_a_value_that_differs_is_a_value_row_with_its_label():
    a, b, d = _diff()
    rows = [v for v in d["values"] if v["a"] == "Asha Traders"]
    assert len(rows) == 1
    assert rows[0]["b"] == "Bharat Steel Works" and rows[0]["label"] == "Legal name" and rows[0]["prop"] == "text"


def test_card_values_say_which_card_they_sit_in():
    a, b, d = _diff()
    arn = [v for v in d["values"] if v["a"].startswith("AA19")]
    assert arn and all(v["where"] and "card" in v["where"] for v in arn)
    assert not any(v["a"] == "Taxpayer dashboard" for v in d["values"]), "the same text is no value change"


# ---------------------------------------------------------------- vector 1 -> repetition finders

def test_one_more_notice_line_is_more_of_the_same_by_same_shape_siblings():
    a, b, d = _diff()
    c = _change(b, d, "Notice 3")
    assert c["what"] == "only on B" and c["verdict"] == cd.REPEAT
    assert c["count"] == {"B": 3, "A": 2}


def test_one_more_card_is_more_of_the_same_with_both_counts():
    a, b, d = _diff()
    extra = [c for c in d["changes"] if c["side"] == "B" and c["what"] == "only on B"
             and any(_text(b, t) == "Jul 2026" for t in b.texts_in(c["k"]))]
    assert len(extra) == 1, "the fourth card is one block, not five nodes"
    c = extra[0]
    assert c["verdict"] == cd.REPEAT and c["count"] == {"B": 4, "A": 3}


def test_a_banner_nothing_repeats_goes_to_the_page_structure():
    a, b, d = _diff()
    c = [c for c in d["changes"] if c["side"] == "B" and b.fl[c["k"]]["cls"] == "banner"][0]
    assert c["verdict"] == cd.STRUCTURE
    st = [s for s in d["structure"] if s["block"] == cd.shape(b.fl[c["k"]])]
    assert sorted(s["type"] for s in st) == ["Hyperlink", "Text"], "its text nodes, for the picker"
    assert all(s["why"] == "only on one client" for s in st)


def test_a_disabled_button_is_a_property_change_no_repeat_explains():
    a, b, d = _diff()
    props = [c for c in d["changes"] if c["what"] == cd.PROPERTY]
    assert len(props) == 1 and _text(a, props[0]["k"]) == "Pay" and "disabled" in props[0]["detail"]
    assert props[0]["verdict"] == cd.STRUCTURE
    assert [s["why"] for s in d["structure"] if s["type"] == "Button"] == [cd.PROPERTY]


def test_a_section_unlike_its_siblings_is_not_more_of_the_same():
    """cards.find_groups can put unlike page sections in one sibling group: the banner shares it with
    the cards, but has neither their shape nor their structure."""
    a, b, d = _diff()
    assert any(r["kind"] == "sibling group" and any(b.fl[m]["cls"] == "banner" for m in r["members"])
               for r in b.repeats), "the fixture keeps the trap"
    banner = [c for c in d["changes"] if c["side"] == "B" and b.fl[c["k"]]["cls"] == "banner"][0]
    assert banner["verdict"] == cd.STRUCTURE


def test_nodes_pushed_down_by_an_extra_line_did_not_move():
    a, b, d = _diff()
    assert not [c for c in d["changes"] if c["what"] == cd.MOVED], "every shift is explained by the extra notice / card"


def test_a_page_scrolled_for_one_client_is_not_a_move():
    _, _, d0 = _diff()
    _, _, d1 = _diff(b_read=_read("Bharat Steel Works", notices=3, cards=4, banner=True, pay_disabled=True, dy=-500))
    strip = [(c["side"], c["k"], c["what"], c["verdict"]) for c in d0["changes"]]
    assert [(c["side"], c["k"], c["what"], c["verdict"]) for c in d1["changes"]] == strip


def test_a_box_that_kept_its_right_edge_only_resized():
    assert not cd._moved((100, 10, 200, 20), (60, 10, 240, 20)), "right edge stayed: it grew to the left"
    assert cd._moved((100, 10, 200, 20), (60, 10, 200, 20))


def test_same_page_is_no_change_at_all():
    _, _, d = _diff(b_read=A_READ)
    assert d["changes"] == [] and d["values"] == [] and d["structure"] == []


# ---------------------------------------------------------------- the structure file

def test_structure_file_grows_keeps_picks_and_holds_no_values(tmp_path):
    a, b, d = _diff()
    rec = page_structure.load(PAGE, tmp_path)
    assert page_structure.merge(rec, d["structure"], "s1 vs s2", ["unknown", "unknown"])["added"] == 3
    page_structure.set_picked(rec, [rec["nodes"][0]["id"]])
    page_structure.save(rec, tmp_path)
    rec = page_structure.load(PAGE, tmp_path)
    again = page_structure.merge(rec, d["structure"], "s3 vs s2", ["unknown"])
    assert again == {"added": 0, "seen again": 3, "total": 3}
    assert sum(n["picked"] for n in rec["nodes"]) == 1, "a pick survives a later comparison"
    page_structure.save(rec, tmp_path)
    raw = page_structure.path_for(PAGE, tmp_path).read_text(encoding="utf-8")
    for value in ("Bharat", "Asha", "AA19"):
        assert value not in raw, "the structure file holds no client values"


def test_main_writes_the_page_and_the_structure_file(tmp_path, monkeypatch, capsys):
    fa, fb = tmp_path / "comp_s1__x.json", tmp_path / "comp_s2__x.json"
    fa.write_text(json.dumps(_comp(A_READ, "s1")), encoding="utf-8")
    fb.write_text(json.dumps(_comp(B_READ, "s2")), encoding="utf-8")
    monkeypatch.setattr(page_structure, "OUT", tmp_path)
    monkeypatch.setattr(cd.render, "check_out", lambda out: None)
    out = tmp_path / "diff.html"
    assert cd.main([str(fa), "--out", str(out)]) == 0, "auto: the other session of the same link"
    said = capsys.readouterr().out
    assert "comp_s2__x.json" in said and "Bharat" not in said, "the console prints counts only"
    assert page_structure.path_for(PAGE, tmp_path).exists()
    html = out.read_text(encoding="utf-8")
    data = json.loads(re.search(r"^const D = (.*);$", html, re.M).group(1))
    assert data["page"] == PAGE and len(data["values"]) == len(cd.diff(cd.Side(_comp(A_READ, "s1"), "A"),
                                                                      cd.Side(_comp(B_READ, "s2"), "B"))["values"])
    assert "http://" not in html and "https://" not in html


def test_same_inputs_same_bytes():
    a, b, d = _diff()
    h1 = cd.build_html(a, b, d)
    a2, b2, d2 = _diff()
    assert cd.build_html(a2, b2, d2) == h1


# ---------------------------------------------------------------- the views window and the page map

def test_views_window_runs_the_client_diff_before_the_page_map(tmp_path):
    import views_ui
    names = [v[0] for v in views_ui.VIEWS]
    assert names.index(views_ui.CLIENT_DIFF) < names.index(views_ui.PAGE_MAP), "the page map shows what the diff added"
    by = {v[0]: v for v in views_ui.VIEWS}
    f, o = tmp_path / "comp_a.json", tmp_path / "comp_b.json"
    assert views_ui.command(by[views_ui.CLIENT_DIFF], f)[-1] == str(f), "auto: no --other"
    assert views_ui.command(by[views_ui.CLIENT_DIFF], f, "65", o)[-2:] == ["--other", str(o)]
    assert "--other" not in views_ui.command(by[views_ui.PAGE_MAP], f, None, o), "client_diff.py only"
    assert "diff_" in views_ui.CLEAR_PREFIXES and not any(p.startswith("structure") for p in views_ui.CLEAR_PREFIXES)


def test_compare_with_offers_the_other_comp_pages_of_the_same_link(tmp_path):
    import views_ui
    mk = lambda name, page: (tmp_path / name).write_text(json.dumps({"comp_page": True, "page": page}), encoding="utf-8")
    mk("comp_1.json", PAGE)
    mk("comp_2.json", PAGE)
    mk("comp_3.json", "fictional.example/other")
    files = [tmp_path / n for n in ("comp_1.json", "comp_2.json", "comp_3.json")]
    assert views_ui.same_link(files[0], files) == [files[1]]


def test_page_map_marks_the_structure_nodes(tmp_path):
    import comp_map
    a, b, d = _diff()
    rec = page_structure.load(PAGE, tmp_path)
    page_structure.merge(rec, d["structure"], "s1 vs s2", ["unknown"])
    page_structure.set_picked(rec, [n["id"] for n in rec["nodes"] if n["type"] == "Text"])
    page_structure.save(rec, tmp_path)
    html, s = comp_map.build(_comp(B_READ, "s2"), "fixture.json", structure_dir=tmp_path)
    assert s["structure"] == 3 and s["picked"] == 1, "banner text and link, and the Pay button"
    _, s_a = comp_map.build(_comp(A_READ, "s1"), "fixture.json", structure_dir=tmp_path)
    assert s_a["structure"] == 1, "client A never showed the banner, but has the Pay button"
