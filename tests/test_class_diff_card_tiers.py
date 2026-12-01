"""
SDIS pre-dev: exact and slight variants among the cards of a record set (tools/pre_dev/class_diff/card_tiers.py).

Fictional fixtures only: the node lists are built in this file.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "pre_dev" / "class_diff"))

import card_tiers  # noqa: E402
import shape_map  # noqa: E402


def _page(n_cards=6, extra_button=(), drop_date=(), link_for_button=(), shift_status=(), bare=()):
    """A column of cards: a head (period), fields ('Status:' + word, 'Filed on:' + date) and a Download button.
    extra_button: cards with a second button. drop_date: cards without the date. link_for_button: cards whose
    button is a link. shift_status: cards whose status word sits 20 px further right. bare: cards with no date
    and no button (still in shape_map's set, but well off the template)."""
    doc = []

    def add(parent, typ, rect, cls="", name=""):
        doc.append({"parent": parent, "type_name": typ, "rect": rect, "cls": cls, "name": name})
        return len(doc) - 1

    root = add(-1, "Group", [0, 0, 800, 300 * n_cards + 20], "page")
    for c in range(n_cards):
        y = 10 + 300 * c
        card = add(root, "Group", [10, y, 700, 280], "card")
        head = add(card, "Group", [20, y + 10, 300, 40], "head")
        add(head, "Text", [30, y + 15, 120, 20], name=f"A.Y. 20{20 + c}-{21 + c}")
        fields = add(card, "Group", [20, y + 60, 300, 120], "fields")
        add(fields, "Text", [30, y + 65, 100, 20], name="Status:")
        sx = 160 if c in shift_status else 140
        add(fields, "Text", [sx, y + 65, 100, 20], name=("Processed", "Filed", "Verified", "Pending")[c % 4])
        add(fields, "Text", [30, y + 95, 100, 20], name="Filed on:")
        if c not in drop_date and c not in bare:
            add(fields, "Text", [140, y + 95, 100, 20], name=f"0{c % 9 + 1}/07/2026")
        if c in bare:
            continue
        acts = add(card, "Group", [20, y + 200, 300, 40], "acts")
        add(acts, "Hyperlink" if c in link_for_button else "Button", [30, y + 205, 80, 30], name="Download")
        if c in extra_button:
            add(acts, "Button", [120, y + 205, 80, 30], name="View more")
    return doc


def _set(doc, **kw):
    sets = [s for s in card_tiers.tier_page(shape_map.page_containers(doc), **kw) if s["tail"].endswith("card")]
    assert len(sets) == 1
    return sets[0]


def _tier_of_card(s, pos):
    card = s["cards"][pos]
    return next(v["tier"] for v in s["variants"] if card in v["cards"])


def test_identical_cards_are_one_exact_variant():
    s = _set(_page())
    assert len(s["variants"]) == 1
    assert s["counts"] == {"exact": 6, "slight": 0, "off": 0}
    assert s["kept"] == sorted(s["cards"])
    assert s["variants"][0]["score"] == 100.0


def test_an_extra_button_is_a_slight_variant_with_the_extra_named():
    s = _set(_page(extra_button=(4,)))
    assert s["counts"] == {"exact": 5, "slight": 1, "off": 0}
    v = next(v for v in s["variants"] if v["tier"] == "slight")
    assert v["cards"] == [s["cards"][4]]
    assert v["diff"]["extra"] == [{"kind": "button", "path": "Group.acts / Button"}]
    assert v["diff"]["missing"] == [] and v["score"] == round(100 * (1 - 1 / 7), 1)


def test_two_cards_alike_in_their_difference_share_one_variant():
    s = _set(_page(drop_date=(1, 3)))
    assert len(s["variants"]) == 2
    slight = next(v for v in s["variants"] if v["tier"] == "slight")
    assert slight["cards"] == [s["cards"][1], s["cards"][3]]
    assert [m["kind"] for m in slight["diff"]["missing"]] == ["text"]


def test_a_button_that_became_a_link_is_one_kind_change():
    s = _set(_page(link_for_button=(2,)))
    v = next(v for v in s["variants"] if v["cards"] == [s["cards"][2]])
    assert [(k["from"], k["to"]) for k in v["diff"]["kind"]] == [("button", "link")]
    assert v["diff"]["kind"][0]["path"] == "Group.acts / Button"
    assert v["diff"]["missing"] == [] and v["diff"]["extra"] == []
    assert v["tier"] == "slight"


def test_a_moved_leaf_is_slight_but_keeps_full_score():
    s = _set(_page(shift_status=(5,)))
    v = next(v for v in s["variants"] if v["cards"] == [s["cards"][5]])
    assert v["tier"] == "slight" and v["score"] == 100.0
    assert [m["by"] for m in v["diff"]["moved"]] == [[20, 0]]


def test_within_tolerance_is_still_exact():
    s = _set(_page(shift_status=(5,)), tol=25)
    assert s["counts"]["exact"] == 6


def test_a_card_far_off_the_template_is_filtered_out():
    s = _set(_page(bare=(3,)))
    assert len(s["cards"]) == 6, "shape_map keeps the card in the set"
    assert _tier_of_card(s, 3) == "off"
    off = next(v for v in s["variants"] if v["tier"] == "off")
    assert off["score"] == round(100 * (1 - 2 / 6), 1)
    assert s["cards"][3] not in s["kept"] and len(s["kept"]) == 5


def test_slight_min_decides_slight_or_off():
    doc = _page(extra_button=(4,))
    assert _tier_of_card(_set(doc, slight_min=90.0), 4) == "off"
    assert _tier_of_card(_set(doc, slight_min=80.0), 4) == "slight"


def test_main_variant_is_the_biggest_even_when_it_is_not_first():
    s = _set(_page(drop_date=(0,)))
    main = s["variants"][s["main"]]
    assert len(main["cards"]) == 5 and s["cards"][0] not in main["cards"]


def test_drawing_marks_each_leaf_and_the_missing_box():
    s = _set(_page(extra_button=(4,), drop_date=(1,), shift_status=(5,)))
    by_card = {v["cards"][0]: v for v in s["variants"]}
    extra = by_card[s["cards"][4]]["draw"]
    assert [b[4] for b in extra["leaves"]].count("extra") == 1 and extra["missing"] == []
    assert extra["w"] == 700 and extra["h"] == 280
    miss = by_card[s["cards"][1]]["draw"]
    assert miss["missing"] == [[130, 95, 100, 20]], "the main card's date box, relative to its card"
    assert {b[4] for b in miss["leaves"]} == {"same"}
    moved = by_card[s["cards"][5]]["draw"]
    assert [b[4] for b in moved["leaves"]].count("moved") == 1


def test_shape_map_sets_carry_tiers_and_the_html_has_the_diff_tab():
    doc = _page(extra_button=(4,))
    pc = shape_map.page_containers(doc)
    inf = shape_map.infer(pc)
    s = next(s for s in inf["sets"] if s["tail"].endswith("card"))
    assert s["tiers"]["counts"] == {"exact": 5, "slight": 1, "off": 0}
    html = shape_map.build_html(pc, inf, {})
    assert 'id="tab-diff"' in html and 'id="view-diff"' in html and "renderDiffTab" in html
    assert html == shape_map.build_html(pc, shape_map.infer(pc), {})
    assert shape_map.infer(pc, match=False)["sets"][0]["tiers"] is None


def test_output_has_no_page_text_and_is_deterministic(tmp_path, monkeypatch):
    doc = _page(extra_button=(4,), drop_date=(1,))
    src = tmp_path / "page.json"
    src.write_text(json.dumps({"docs": [doc]}), encoding="utf-8")
    monkeypatch.setattr(card_tiers.render, "PRE_DEV_OUT", tmp_path / "out")
    monkeypatch.setattr(card_tiers.render, "check_out", lambda out: None)
    monkeypatch.setattr(card_tiers.render, "REPO", tmp_path)
    assert card_tiers.main([str(src)]) == 0
    first = (tmp_path / "out" / "card_tiers_page.json").read_bytes()
    assert card_tiers.main([str(src)]) == 0
    assert (tmp_path / "out" / "card_tiers_page.json").read_bytes() == first
    body = first.decode("utf-8")
    for word in ("Status:", "Filed on:", "Processed", "Download", "View more", "07/2026", "A.Y."):
        assert word not in body
