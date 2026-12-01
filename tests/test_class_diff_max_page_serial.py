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
