"""nodeList (node_list.py): every node of a link, flat; a capture's node is the list's node when its nodeAddress
(above / under) agrees, else it is inserted right under the node above it in that capture."""

import json

import tests.sdisv2_fixtures as fx  # noqa: F401 - sets SDISV2_DATA_DIR first

from tools.SDISv2.engine import node_list as nlm


def _cap(*sigs, texts=None):
    """A flattened capture: one line per shape (Type or Type.cls), depth 0."""
    texts = texts or {}
    out = []
    for k, s in enumerate(sigs):
        t = texts.get(k, "")
        out.append({"sig": s, "type": s.split(".")[0], "cls": "", "aid": "", "depth": 0,
                    "th": nlm.mpg.text_hash(t), "text": t})
    return out


def _sigs(nl):
    return [e["sig"] for e in nl["nodes"]]


def _fold(*caps):
    nl = nlm.empty("example.test/page")
    reps = [nlm.fold(nl, c, f"c{k}") for k, c in enumerate(caps)]
    return nl, reps


def test_same_capture_twice_adds_nothing():
    c = _cap("Group", "Text", "Button", "Text")
    nl, reps = _fold(c, c)
    assert reps[1]["new"] == 0 and len(nl["nodes"]) == 4
    assert all(e["seen"] == [0, 1] for e in nl["nodes"])


def test_new_node_goes_right_under_the_node_above_it():
    nl, reps = _fold(_cap("Header", "Group", "Text", "Footer"),
                     _cap("Header", "Group", "Text", "Edit.extra", "Footer"))
    assert _sigs(nl) == ["Header", "Group", "Text", "Edit.extra", "Footer"]
    new = nl["nodes"][3]
    assert new["added_by"] == 1 and new["under"] == nl["nodes"][2]["nid"]
    assert reps[1]["new"] == 1


def test_new_node_placed_by_its_neighbour_not_its_tree_position():
    """A deeper node shows up between two top-level ones: it still sits right under its capture neighbour."""
    base = _cap("A", "B", "C")
    c2 = _cap("A", "B", "Deep", "C")
    c2[2]["depth"] = 7
    nl, _ = _fold(base, c2)
    assert _sigs(nl) == ["A", "B", "Deep", "C"]


def test_capture_lacking_an_optional_node_skips_it():
    nl, reps = _fold(_cap("A", "X", "B", "C", "D", "E"), _cap("A", "B", "C", "D", "E"))
    assert reps[1]["new"] == 0 and reps[1]["list skipped"] == 1
    x = nl["nodes"][1]
    assert x["sig"] == "X" and x["seen"] == [0]


def test_look_alike_rows_do_not_pull_the_cursor_away():
    """Repeated rows: a wrapper only this capture has must be new, not a jump to the same wrapper in a later row."""
    row = ["Header", "Icon", "Text", "Status", "Text"]
    base = _cap(*(row + ["Header", "Icon", "Text", "Wrap", "Status", "Text"] + ["Footer", "Link", "Text"]))
    c2 = _cap(*(["Header", "Icon", "Text", "Wrap", "Status", "Text"] + row + ["Footer", "Link", "Text"]))
    nl, reps = _fold(base, c2)
    assert reps[1]["new"] <= 2
    assert reps[1]["matched"] >= len(c2) - 2


def test_address_is_the_list_neighbours_and_history_is_kept():
    nl, _ = nlm.build_from_flats([(_cap("A", "B", "C"), "c0"), (_cap("A", "N", "B", "C"), "c1")])
    by = {e["sig"]: e for e in nl["nodes"]}
    assert by["B"]["address"] == [by["N"]["nid"], by["C"]["nid"]]
    assert [by["A"]["nid"], by["C"]["nid"]] in by["B"]["addresses"]      # where c0 had it
    assert [by["N"]["nid"], by["C"]["nid"]] in by["B"]["addresses"]      # where c1 had it


def test_json_keeps_no_text_and_html_is_written(tmp_path):
    nl, _ = _fold(_cap("Text", "Text", texts={0: "PAN ABCDE1234F", 1: "Name"}))
    for e in nl["nodes"]:
        e["address"] = [None, None]
    jp, hp = nlm.write(nl, {nlm.mpg.text_hash("Name"): "Name"}, tmp_path)
    blob = jp.read_text(encoding="utf-8")
    assert "ABCDE1234F" not in blob and "Name" not in blob
    assert json.loads(blob)["page"] == "example.test/page"
    assert "/*DATA*/null" not in hp.read_text(encoding="utf-8")


def test_build_folds_fullest_first():
    small, big = _cap("A", "C"), _cap("A", "B", "C")
    nl, _ = nlm.build_from_flats([(small, "small"), (big, "big")])
    assert nl["captures"][0]["label"] == "big"
    assert _sigs(nl) == ["A", "B", "C"] and all(e["added_by"] == 0 for e in nl["nodes"])


# ---------------------------------------------------------------- the page (to_page + render.py)

def _drawn(*nodes):
    """A flattened capture with boxes: (sig, rect, name, parent index)."""
    out = []
    for k, (sig, rect, name, parent) in enumerate(nodes):
        out.append({"sig": sig, "type": sig.split(".")[0], "type_name": sig.split(".")[0], "cls": "", "aid": "",
                    "depth": 0 if parent < 0 else 1, "th": nlm.mpg.text_hash(name), "text": name,
                    "nh": nlm.mpg.text_hash(name), "name": name, "vh": "", "value": "", "parent": parent,
                    "rect": rect, "ctype": None, "key": "", "required": False, "disabled": False,
                    "present": True, "active": False})
    return out


def _texts(*names):
    return {nlm.mpg.text_hash(n): n for n in names}


def test_page_of_one_capture_is_that_capture():
    c = _drawn(("Group", [0, 0, 400, 300], "", -1), ("Text", [10, 10, 100, 20], "Name", 0),
               ("Button", [10, 50, 80, 30], "Save", 0))
    nl, _ = _fold(c)
    doc = nlm.to_page(nl, _texts("Name", "Save"))
    assert [d["parent"] for d in doc] == [-1, 0, 0] and [d["depth"] for d in doc] == [0, 1, 1]
    assert [d["rect"] for d in doc] == [n["rect"] for n in c]
    assert [d["name"] for d in doc] == ["", "Name", "Save"]
    assert all(d["origin"] == "anchor" for d in doc)


def test_inserted_node_is_drawn_against_its_anchor_in_the_base_drawing():
    """The 2nd capture is drawn 50 px further right: the new node keeps its offset from the node above it."""
    base = _drawn(("Group", [0, 0, 400, 300], "", -1), ("Text", [10, 10, 100, 20], "A", 0),
                  ("Text", [10, 100, 100, 20], "B", 0))
    c2 = _drawn(("Group", [50, 0, 400, 300], "", -1), ("Text", [60, 10, 100, 20], "A", 0),
                ("Edit", [60, 40, 200, 24], "", 0), ("Text", [60, 100, 100, 20], "B", 0))
    nl, reps = _fold(base, c2)
    assert reps[1]["new"] == 1
    new = nl["nodes"][2]
    assert new["sig"] == "Edit" and new["at"]["anchor"] == nl["nodes"][1]["nid"]
    doc = nlm.to_page(nl, _texts("A", "B"))
    assert doc[2]["rect"] == [10, 40, 200, 24]
    assert doc[2]["parent"] == 0 and doc[2]["origin"] == "attached"
    assert doc[3]["rect"] == [10, 100, 100, 20]                    # base nodes keep the base boxes


def test_page_html_is_drawn_by_render(tmp_path):
    nl, _ = _fold(_drawn(("Group", [0, 0, 400, 300], "", -1), ("Text", [10, 10, 100, 20], "Name", 0),
                         ("Button", [10, 50, 80, 30], "Save", 0)))
    pp, summary = nlm.write_page(nl, _texts("Name", "Save"), tmp_path)
    html = pp.read_text(encoding="utf-8")
    assert pp.name.startswith("nodelist_page_") and "/*DATA*/null" not in html and "Save" in html
    s = summary["sections"][0]
    assert s["nodes"] == 3 and s["texts"] == 2 and s["boxes"] == 1


def test_parent_falls_back_to_depth_when_the_look_has_none():
    nl, _ = _fold(_cap("Group", "Text", "Text"))
    nl["nodes"][1]["depth"] = nl["nodes"][2]["depth"] = 1
    for e in nl["nodes"]:
        e["look"]["parent"] = None
    doc = nlm.to_page(nl, {})
    assert [d["parent"] for d in doc] == [-1, 0, 0]


def test_nodes_not_on_every_capture_are_seen_k_of_n_and_dimmed():
    base = _drawn(("Group", [0, 0, 400, 300], "", -1), ("Text", [10, 10, 100, 20], "A", 0),
                  ("Button", [10, 40, 100, 20], "Extra", 0), ("Text", [10, 100, 100, 20], "B", 0))
    c2 = _drawn(("Group", [0, 0, 400, 300], "", -1), ("Text", [10, 10, 100, 20], "A", 0),
                ("Text", [10, 100, 100, 20], "B", 0))
    nl, _ = _fold(base, c2)
    doc = nlm.to_page(nl, _texts("A", "Extra", "B"))
    assert [d["seen"] for d in doc] == ["2 of 2", "2 of 2", "1 of 2", "2 of 2"]
    assert [d["opt"] for d in doc] == [False, False, True, False]
    html, _ = nlm.build_page(nl, _texts("A", "Extra", "B"))
    sec = json.loads(html.split("const D = ", 1)[1].split("\n", 1)[0].rstrip(";"))["docs"][0]
    assert sorted((e["kind"], e.get("txt")) for e in sec["els"] if e.get("opt")) == [("box", None), ("text", "Extra")]
    assert sec["nodes"][2]["seen"] == "1 of 2" and sec["nodes"][2]["opt"] is True


def test_write_page_outline_uses_separate_file(tmp_path):
    nl, _ = _fold(_drawn(("Group", [0, 0, 400, 300], "", -1), ("Text", [10, 10, 100, 20], "Name", 0)))
    normal_p, _ = nlm.write_page(nl, _texts("Name"), tmp_path, outline=False)
    outline_p, _ = nlm.write_page(nl, _texts("Name"), tmp_path, outline=True)
    assert normal_p != outline_p
    assert normal_p.name.endswith(".html") and not normal_p.stem.endswith("_outline")
    assert outline_p.stem.endswith("_outline")
    assert normal_p.exists() and outline_p.exists()
