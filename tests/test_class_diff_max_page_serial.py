"""
SDIS pre-dev prototype: maxPage with SERIAL cards (tools/pre_dev/class_diff/max_page_serial.py). Every card is
kept and numbered, the client with the most cards is the base, a pick is one card's field. Fictional
fixtures only (the dashboard of test_class_diff_max_page.py).
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tools" / "pre_dev" / "class_diff", ROOT / "tests"):
    sys.path.insert(0, str(p))

import max_page as mpg  # noqa: E402
import max_page_serial as mps  # noqa: E402
from test_class_diff_max_page import PAGE, PERIODS, _read, _rec  # noqa: E402


def _cap(session, name="Asha Traders", cards=3, extra_in=None, **kw):
    read = _read(name, cards, **kw)
    if extra_in:
        read = _with_extra_row(read, extra_in)
    return mps.SerialCapture(_rec(read, session), session, sessions_are_clients=True)


def _with_extra_row(read, nth):
    """One more text row at the end of card nth (1-based), inserted in page order."""
    n = read["docs"][0]
    cards = [i for i, e in enumerate(n) if e["cls"] == "card"]
    k = cards[nth - 1]
    at = k + 5                                             # the card and its 4 texts
    y = n[k]["rect"][1]
    row = {"parent": k, "type_name": "Text", "name": "Late fee", "cls": "lbl", "rect": [60, y + 60, 100, 15]}
    for e in n[at:]:
        if e["parent"] >= at:
            e["parent"] += 1
    n.insert(at, row)
    return read


def _roots(v):
    return sorted((n for n in v["nodes"] if n.get("card") and n["card"]["repeat"] in mps.KEYED),
                  key=lambda n: n["card"]["nth"])


def _value_of(v, nth):
    """The front id of the period value of card nth."""
    ch = mps.chains(v)
    for n in v["nodes"]:
        if n["type"] == "Text" and n["h"] and ch[n["front"]] and ch[n["front"]][0].endswith(f"#{nth} of {n_copies(v)}") \
                and n["path"].endswith("Text.val[1]"):
            return n["front"]
    raise AssertionError(f"no value in card {nth}")


def n_copies(v):
    return _roots(v)[0]["card"]["copies"]


def test_every_card_is_kept_and_numbered():
    mp = mps.build([_cap("s1", cards=3)], PAGE)
    roots = _roots(mp["variants"][0])
    assert [r["card"]["nth"] for r in roots] == [1, 2, 3]
    assert all("{#%d}" % r["card"]["nth"] in r["path"] for r in roots)


def test_base_is_the_client_with_most_cards_whatever_the_order():
    small, big = _cap("s1", cards=3), _cap("s2", name="Bharat Steel Works", cards=5)
    for caps in ([small, big], [big, small]):
        mp = mps.build(list(caps), PAGE)
        v = mp["variants"][0]
        assert v["base"] == "s2"
        roots = _roots(v)
        assert len(roots) == 5
        assert [r["seen"] for r in roots] == [2, 2, 2, 1, 1], "cards 4 and 5: only the 5-card client"


def test_a_pick_reads_that_card_only():
    big = _cap("s2", name="Bharat Steel Works", cards=5)
    mp = mps.build([_cap("s1", cards=3), big], PAGE)
    v = mp["variants"][0]
    for nth in (1, 2, 5):
        assert mps.pick(mp, _value_of(v, nth), f"period {nth}")["saved"]
    r = mpg.read(mp, big)
    assert r["fields"] == {"period 1": PERIODS[0], "period 2": PERIODS[1], "period 5": PERIODS[4]}
    r = mpg.read(mp, _cap("s3", name="Chitra Agencies", cards=3))
    assert r["fields"] == {"period 1": PERIODS[0], "period 2": PERIODS[1]}
    assert r["absent"] == ["period 5"], "a client with 3 cards has no 5th"


def test_extra_row_in_one_card_does_not_slide_the_others():
    # the base (5 cards) lacks the row; the other client has it in its card 2 only
    mp = mps.build([_cap("s1", cards=4, extra_in=2), _cap("s2", name="Bharat Steel Works", cards=5)], PAGE)
    v = mp["variants"][0]
    assert v["base"] == "s2" and mp["folds"][1]["position shifts"] == 0
    extras = [n for n in v["nodes"] if n["how"] != "base"]
    assert len(extras) == 1 and mps.chains(v)[extras[0]["front"]] == ["record set #2 of 5"]
    lacking = {n["front"] for n in v["nodes"] if n["seen"] < 2 and n["how"] == "base"}
    assert {mps.chains(v)[f][0] for f in lacking} == {"record set #5 of 5"}, "only card 5 is optional"


def test_row_only_in_the_base_is_optional_in_that_card():
    mp = mps.build([_cap("s1", cards=4), _cap("s2", name="Bharat Steel Works", cards=4, extra_in=2)], PAGE)
    v = mp["variants"][0]
    opt = [n for n in v["nodes"] if n["seen"] < v["of"]]
    assert len(opt) == 1 and mps.chains(v)[opt[0]["front"]] == ["record set #2 of 4"]


def test_page_names_the_card_and_keeps_no_values():
    mp = mps.build([_cap("s1", cards=3)], PAGE)
    html = mps.build_html(mp)
    assert "record set #2 of 3" in html
    assert "max_page_serial.py pick" in html
    for val in PERIODS[:3] + ["Asha Traders"]:
        assert val not in html, "client values never reach the page"


# ---------------------------------------------------------------- only the comp page's main page is drawn

def _node(i, parent, pages, present=None, text=""):
    return {"id": i, "parent": parent, "depth": 0, "text": text, "pages": pages,
            "present_pages": pages if present is None else present, "present": True, "node": {}}


def test_main_page_is_the_page_with_most_snapshots():
    rec = {"pages": [{"page": 1, "snapshots": 2}, {"page": 2, "snapshots": 9}, {"page": 3, "snapshots": 9}]}
    assert mps.main_page(rec) == 2
    assert mps.main_page({"pages": [{"page": 1, "snapshots": 3}]}) is None


def test_main_page_only_keeps_that_page_and_reparents():
    nodes = [_node(0, -1, [1, 2]),                    # the window, on both pages
             _node(1, 0, [2]),                        # page 2 only (another screen)
             _node(2, 1, [1, 2], present=[2]),        # on page 1 too; its parent is not
             _node(3, 0, [1], text="Fictional value")]
    rec = {"nodes": nodes, "pages": [{"page": 1, "snapshots": 20}, {"page": 2, "snapshots": 1}]}
    out = mps.main_page_only(rec)
    assert [n["text"] for n in out["nodes"]] == ["", "", "Fictional value"]
    assert [n["parent"] for n in out["nodes"]] == [-1, 0, 0]     # node 2's parent skips the page-2 node
    assert [n["id"] for n in out["nodes"]] == [0, 1, 2]
    assert out["nodes"][1]["present"] is False                  # not there at page 1's last snapshot
    assert out["pages"] == [{"page": 1, "snapshots": 20}] and out["dropped_pages"] == [2]
    assert len(rec["nodes"]) == 4 and rec["nodes"][2]["parent"] == 1    # the stored record is untouched


def test_a_second_screen_is_left_out_of_the_capture():
    one = _rec(_read("Asha Traders", 3), "s1")
    plain = mps.SerialCapture(one, "s1", sessions_are_clients=True)
    n = len(one["nodes"])
    two = dict(one)
    two["nodes"] = [dict(e, pages=[1], present_pages=[1]) for e in one["nodes"]] + \
                   [dict(e, id=e["id"] + n, parent=(e["parent"] + n if e["parent"] >= 0 else -1),
                         pages=[2], present_pages=[2]) for e in one["nodes"]]
    two["pages"] = [{"page": 1, "snapshots": 10}, {"page": 2, "snapshots": 1}]
    both = mps.SerialCapture(two, "s1", sessions_are_clients=True)
    assert len(both.fl) == len(plain.fl) and both.n_cards == plain.n_cards
