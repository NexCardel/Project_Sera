"""The catalog page's moment and looks: max_page.away_from_fullest (which nodes a capture showed at
another moment of its visit) and picker.looks (render.py's draw decisions for each node)."""

import tests.sdisv2_fixtures as fx  # noqa: F401 - sets SDISV2_DATA_DIR first

from tools.SDISv2.engine import max_page as mpg
from tools.SDISv2.engine import picker


def _e(parent, seen):
    return {"parent": parent, "seen": seen}


def test_away_is_judged_at_the_fullest_moment_not_the_last():
    # snapshots 0-1: the dashboard (3 nodes); snapshot 2: a smaller logout screen (2 nodes)
    fl = [_e(-1, [[0, 2]]),             # 0 page root, always there
          _e(0, [[0, 1]]), _e(0, [[0, 1]]),   # 1, 2 dashboard
          _e(0, [[2, 2]])]              # 3 logout message
    assert mpg.away_from_fullest(fl, [0, 1, 2, 3]) == {3}


def test_a_container_with_something_on_screen_is_not_away():
    fl = [_e(-1, [[0, 1]]), _e(-1, [[0, 1]]),
          _e(-1, [[2, 2]]),             # 2: its own run missed the moment (its key changed)...
          _e(2, [[0, 2]])]              # 3: ...but its child was on screen
    assert mpg.away_from_fullest(fl, [0, 1, 2, 3]) == set()


def test_no_seen_runs_means_nothing_is_away():
    assert mpg.away_from_fullest([{"parent": -1}, {"parent": 0}], [0, 1]) == set()


def test_seen_as_follows_the_capture_that_gave_the_box():
    node = {"away": True}
    mpg._seen_as(node, {"node": {"rect": [0, 0, 5, 5]}})
    assert "away" not in node
    mpg._seen_as(node, {"node": {"rect": [0, 0, 5, 5], "away": True}})
    assert node["away"] is True


def test_looks_innermost_text_wins_and_away_does_not_steal_it():
    # Hyperlink "Dashboard" > Group > Text "Dashboard": only the Text draws, as a link
    v = {"nodes": [
        {"id": "a", "parent": "", "type": "50005", "ctype": 50005},
        {"id": "b", "parent": "a", "type": "50026", "ctype": 50026},
        {"id": "c", "parent": "b", "type": "50020", "ctype": 50020},
        {"id": "d", "parent": "", "type": "50000", "ctype": 50000},           # a button...
        {"id": "e", "parent": "d", "type": "50020", "ctype": 50020, "away": True},   # ...whose text left
    ]}
    bx = {"a": [0, 0, 100, 30], "b": [0, 0, 100, 20], "c": [5, 5, 80, 16], "d": [0, 40, 60, 24], "e": [5, 44, 40, 16]}
    txt = {"a": "Dashboard", "c": "Dashboard", "d": "Go", "e": "Gone"}
    lk = picker.looks(v, bx, txt)
    assert not lk["a"]["tx"] and lk["c"]["tx"] and lk["c"]["ln"]
    assert lk["a"]["nt"] == 1 and lk["c"]["tn"] == "Text"
    # on the page the button draws its own text and its look; the away child keeps the look it had then
    assert lk["d"]["tx"] and lk["d"]["bx"] and lk["d"]["tn"] == "Button"
    assert lk["e"]["tx"]
