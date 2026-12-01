"""
tests/test_sdis_short_keys.py - node keys are short IDs; the full path is kept aside (core/sdis/keys.py).
Fictional pages only.
"""

import json

from core.sdis import keys
from core.sdis.align import shape

GROUP, TEXT = 50026, 50020


def _node(parent, ctype, name="", cls="", id=""):
    return {"parent": parent, "ctype": ctype, "type_name": {GROUP: "Group", TEXT: "Text"}[ctype],
            "name": name, "cls": cls, "id": id, "rect": [0, 0, 10, 10]}


def _page():
    return {"docs": [[_node(-1, GROUP, cls="page"), _node(0, GROUP, cls="card wide", id="main"),
                      _node(1, TEXT, "Name"), _node(1, TEXT, "Value")]]}


def _paths(flat):
    return [keys.path_of(e["key"]) for e in flat]


def test_keys_are_short_and_their_paths_are_the_full_address():
    flat = keys.flatten(_page())
    assert all(len(e["key"]) == 8 and " / " not in e["key"] for e in flat)
    assert _paths(flat) == ["D1 / Group.page[1]", "D1 / Group.page[1] / Group#main.card wide[1]",
                            "D1 / Group.page[1] / Group#main.card wide[1] / Text[1]",
                            "D1 / Group.page[1] / Group#main.card wide[1] / Text[2]"]
    assert shape(flat[3]) == "D1 / Group.page / Group#main.card wide / Text"


def test_the_same_path_gets_the_same_key_in_another_process():
    first = [e["key"] for e in keys.flatten(_page())]
    keys.PATHS.clear()                                  # a fresh process: nothing registered
    assert [e["key"] for e in keys.flatten(_page())] == first


def test_a_path_table_rebuilds_every_path_in_a_fresh_reader():
    flat = keys.flatten(_page())
    rec = {"comp_page": True, "nodes": [{"key": e["key"]} for e in flat],
           "paths": keys.path_table(e["key"] for e in flat)}
    want = _paths(flat)
    rec = json.loads(json.dumps(rec))
    keys.PATHS.clear()
    keys.adopt(rec)
    assert [keys.path_of(n["key"]) for n in rec["nodes"]] == want
    assert rec["paths"][flat[2]["key"]] == [flat[1]["key"], "Text[1]"]   # parent ID + own step


def test_an_old_comp_page_with_full_paths_gets_short_keys():
    flat = keys.flatten(_page())
    old = {"comp_page": True, "nodes": [{"key": keys.path_of(e["key"])} for e in flat]}
    keys.adopt(old)
    assert [n["key"] for n in old["nodes"]] == [e["key"] for e in flat]


def test_as_key_turns_a_saved_full_path_into_its_id():
    e = keys.flatten(_page())[2]
    assert keys.as_key(keys.path_of(e["key"])) == e["key"]
    assert keys.as_key(e["key"]) == e["key"]


def test_a_plain_path_string_is_its_own_path():
    assert keys.path_of("D1 / Text[1]") == "D1 / Text[1]"
    assert shape({"key": "D1 / Text[1]"}) == "D1 / Text"


def test_a_clash_gives_the_later_path_a_longer_id(monkeypatch):
    real = keys._hash_id
    monkeypatch.setattr(keys, "_hash_id", lambda p, n: "aaaaaaaa" if n == keys._ID_LEN else real(p, n))
    a, b = keys.short_key("D1 / Text[1]"), keys.short_key("D1 / Text[2]")
    assert a == "aaaaaaaa" and len(b) == keys._ID_LONG
    assert keys.path_of(a) == "D1 / Text[1]" and keys.path_of(b) == "D1 / Text[2]"
    keys.PATHS.pop("aaaaaaaa", None)
