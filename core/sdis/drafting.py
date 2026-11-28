"""
core/sdis/drafting.py - drafting an SGT field spec from a datapoint's value shapes
==================================================================================
Used by core/sdis/register.py (Part Q). Three pieces, all counting and rules, no AI:

* value typing   - mask_shape() (letters -> "A", digits -> "9", the rest kept) and
                   classify_type(), a generic type for a value (never its meaning);
* shape grammar  - induce_shape_grammar(): many masked shapes become one regex, with a
                   rule-of-three bound on how safe it is to trust;
* spec drafting  - draft_field(): a spec as sgt_fields.json writes it, with fictional examples
                   only (a structurally valid PAN, a GSTIN with a valid check character, an ack
                   ending in a real date), and check_spec(): the Core loader's own build and
                   self-tests beside every existing spec.

No value ever passes through the shape grammar or reaches a spec: only mask_shape()'s output
and generated fictional examples do.
"""

import json
import math
import os
import re
import tempfile
from collections import Counter
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.sgt.specs import specs as sgt_specs
from core.sgt.specs import toolbox
from core.sgt.specs.specs import SELF_TEST_TODAY, SpecError
from core.sgt.specs.toolbox import CHECKS, TRANSFORMS


# ── Value typing ─────────────────────────────────────────────────────────────────
GENERIC_TYPES: Tuple[str, ...] = (
    "text", "number", "amount", "date", "code", "email", "phone", "choice", "percentage", "yes/no",
)

_YES_NO = frozenset({"yes", "no", "y", "n", "true", "false"})
_PERCENT_RE = re.compile(r"^[+-]?\d+(\.\d+)?\s?%$")
_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
# Phone: explicit shapes only, so a dashed date or an unformatted account number never matches by
# accident. A country code needs its own leading "+" or its own separator - an unbroken run of
# digits (however long) is a number, not a phone, unless it is exactly a bare 10-digit mobile.
_PHONE_RES = (
    re.compile(r"^\+\d{1,3}[-\s]?\d{10}$"),                 # +91 9876543210, +919876543210
    re.compile(r"^\+?\d{1,3}[-\s]\d{5}[-\s]\d{5}$"),         # +91 98765 43210, 91-98765-43210
    re.compile(r"^\(\d{2,4}\)[-\s]?\d{6,8}$"),               # (022) 23456789
    re.compile(r"^\d{10}$"),                                 # bare 10-digit mobile, no separators
)
_DATE_RES = (
    re.compile(r"^\d{1,2}[/-]\d{1,2}[/-]\d{2,4}$"),                # 12/03/2026, 12-03-26
    re.compile(r"^\d{4}-\d{1,2}-\d{1,2}$"),                        # 2026-03-12 (ISO)
    re.compile(r"^\d{1,2}[-\s][A-Za-z]{3,9}[-\s]\d{2,4}$"),        # 12-Mar-2026, 12 March 2026
    re.compile(r"^[A-Za-z]{3,9}\s\d{1,2},?\s\d{4}$"),              # March 12, 2026
)
# Amount: a currency symbol, or a thousands-grouped number (Indian or international) - a plain
# decimal like "3.14" is not money on its own, so it stays "number".
_AMOUNT_RE = re.compile(r"^[+-]?[₹$€£]\s?\d[\d,]*(\.\d{1,2})?$|^[+-]?\d{1,3}(,\d{2,3})+(\.\d{1,2})?$")
_CODE_RE = re.compile(r"^[A-Za-z0-9]+$")
_NUMBER_RE = re.compile(r"^[+-]?\d+(?:[ ]\d+)*(\.\d+)?$")


def mask_shape(value: str) -> str:
    """Every letter -> "A", every digit -> "9", everything else (spaces, punctuation) unchanged."""
    return "".join("A" if ch.isalpha() else "9" if ch.isdigit() else ch for ch in value)


def classify_type(value: str, method: str = "") -> str:
    """A generic type for a value, never its meaning. `method` is the page-map pair's own method
    (control / choice / column / right / below); a "choice" pair is a chosen option, so it is
    typed "choice" from the structure alone, without looking at the text."""
    if method == "choice":
        return "choice"
    v = value.strip()
    if not v:
        return "text"
    if v.casefold() in _YES_NO:
        return "yes/no"
    if _PERCENT_RE.match(v):
        return "percentage"
    if _EMAIL_RE.match(v):
        return "email"
    if any(r.match(v) for r in _PHONE_RES):
        return "phone"
    if any(r.match(v) for r in _DATE_RES):
        return "date"
    if _AMOUNT_RE.match(v):
        return "amount"
    if _CODE_RE.match(v) and any(c.isalpha() for c in v) and any(c.isdigit() for c in v):
        return "code"
    if _NUMBER_RE.match(v):
        return "number"
    return "text"


# ── Shape grammar ────────────────────────────────────────────────────────────────
_Run = Tuple[str, int]     # (class, run length): class is "A", "9", or a literal punctuation char


def _runs(shape: str) -> Tuple[_Run, ...]:
    """Collapse a masked shape into (class, length) runs, e.g. "AAAAA9999A" -> (("A",5),("9",4),
    ("A",1)). A punctuation/space character's "class" is the character itself, so two shapes only
    share a run's class when they share that exact character."""
    runs = []
    for ch in shape:
        cls = "A" if ch.isalpha() else "9" if ch.isdigit() else ch
        if runs and runs[-1][0] == cls:
            runs[-1][1] += 1
        else:
            runs.append([cls, 1])
    return tuple((cls, n) for cls, n in runs)


def _atom(cls: str) -> str:
    if cls == "A":
        return "[A-Za-z]"
    if cls == "9":
        return r"\d"
    return re.escape(cls)


def _quantified(cls: str, lo: int, hi: int) -> str:
    atom = _atom(cls)
    if lo == hi == 1:
        return atom
    if lo == hi:
        return f"{atom}{{{lo}}}"
    return f"{atom}{{{lo},{hi}}}"


@dataclass(frozen=True)
class ShapeGrammar:
    """The pattern most shapes from one container share, and how safe it is to trust it.

    pattern     - an anchored regex (^...$) matching every shape that shares the majority run
                  structure; fixed-length runs get an exact count, varying ones a {min,max} range.
    n           - how many shapes this was induced from.
    exceptions  - how many of those n did NOT share the majority run structure (not matched by
                  `pattern` even though they came from the same container).
    confidence  - the rule-of-three upper bound on the true exception rate, or None when
                  `exceptions` is not zero (a pattern already contradicted by a real value is not
                  "safe within a bound" - it is disproven).
    """
    pattern: str
    n: int
    exceptions: int
    confidence: Optional[float]


def shape_grammar_confidence(n: int, exceptions: int, confidence: float = 0.95) -> Optional[float]:
    """Rule of three: having observed `n` values with zero exceptions, the true exception rate is
    below -ln(1-confidence)/n at the given confidence (about 3/n at the usual 95%: -ln(0.05) =
    2.9957). Any observed exception already disproves "this pattern always holds", so the bound is
    only defined when `exceptions` is 0 - returns None otherwise, never a wrong number."""
    if exceptions:
        return None
    if n <= 0:
        raise ValueError("n must be positive")
    if not 0.0 < confidence < 1.0:
        raise ValueError("confidence must be between 0 and 1 exclusive")
    return -math.log(1.0 - confidence) / n


def induce_shape_grammar(shapes: Sequence[str], confidence: float = 0.95) -> Optional[ShapeGrammar]:
    """Generalise many masked shapes from one container into a single regex. Picks
    the run structure the most shapes share, builds a pattern for it, and counts every
    shape with a different structure as an exception. Returns None for an empty `shapes`."""
    if not shapes:
        return None
    run_lists = [_runs(s) for s in shapes]
    skeletons = [tuple(cls for cls, _ in runs) for runs in run_lists]
    majority = Counter(skeletons).most_common(1)[0][0]
    matching = [runs for runs, sk in zip(run_lists, skeletons) if sk == majority]
    exceptions = len(shapes) - len(matching)

    parts = []
    for i, cls in enumerate(majority):
        lengths = [runs[i][1] for runs in matching]
        parts.append(_quantified(cls, min(lengths), max(lengths)))
    pattern = "^" + "".join(parts) + "$"

    return ShapeGrammar(
        pattern=pattern,
        n=len(shapes),
        exceptions=exceptions,
        confidence=shape_grammar_confidence(len(shapes), exceptions, confidence),
    )


# ── Spec drafting ────────────────────────────────────────────────────────────────
# Section names as sgt_fields.json spells them.
PROFILE, CURRENT, RECORDS = "profile", "current_dataset", "records"
_BOUND_L, _BOUND_R = r"(?<![A-Za-z0-9])", r"(?![A-Za-z0-9])"
_LETTERS = "ABCDEFGHJKLMNPRSTUVWXYZ"
_DIGITS = "2345678912"
_GSTIN_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_GSTIN_SHAPE = re.compile(r"^99AAAAA9999A[9A]A[9A]$")

# Types whose values have no fixed shape: one generic regex and fictional examples each.
_TYPE_PATTERNS: Dict[str, Tuple[str, Tuple[str, ...], Tuple[str, ...]]] = {
    # type: (regex with one group, fictional examples, checks)
    "amount": (r"^([₹$€£]?\s?\d{1,3}(?:,\d{2,3})*(?:\.\d{1,2})?)$", ("12,345.00", "₹ 1,25,000"), ()),
    "percentage": (r"^([+-]?\d{1,3}(?:\.\d{1,2})?\s?%)$", ("12.5%", "18%"), ()),
    "email": (r"([A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,64}\.[A-Za-z]{2,10})",
              ("someone@example.com", "office@example.org"), ()),
    "phone": (r"^(\+?\d{1,3}[-\s]?\d{5}[-\s]?\d{5}|\d{10})$", ("9000000001", "+91 90000 00002"), ()),
    "yes/no": (r"^(yes|no|y|n)$", ("Yes", "No"), ()),
    "text": (r"^([A-Za-z][A-Za-z0-9 .,&'()/-]{0,79})$", ("Sample Trading Co", "Example Enterprises"),
             ("not_ui_chrome",)),
    # Sera Distill's "register anyway" for a field whose values
    # have no common shape (core/sdis/register.py, loose=True)
    "any": (r"^(\S.{0,119})$", ("Sample value one", "Example value 2"), ("not_ui_chrome",)),
}


# Fictional examples
def fill_shape(shape: str, n: int = 0) -> str:
    """A made-up value of `shape`: A -> a letter, 9 -> a digit, everything else kept."""
    out, li, di = [], 0, 0
    for ch in shape:
        if ch == "A":
            out.append(_LETTERS[(n * 5 + li) % len(_LETTERS)])
            li += 1
        elif ch == "9":
            out.append(_DIGITS[(n * 3 + di) % len(_DIGITS)])
            di += 1
        else:
            out.append(ch)
    return "".join(out)


def fictional_pan(n: int = 0) -> str:
    """Structurally valid (AAAAA9999A, 4th letter P = an individual), belonging to nobody known."""
    v = fill_shape("AAAAA9999A", n)
    return v[:3] + "P" + v[4:]


def gstin_check_char(first14: str) -> str:
    total = 0
    for i, c in enumerate(first14.upper()):
        product = _GSTIN_ALPHABET.index(c) * (2 if i % 2 else 1)
        total += product // 36 + product % 36
    return _GSTIN_ALPHABET[(36 - total % 36) % 36]


def fictional_gstin(n: int = 0) -> str:
    """State code + a fictional PAN + entity number + Z + a valid mod-36 check character."""
    body = "%02d%s1Z" % (n % 35 + 1, fictional_pan(n))
    return body + gstin_check_char(body)


def fictional_ack(n: int = 0, length: int = 15) -> str:
    """Digits ending in DDMMYY of a real date before the self-test day (an ITR ack's own date)."""
    when = SELF_TEST_TODAY - timedelta(days=5 + n)
    return fill_shape("9" * (length - 6), n) + when.strftime("%d%m%y")


def fictional_date(shape: str, n: int = 0) -> Optional[str]:
    """A date before the self-test day printed in whichever portal format has `shape`."""
    when = SELF_TEST_TODAY - timedelta(days=20 + n)
    for fmt in getattr(toolbox, "_DATE_FORMATS", ()):
        text = when.strftime(fmt)
        if mask_shape(text) == shape:
            return text
    return None


# ── Drafting a field from the maths ──────────────────────────────────────────────
class Drop(Exception):
    """A candidate that fails a gate; the reason is counted, never shown with a value."""


def _expand(shapes: Dict[str, int], cap: int = 200) -> List[str]:
    out: List[str] = []
    for s, n in sorted(shapes.items(), key=lambda kv: -kv[1]):
        out.extend([s.rstrip("…")] * min(int(n), cap))
    return out


def _positional(shapes: Sequence[str]) -> Optional[str]:
    """Same-length shapes with no punctuation (a GSTIN's last three characters are letter OR
    digit): one character class per position."""
    if not shapes or len({len(s) for s in shapes}) != 1 or any(c not in "A9" for s in shapes for c in s):
        return None
    parts: List[str] = []
    for i in range(len(shapes[0])):
        seen = {s[i] for s in shapes}
        cls = "[A-Za-z0-9]" if len(seen) > 1 else ("[A-Za-z]" if seen == {"A"} else r"\d")
        if parts and parts[-1][0] == cls:
            parts[-1][1] += 1
        else:
            parts.append([cls, 1])
    return "".join(c if n == 1 else "%s{%d}" % (c, n) for c, n in parts)


def identity_of(shapes: Sequence[str], rules: Dict[str, Any]) -> Optional[str]:
    """Which fictional generator fits: 'pan', 'gstin', 'ack' or None (plain shape fill)."""
    uniq = set(shapes)
    if uniq == {"AAAAA9999A"}:
        return "pan"
    if uniq and all(_GSTIN_SHAPE.match(s) for s in uniq):
        return "gstin"
    if rules.get("date_tail") and uniq and all(re.fullmatch(r"9{6,}", s) for s in uniq):
        return "ack"
    return None


def value_regex(typ: str, shapes: Dict[str, int], type_share: float) -> Tuple[str, Optional[str]]:
    """(the value regex with one group, the majority shape for examples or None). A shaped type
    (code, number, date) gets its regex from the shape grammar, with word boundaries round it;
    the rest a generic one. Raises Drop when the shapes do not agree well enough."""
    if typ in _TYPE_PATTERNS:
        return _TYPE_PATTERNS[typ][0], None
    if typ not in ("code", "number", "date"):
        raise Drop("type has no drafted pattern (%s)" % typ)
    flat = _expand(shapes)
    grammar = induce_shape_grammar(flat)
    if grammar is None:
        raise Drop("no shapes")
    share = 1 - grammar.exceptions / grammar.n
    core = grammar.pattern[1:-1]
    majority = Counter(flat).most_common(1)[0][0]
    if share < type_share:
        core = _positional(flat)
        if core is None:
            raise Drop("mixed shapes")
    return "%s(%s)%s" % (_BOUND_L, core, _BOUND_R), majority


def _checks_for(typ: str, identity: Optional[str], rules: Dict[str, Any]) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    """(transforms, checks) from the type and the proven rules. Only rules the toolbox can
    enforce become checks; the others stay on the card as evidence."""
    transforms: List[str] = []
    checks: List[str] = []
    if typ == "date":
        transforms.append("parse_date")
        checks.append("is_real_date")
    if identity == "gstin" and rules.get("checksum") == "mod36":
        checks.append("gstin_checksum")
    if rules.get("date_tail"):
        checks.extend(["all_digits", "ddmmyy_tail_real"])
    if typ in ("text", "any"):
        checks.append("not_ui_chrome")
    return tuple(transforms), tuple(dict.fromkeys(checks))


def _fictional_values(typ: str, shape: Optional[str], identity: Optional[str], n: int) -> Optional[str]:
    if typ in _TYPE_PATTERNS:
        ex = _TYPE_PATTERNS[typ][1]
        return ex[n % len(ex)] if n < len(ex) else None
    if identity == "pan":
        return fictional_pan(n)
    if identity == "gstin":
        return fictional_gstin(n)
    if identity == "ack":
        return fictional_ack(n, len(shape or "9" * 15))
    if typ == "date":
        return fictional_date(shape or "", n)
    return fill_shape(shape, n) if shape else None


def _passes(pattern: "re.Pattern[str]", transforms: Sequence[str], checks: Sequence[str],
            value: str) -> Optional[str]:
    """The value the Core would take from `value` alone, or None."""
    m = pattern.search(value)
    if not m:
        return None
    got: Optional[str] = next((g for g in m.groups() if g), None) if pattern.groups else m.group(0)
    for t in transforms:
        got = TRANSFORMS[t](got) if got else None
    if not got or not all(CHECKS[c](got, SELF_TEST_TODAY) for c in checks):
        return None
    return got


def _counters(identity: Optional[str], value: str) -> List[str]:
    out = [value + value]                   # the same shape run on: never a whole value
    if identity == "gstin":
        wrong = next(c for c in "0123456789" if c != value[-1])
        out.append(value[:-1] + wrong)
    if identity == "ack":
        out.append(value[:-4] + "13" + value[-2:])    # month 13: not a real date
    return out


def draft_field(label: str, typ: str, shapes: Dict[str, int], field: str, section: str,
                portal: str = "", rules: Optional[Dict[str, Any]] = None, confidence: int = 70,
                type_share: float = 0.98) -> Dict[str, Any]:
    """A field spec as sgt_fields.json writes it, filled from the maths, with fictional examples.
    `section` decides the example form: record fields carry value strings only (the record holds
    the page examples); profile and current_dataset fields also get a page example."""
    rules = rules or {}
    pattern_text, shape = value_regex(typ, shapes, type_share)
    flat = _expand(shapes) if shapes else []
    identity = identity_of(flat, rules) if flat else None
    transforms, checks = _checks_for(typ, identity, rules)
    case_insensitive = typ in ("yes/no", "email")
    try:
        compiled = sgt_specs.safe_compile(pattern_text, re.IGNORECASE if case_insensitive else 0)
    except SpecError as e:
        raise Drop("pattern refused by the Core: %s" % e)
    examples: List[Tuple[str, str]] = []
    for n in range(40):
        v = _fictional_values(typ, shape, identity, n)
        if v is None:
            break
        got = _passes(compiled, transforms, checks, v)
        if got is not None and v not in (e[0] for e in examples):
            examples.append((v, got))
        if len(examples) == 2:
            break
    if not examples:
        raise Drop("no fictional example fits the drafted pattern")
    spec: Dict[str, Any] = {"field": field, "labels": [label], "within": 2, "pattern": pattern_text,
                            "confidence": confidence}
    if case_insensitive:
        spec["case"] = "insensitive"
    if portal:
        spec["portals"] = [portal]
    if transforms:
        spec["transforms"] = list(transforms)
    if checks:
        spec["checks"] = list(checks)
    spec["examples"] = [v for v, _ in examples]
    if section != RECORDS:
        spec["examples"].append({"lines": [label, examples[0][0]], "expect": examples[0][1]})
    counters = [c for c in _counters(identity, examples[0][0]) if _passes(compiled, transforms, checks, c) is None]
    if counters and shape is not None:
        spec["counter_examples"] = counters
    spec["note"] = "Drafted by Sera; examples are fictional."
    return spec


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")[:36] or "value"
    return s if s[0].isalpha() else "f_" + s


def _as_file(section: Optional[str], spec: Dict[str, Any]) -> Dict[str, Any]:
    if section == CURRENT:
        return {"current_dataset": {"fields": [spec]}}
    return {section: [spec]}


def _tmp_json(data: Dict[str, Any]) -> Path:
    fd, name = tempfile.mkstemp(prefix="sdis_draft_", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    return Path(name)


def check_spec(section: str, spec: Dict[str, Any], base_paths: Sequence[Path]) -> Optional[str]:
    """None when the Core loader builds the spec and its self-tests pass beside every existing
    spec (the same stop-at-a-label rule as live pages); else the loader's reason."""
    path = _tmp_json(_as_file(section, spec))
    try:
        reg = sgt_specs.load_registry(list(base_paths) + [path])
    finally:
        path.unlink(missing_ok=True)
    name = spec.get("name") or spec.get("field")
    errors = [e for e in reg.errors if repr(name) in e]
    if errors:
        return errors[0].split(": ", 1)[-1]
    if name not in reg.by_name():
        return "not loaded"
    return None
