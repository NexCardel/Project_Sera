"""One client's page wraps a part in one more container than another's: align.wrapper_shape and
max_page.pair (wrappers seen through) still pair that part, and nothing from another moment of a visit
takes a partner."""

import tests.sdisv2_fixtures as fx  # noqa: F401 - sets SDISV2_DATA_DIR first

from tools.SDISv2.engine import align as al
from tools.SDISv2.engine import max_page as mpg


def _e(key, parent, text="", rect=None, away=False):
    node = {"rect": rect, "ctype": None}
    if away:
        node["away"] = True
    return {"key": key, "parent": parent, "text": text, "type": "", "node": node}


def _menu(extra_wrapper: bool, away=False):
    """D2 / Group / [Group /] List / ListItem 'Home', ListItem 'Search'"""
    g = "D2 / 50026[1]"
    fl = [_e(g, -1, rect=[0, 0, 500, 40])]
    if extra_wrapper:
        fl.append(_e(g + " / 50026[1]", 0, rect=[0, 0, 500, 40]))
        g += " / 50026[1]"
    lst = g + " / 50008[1]"
    fl.append(_e(lst, len(fl) - 1, rect=[0, 0, 500, 40]))
    li = len(fl) - 1
    fl.append(_e(lst + " / 50007[1]", li, "Home", [0, 0, 100, 40], away))
    fl.append(_e(lst + " / 50007[2]", li, "Search", [100, 0, 100, 40], away))
    return fl


def test_wrapper_shape_folds_a_repeated_step():
    a = {"key": "D2 / 50026[1] / 50026[1] / 50026[2] / 50008[1]"}
    b = {"key": "D2 / 50026[1] / 50026[2] / 50008[1]"}
    assert al.shape(a) != al.shape(b)
    assert al.wrapper_shape(a) == al.wrapper_shape(b) == "D2 / 50026 / 50008"


def test_align_pairs_texts_under_an_extra_wrapper():
    fl, fp = _menu(False), _menu(True)
    pairs = al.align(fl, fp, lambda e: bool(e["text"]))
    assert {fl[i]["text"]: fp[j]["text"] for i, j in pairs.items()} == {"Home": "Home", "Search": "Search"}


def test_pair_sees_through_the_wrapper_both_ways():
    for a, b in ((_menu(False), _menu(True)), (_menu(True), _menu(False))):
        pairs = mpg.pair(a, b)
        texts = {a[i]["text"]: b[j]["text"] for i, j in pairs.items() if a[i]["text"]}
        assert texts == {"Home": "Home", "Search": "Search"}


def test_plan_adds_no_bare_wrapper():
    fv, fc = _menu(False), _menu(True)
    pl = mpg.plan(fv, fc)
    assert pl["blocks"] == []                          # the extra Group holds only paired nodes


def test_away_nodes_take_no_partner():
    a, b = _menu(False), _menu(False, away=True)
    pairs = mpg.pair(a, b)
    assert not any(a[i]["text"] for i in pairs)
