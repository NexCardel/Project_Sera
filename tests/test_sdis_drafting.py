"""
Tests for core/sdis/drafting.py: value typing, the shape grammar and spec drafting (moved here
from the removed SGT-I tests). Every PAN, GSTIN, Aadhaar, account and email value is fictional.
The key promise: every drafted spec passes the Core loader's own build + self-tests.
"""

import math
import re

import pytest

from core.sdis import drafting as d
from core.sgt.specs import specs
from core.sgt.specs.toolbox import c_gstin_checksum, ddmmyy_tail_date

BASE = [specs.BUILTIN_FIELDS_PATH]          # the shipped file only - no PC override in tests
PORTAL = "Example Portal"


# ── generic types ────────────────────────────────────────────────────────────────
def test_generic_type_for_every_kind():
    values = {"ABCDE1234F": "code", "test.user@example.test": "email", "+91 98765 43210": "phone",
              "12-Mar-1980": "date", "Yes": "yes/no", "18%": "percentage", "000123456789": "number",
              "HDFC0001234": "code", "1234 5678 9012": "number", "₹1,23,456.00": "amount",
              "Some free text here": "text"}
    assert {v: d.classify_type(v) for v in values} == values


def test_a_choice_pair_is_typed_from_its_method_not_its_text():
    # "Original" alone would classify as text; the page-map "choice" method settles it structurally.
    assert d.classify_type("Original", "choice") == "choice"
    assert d.classify_type("Original", "right") == "text"


def test_plain_decimal_is_a_number_not_an_amount():
    assert d.classify_type("3.14") == "number"


def test_empty_value_is_text():
    assert d.classify_type("") == "text"


# ── masked shape ─────────────────────────────────────────────────────────────────
def test_mask_shape_matches_the_blueprints_own_examples():
    assert d.mask_shape("ABCDE1234F") == "AAAAA9999A"          # 14.9
    assert d.mask_shape("1234 5678 9012") == "9999 9999 9999"  # 14.4 step 2


def test_mask_shape_replaces_every_letter_and_digit_and_nothing_else():
    for value in ("ABCDE1234F", "test.user@example.test", "+91 98765 43210", "₹1,23,456.00"):
        shape = d.mask_shape(value)
        assert len(shape) == len(value)
        for orig, masked in zip(value, shape):
            if orig.isalpha():
                assert masked == "A"
            elif orig.isdigit():
                assert masked == "9"
            else:
                assert masked == orig

# ── generalisation into one pattern ──────────────────────────────────────────────
def test_ten_identical_pan_shapes_generalise_to_the_exact_pan_regex():
    pans = ["ABCDE1234F", "PQRSX9876K", "ZZYYX0001A", "MNBVC5678L", "QWERT2345Y",
            "ASDFG6789H", "LKJHG3456T", "POIUY8901R", "TREWQ4567E", "GHJKL0123N"]
    grammar = d.induce_shape_grammar([d.mask_shape(p) for p in pans])
    assert grammar.pattern == r"^[A-Za-z]{5}\d{4}[A-Za-z]$"    # a lone run of length 1 has no {1}
    assert grammar.n == 10
    assert grammar.exceptions == 0
    for p in pans:
        assert re.match(grammar.pattern, p)


def test_aadhaar_shaped_values_generalise_with_the_grouping_spaces_kept():
    values = ["1234 5678 9012", "9999 0000 1111", "4567 8912 3456"]
    grammar = d.induce_shape_grammar([d.mask_shape(v) for v in values])
    sp = re.escape(" ")
    assert grammar.pattern == f"^\\d{{4}}{sp}\\d{{4}}{sp}\\d{{4}}$"
    assert all(re.match(grammar.pattern, d.mask_shape(v)) for v in values)
    assert grammar.exceptions == 0


def test_varying_run_length_becomes_a_range_not_a_fixed_count():
    # An account number container where clients have 11 or 12 digit accounts.
    accounts = ["12345678901", "123456789012", "123456789012", "12345678901", "123456789012"]
    grammar = d.induce_shape_grammar([d.mask_shape(a) for a in accounts])
    assert grammar.pattern == r"^\d{11,12}$"
    assert grammar.exceptions == 0


def test_a_differently_formatted_value_is_an_exception_not_folded_in():
    # Nine values formatted "999-999-999", one formatted "999999999" (no dashes).
    consistent = ["123-456-789"] * 9
    odd_one_out = ["123456789"]
    grammar = d.induce_shape_grammar([d.mask_shape(v) for v in consistent + odd_one_out])
    assert grammar.n == 10
    assert grammar.exceptions == 1
    dash = re.escape("-")
    assert grammar.pattern == f"^\\d{{3}}{dash}\\d{{3}}{dash}\\d{{3}}$"
    assert grammar.confidence is None                 # rule of three needs zero exceptions


def test_empty_input_returns_none():
    assert d.induce_shape_grammar([]) is None


def test_a_single_shape_still_generalises_trivially():
    grammar = d.induce_shape_grammar([d.mask_shape("ABCDE1234F")])
    assert grammar.n == 1
    assert grammar.exceptions == 0
    assert re.match(grammar.pattern, "ABCDE1234F")
    assert not re.match(grammar.pattern, "AB1234F")    # a shorter code correctly does not match


# ── the confidence bound: rule of three ──────────────────────────────────────────
def test_zero_exceptions_bound_is_about_three_over_n_at_95_percent():
    bound = d.shape_grammar_confidence(100, 0)
    assert math.isclose(bound, -math.log(0.05) / 100)
    assert bound < 3.0 / 100          # blueprint's own "< 3/N" holds (-ln(0.05) < 3)
    assert bound > 2.9 / 100


def test_any_exception_makes_the_bound_undefined():
    assert d.shape_grammar_confidence(100, 1) is None


def test_induced_grammar_confidence_matches_the_bound_function():
    pans = [d.mask_shape(f"ABCDE{n:04d}F") for n in range(20)]
    grammar = d.induce_shape_grammar(pans)
    assert grammar.confidence == d.shape_grammar_confidence(grammar.n, grammar.exceptions)


def test_confidence_tightens_as_n_grows():
    low_n = d.shape_grammar_confidence(10, 0)
    high_n = d.shape_grammar_confidence(1000, 0)
    assert high_n < low_n


def test_higher_confidence_asks_for_a_looser_bound():
    b95 = d.shape_grammar_confidence(100, 0, confidence=0.95)
    b99 = d.shape_grammar_confidence(100, 0, confidence=0.99)
    assert b99 > b95


def test_confidence_bound_rejects_bad_input():
    import pytest
    with pytest.raises(ValueError):
        d.shape_grammar_confidence(0, 0)
    with pytest.raises(ValueError):
        d.shape_grammar_confidence(10, 0, confidence=1.0)
    with pytest.raises(ValueError):
        d.shape_grammar_confidence(10, 0, confidence=0.0)


# ── fictional examples ───────────────────────────────────────────────────────────
def test_fictional_generators_give_valid_shapes_checksums_and_dates():
    for n in range(5):
        pan = d.fictional_pan(n)
        assert len(pan) == 10 and pan[:5].isalpha() and pan[5:9].isdigit() and pan[9].isalpha() and pan[3] == "P"
        gstin = d.fictional_gstin(n)
        assert c_gstin_checksum(gstin, None) and gstin[2:12] == pan
        ack = d.fictional_ack(n)
        tail = ddmmyy_tail_date(ack)
        assert len(ack) == 15 and tail is not None and tail < specs.SELF_TEST_TODAY
    assert d.fictional_date("99/99/9999") == "25/06/2026"
    assert d.fictional_date("99-AAA-9999") == "25-Jun-2026"
    assert d.fictional_date("AAAA") is None


# ── drafted specs pass the Core loader's self-tests ──────────────────────────────
@pytest.mark.parametrize("typ,shapes,rules,section", [
    ("date", {"99/99/9999": 40}, {}, d.PROFILE),
    ("date", {"99-AAA-9999": 12}, {}, d.CURRENT),
    ("code", {"AAA9999": 30}, {}, d.PROFILE),
    ("code", {"AAAAA9999A": 30}, {}, d.PROFILE),
    ("code", {"99AAAAA9999A9A9": 20, "99AAAAA9999A9AA": 15}, {"checksum": "mod36"}, d.PROFILE),
    ("number", {"999999999999999": 25}, {"date_tail": True}, d.CURRENT),
    ("number", {"999999": 10, "9999999": 8}, {}, d.CURRENT),
    ("amount", {"9,99,999": 9}, {}, d.CURRENT),
    ("percentage", {"99%": 9}, {}, d.CURRENT),
    ("email", {"AAAA@AAAA.AAA": 9}, {}, d.PROFILE),
    ("phone", {"9999999999": 9}, {}, d.PROFILE),
    ("yes/no", {"AAA": 9}, {}, d.CURRENT),
    ("text", {"AAAA AAAA": 9}, {}, d.PROFILE),
])
def test_drafted_field_specs_pass_the_core_loader_self_tests(typ, shapes, rules, section):
    spec = d.draft_field("Mined Label Here", typ, shapes, "mined_label_here", section, PORTAL, rules)
    spec["name"] = "mined.test.%s" % typ.replace("/", "_")
    assert d.check_spec(section, spec, BASE) is None, spec
    assert spec["examples"] and spec["note"].startswith("Drafted by Sera")


def test_proven_rules_become_toolbox_checks():
    gst = d.draft_field("Supplier Id", "code", {"99AAAAA9999A9A9": 20, "99AAAAA9999A9AA": 15},
                            "supplier_id", d.PROFILE, rules={"checksum": "mod36"})
    assert "gstin_checksum" in gst["checks"]
    assert all(c_gstin_checksum(v, None) for v in gst["examples"] if isinstance(v, str))
    assert any(not c_gstin_checksum(v[:15], None) for v in gst["counter_examples"])
    ack = d.draft_field("Reference", "number", {"9" * 15: 9}, "reference", d.CURRENT,
                            rules={"date_tail": True})
    assert ack["checks"] == ["all_digits", "ddmmyy_tail_real"]
    date = d.draft_field("Filed On", "date", {"99/99/9999": 9}, "filed_on", d.CURRENT)
    assert date["transforms"] == ["parse_date"] and date["examples"][-1]["expect"] == "2026-06-25"


def test_mixed_shapes_and_choices_are_dropped():
    with pytest.raises(d.Drop):
        d.draft_field("X", "code", {"AAA-99": 10, "99.AAAA": 10}, "x", d.PROFILE)
    with pytest.raises(d.Drop):
        d.draft_field("X", "choice", {"AAAA": 10}, "x", d.PROFILE)


# ── sources 1 and 3: the atlas ───────────────────────────────────────────────────
