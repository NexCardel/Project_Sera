"""
SDIS pre-dev: maxPage (tools/pre_dev/class_diff/max_page.py) - one picker page per link, folded from every
client's capture (progress.md 6.11). Fictional fixtures only.

The fixture: a dashboard with a name (a value), a column of return cards, and a Pay button. Variations:
a two-line banner (a small extra beside paired nodes: inline), and a refund section of twelve texts (by
itself another screen's worth: a new backend variant).
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "pre_dev" / "class_diff"))

import max_page as mpg  # noqa: E402
import snapshot_diff as sd  # noqa: E402

PAGE = "fictional.example/dashboard"
PERIODS = ["Apr 2026", "May 2026", "Jun 2026", "Jul 2026", "Aug 2026"]
REFUND = ["Refund status", "Refund amount", "Refund date", "Bank account", "Mode", "Reference",
          "Issued by", "Order number", "Adjusted", "Interest", "Remarks", "Updated"]


def _read(name, cards, banner=False, refund=False, dy=0, pay=True):
    n = [{"parent": -1, "type_name": "Group", "name": "", "cls": "page", "rect": [0, dy, 1000, 2000]},
         {"parent": 0, "type_name": "Text", "name": "Taxpayer dashboard", "cls": "title", "rect": [50, 10 + dy, 400, 30]},
         {"parent": 0, "type_name": "Group", "name": "", "cls": "who", "rect": [50, 50 + dy, 600, 30]},
         {"parent": 2, "type_name": "Text", "name": "Legal name", "cls": "lbl", "rect": [50, 55 + dy, 150, 20]},
         {"parent": 2, "type_name": "Text", "name": name, "cls": "val", "rect": [210, 55 + dy, 300, 20]}]
    if banner:
        n.append({"parent": 0, "type_name": "Group", "name": "", "cls": "banner", "rect": [700, 50 + dy, 250, 60]})
        b = len(n) - 1
        n.append({"parent": b, "type_name": "Text", "name": "Pay your dues", "cls": "", "rect": [710, 55 + dy, 200, 20]})
        n.append({"parent": b, "type_name": "Hyperlink", "name": "Pay now", "cls": "", "rect": [710, 80 + dy, 100, 20]})
    top = 120
    for c in range(cards):
        y = top + 90 * c + dy
        n.append({"parent": 0, "type_name": "Group", "name": "", "cls": "card", "rect": [50, y, 400, 80]})
        k = len(n) - 1
        n += [{"parent": k, "type_name": "Text", "name": "Period", "cls": "lbl", "rect": [60, y + 5, 100, 20]},
              {"parent": k, "type_name": "Text", "name": PERIODS[c], "cls": "val", "rect": [170, y + 5, 150, 20]},
              {"parent": k, "type_name": "Text", "name": "ARN", "cls": "lbl", "rect": [60, y + 35, 100, 20]},
              {"parent": k, "type_name": "Text", "name": f"AA19{c}{len(name)}0000{c}", "cls": "val",
               "rect": [170, y + 35, 200, 20]}]
    y = top + 90 * cards + dy
    if refund:
        n.append({"parent": 0, "type_name": "Group", "name": "", "cls": "refund", "rect": [500, top + dy, 450, 400]})
        r = len(n) - 1
        n.append({"parent": r, "type_name": "Group", "name": "", "cls": "refund-body", "rect": [500, top + dy, 450, 400]})
        rb = len(n) - 1
        for i, t in enumerate(REFUND):
            n.append({"parent": rb, "type_name": "Text", "name": t, "cls": f"rf{i}",
                      "rect": [510, top + 5 + 30 * i + dy, 200, 20]})
    if pay:
        n.append({"parent": 0, "type_name": "Button", "name": "Pay", "cls": "btn", "rect": [50, y + 20, 90, 30]})
    return {"page": PAGE, "title": "T", "docs": [n]}


def _rec(read, session):
    ap = sd.AnchorPage(PAGE, session, "chrome")
    ap.add(read, "+0.0s", quiet_before=False)
    return sd.comp_record(ap)


def _cap(session, name="Asha Traders", cards=3, clients=True, **kw):
    return mpg.Capture(_rec(_read(name, cards, **kw), session), session, sessions_are_clients=clients)


def _fold(*caps):
    mp = mpg.empty(PAGE)
    outs = [mpg.fold(mp, c) for c in caps]
    return mp, outs


def _by_label(v, label):
    return [n for n in v["nodes"] if n["label"] == label]


# ---------------------------------------------------------------- repeats

def test_cards_fold_to_one_generalized_card():
    mp, outs = _fold(_cap("s1", cards=3), _cap("s2", name="Bharat Steel Works", cards=5))
    v = mp["variants"][0]
    cards = [n for n in v["nodes"] if n.get("card")]
    assert len(cards) == 1, "3 cards and 5 cards are one generalized card"
    assert cards[0]["card"]["copies"] == 5
    assert outs[1]["inline"] == 0 and outs[1]["loose"] == 0, "more cards is no extra"


# ---------------------------------------------------------------- dynamic nodes

def test_small_extra_goes_inline_and_is_optional():
    mp, outs = _fold(_cap("s1"), _cap("s2", name="Bharat Steel Works", banner=True))
    v = mp["variants"][0]
    assert len(mp["variants"]) == 1
    inline = [n for n in v["nodes"] if n["how"] == "inline"]
    assert len(inline) == 3 and outs[1]["inline"] == 3          # the banner group, its text, its link
    assert all(n["seen"] == 1 and v["of"] == 2 for n in inline)
    title = _by_label(v, "Taxpayer dashboard")
    assert title and title[0]["seen"] == 2


def test_lacking_node_is_optional():
    mp, _ = _fold(_cap("s1", banner=True), _cap("s2", name="Bharat Steel Works"))
    v = mp["variants"][0]
    opt = [n for n in v["nodes"] if n["seen"] < v["of"]]
    assert {n["type"] for n in opt} == {"Group", "Text", "Hyperlink"}
    fr = mpg.frontend(mp)
    assert sum(1 for n in fr["main"]["nodes"] if n["optional"]) == 3


def test_superset_capture_becomes_the_base_drawing():
    mp, outs = _fold(_cap("s1"), _cap("s2", name="Bharat Steel Works", banner=True, dy=40))
    v = mp["variants"][0]
    assert v["base"] == "s2" and outs[1]["base"] == 1
    title = _by_label(v, "Taxpayer dashboard")[0]
    assert title["box"][1] == 10 and "at" not in title       # boxes against the page's first node
    mp2, outs2 = _fold(_cap("s2", name="Bharat Steel Works", banner=True), _cap("s1"))
    assert mp2["variants"][0]["base"] == "s2" and outs2[1]["base"] == 0


def test_inline_extra_hangs_on_an_anchor_until_a_base_takes_it():
    mp, _ = _fold(_cap("s1"), _cap("s2", name="Bharat Steel Works", banner=True, pay=False))
    v = mp["variants"][0]
    ban = [n for n in v["nodes"] if n["how"] == "inline"]
    assert ban and all("at" in n and "box" not in n for n in ban), "s2 lacks the Pay button: not a base"
    bx = mpg.boxes(v)
    assert all(bx[n["id"]] for n in ban)
    mpg.fold(mp, _cap("s3", name="Chitra Foods", banner=True))           # holds everything: the new base
    assert v["base"] == "s3" and all("box" in n and "at" not in n for n in ban)


# ---------------------------------------------------------------- variants

def test_new_section_makes_a_backend_variant_and_a_next_page():
    mp, outs = _fold(_cap("s1"), _cap("s2", name="Bharat Steel Works", refund=True))
    assert outs[1]["new variant"] is True and len(mp["variants"]) == 2
    fr = mpg.frontend(mp)
    assert len(fr["next"]) == 1
    nxt = fr["next"][0]
    assert sum(1 for n in nxt["nodes"] if n["text"]) == len(REFUND)
    assert nxt["attach"] and nxt["attach"][0]["texts"] == len(REFUND)
    main_fronts = {n["front"] for n in fr["main"]["nodes"]}
    v1 = mp["variants"][1]
    shared = [n for n in v1["nodes"] if n["front"] in main_fronts]
    assert len(shared) == len(mp["variants"][0]["nodes"]), "the variant's other nodes keep the main page's ids"


def test_capture_fits_the_variant_it_matches():
    mp, outs = _fold(_cap("s1"), _cap("s2", name="Bharat Steel Works", refund=True),
                     _cap("s3", name="Chitra Foods", refund=True, cards=2))
    assert outs[2]["variant"] == 1 and outs[2]["new variant"] is False
    assert mp["variants"][1]["of"] == 2 and mp["variants"][0]["of"] == 1


def test_main_page_plus_section_and_more_becomes_the_variants_base():
    mp, outs = _fold(_cap("s1"), _cap("s2", name="Bharat Steel Works", refund=True, pay=False),
                     _cap("s3", name="Chitra Foods", refund=True, banner=True))
    assert outs[2]["variant"] == 1 and outs[2]["base"] == 1 and outs[2]["inline"] == 4   # the banner, and the Pay button s2 lacked
    assert mp["variants"][1]["base"] == "s3" and len(mp["variants"]) == 2


def _variant_from(mp, cap):
    """A backend variant made by hand from a capture (fold() would fold a small extra in, not split)."""
    v0 = mp["variants"][0]
    pl = mpg.plan(mpg.flat(v0), cap.fl)
    return mpg._new_variant(mp, mpg._as_cap(cap), pl, v0)


def test_a_variant_that_is_no_longer_another_screen_folds_back():
    mp, _ = _fold(_cap("s1"))
    _variant_from(mp, _cap("s2", name="Bharat Steel Works", banner=True))
    assert len(mp["variants"]) == 2
    assert mpg.fold_back(mp) == [1] and len(mp["variants"]) == 1
    v = mp["variants"][0]
    assert v["of"] == 2 and sum(1 for n in v["nodes"] if n["how"] == "inline") == 3


# ---------------------------------------------------------------- picks and reading

def _front(v, label):
    """The frontend id of the value beside a label (the next text node)."""
    nodes = v["nodes"]
    i = next(k for k, n in enumerate(nodes) if n["label"] == label)
    return next(n["front"] for n in nodes[i + 1:] if n["h"])


def test_pick_is_proved_and_read_per_variant():
    mp, _ = _fold(_cap("s1"), _cap("s2", name="Bharat Steel Works", cards=4))
    v = mp["variants"][0]
    f_name = _front(v, "Legal name")
    f_arn = _front(v, "ARN")
    assert mpg.pick(mp, f_name, "name")["saved"] and mpg.pick(mp, f_arn, "arn")["saved"]
    r = mpg.read(mp, _cap("s9", name="Dev Exports", cards=2))
    assert r["variant"] == 0
    assert r["fields"]["name"] == "Dev Exports"
    assert r["fields"]["arn"] == ["AA1901100000", "AA1911100001"], "a card slot reads every copy"


def test_pick_no_variant_holds_is_not_saved():
    mp, _ = _fold(_cap("s1"))
    r = mpg.pick(mp, "f999", "nothing")
    assert r["saved"] is False and mp["picks"] == []


def test_pick_follows_a_fold_back():
    mp, _ = _fold(_cap("s1"))
    v1 = _variant_from(mp, _cap("s2", name="Bharat Steel Works", banner=True))
    main = {x["front"] for x in mp["variants"][0]["nodes"]}
    f = next(n["front"] for n in v1["nodes"] if n["h"] and n["front"] not in main)
    assert mpg.pick(mp, f, "dues")["saved"]
    assert set(mp["picks"][0]["map"]) == {"1"} and mp["picks"][0]["report"] == {"0": "absent"}
    mpg.fold_back(mp)
    mpg.remap(mp)
    assert set(mp["picks"][0]["map"]) == {"0"} and mp["picks"][0]["report"] == {}


def test_page_that_fits_no_variant_reads_nothing():
    mp, _ = _fold(_cap("s1"))
    f = next(n["front"] for n in mp["variants"][0]["nodes"] if n["h"] and "Group.who" in n["path"])
    assert mpg.pick(mp, f, "label")["saved"]
    r = mpg.read(mp, _cap("s9", name="Dev Exports", refund=True))
    assert r["variant"] is None and r["fields"] == {} and "fits no variant" in r["why"]


# ---------------------------------------------------------------- privacy and determinism

def test_no_client_values_are_stored(tmp_path):
    mp, _ = _fold(_cap("s1"), _cap("s2", name="Bharat Steel Works", banner=True))
    blob = json.dumps(mp)
    for value in ("Asha Traders", "Bharat Steel Works", "AA19"):
        assert value not in blob
    assert "Legal name" in blob, "a text two clients show alike is a label"


def test_unknown_clients_never_make_labels():
    mp, _ = _fold(_cap("s1", clients=False), _cap("s2", name="Asha Traders", clients=False))
    assert not any(n["label"] for n in mp["variants"][0]["nodes"]), "two sessions may be one client"


def test_same_captures_same_bytes(tmp_path):
    def run(folder):
        mp, _ = _fold(_cap("s1"), _cap("s2", name="Bharat Steel Works", refund=True), _cap("s3", banner=True))
        return mpg.save(mp, folder).read_bytes()
    assert run(tmp_path / "a") == run(tmp_path / "b")


def test_view_page_holds_the_frontend(tmp_path):
    mp, _ = _fold(_cap("s1"), _cap("s2", name="Bharat Steel Works", refund=True))
    html = mpg.build_html(mp)
    assert "Next page" in html and "Bharat Steel Works" not in html
