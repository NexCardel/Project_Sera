"""
SDISv2: the UIA render (tools/SDISv2/engine/render.py). Fictional fixtures only, built in this file.
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.SDISv2.engine import render  # noqa: E402


def _section(docs):
    html, _ = render.build(docs, {"kind": "read", "page": "fictional.example/p", "title": "T",
                                  "browser": "edge", "source": "fixture.json", "label": ""})
    m = re.search(r"^const D = (.*);$", html, re.M)
    return json.loads(m.group(1))["docs"][0]


# an open dropdown: its option list floats over the page text under it (the "Report" line)
OPEN_COMBO = [[
    {"parent": -1, "type_name": "Group", "rect": [0, 0, 400, 300]},
    {"parent": 0, "type_name": "ComboBox", "rect": [10, 10, 200, 30], "name": "Quarter 3"},
    {"parent": 1, "type_name": "List", "rect": [10, 40, 200, 80]},
    {"parent": 2, "type_name": "ListItem", "rect": [12, 42, 196, 26], "name": "Quarter 1"},
    {"parent": 2, "type_name": "ListItem", "rect": [12, 68, 196, 26], "name": "Quarter 2"},
    {"parent": 2, "type_name": "ListItem", "rect": [12, 94, 196, 26], "name": "Quarter 3", "cls": "active"},
    {"parent": 0, "type_name": "Text", "rect": [12, 70, 150, 20], "name": "Report"},
    # a closed select whose chosen value is a Text under Groups (no List): the value still draws
    {"parent": 0, "type_name": "ComboBox", "rect": [250, 10, 100, 30], "name": "English selected"},
    {"parent": 7, "type_name": "Group", "rect": [250, 10, 100, 30]},
    {"parent": 8, "type_name": "Text", "rect": [252, 14, 60, 20], "name": "English"},
]]


def test_open_dropdown_options_are_not_drawn_the_combo_shows_its_value():
    sec = _section(OPEN_COMBO)
    texts = {e["k"]: e["txt"] for e in sec["els"] if e["kind"] == "text"}
    assert texts == {1: "Quarter 3", 6: "Report", 9: "English"}
    assert not [e for e in sec["els"] if e["k"] in (2, 3, 4, 5)], "no text and no box for the option list"
    why = {n["i"]: n["why"] for n in sec["nodes"]}
    assert all(why[i] == "dropdown option list (not drawn)" for i in (2, 3, 4, 5))
    assert len(sec["nodes"]) == 10, "the options stay in the node list"
    assert render._overlaps(sec["els"]) == 0


def test_standalone_list_outside_combobox_still_draws():
    doc = [[
        {"parent": -1, "type_name": "Group", "rect": [0, 0, 400, 300]},
        {"parent": 0, "type_name": "List", "rect": [10, 10, 200, 80]},
        {"parent": 1, "type_name": "ListItem", "rect": [12, 12, 196, 26], "name": "Row 1", "cls": "active"},
        {"parent": 1, "type_name": "ListItem", "rect": [12, 42, 196, 26], "name": "Row 2"},
    ]]
    sec = _section(doc)
    texts = {e["k"]: e["txt"] for e in sec["els"] if e["kind"] == "text"}
    assert texts == {2: "Row 1", 3: "Row 2"}
    assert [e["k"] for e in sec["els"] if e["kind"] == "box"] == [2]
