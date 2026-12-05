"""
tools/SDISv2/engine/evidence.py - evidence fields: a node whose presence or text stands for values the owner gives
===================================================================================================================
A value field writes the text of its node. An EVIDENCE field writes values the owner typed instead: the node is
read as a fact ("File processed" is on the page) and each rule maps that fact to targets, e.g.

    "File processed" present            -> tracker filing_status = "Submitted"
    text contains "pending"             -> tracker filing_status = "Pending"
    (the node is not on the page)       -> tracker filing_status = "Not filed"

The rules of one field, as the catalog stores and publishes them:

    {"rules":  [{"when": "present" | "equals" | "contains" | "regex", "text": "...",
                 "set": [{"to": "tracker" | "mcl", "key": target, "value": "..."}]}],
     "absent": [{"to", "key", "value"}]}

  * rules are tried in order on the node's text: the FIRST that matches sets its values;
  * "present" matches whenever the node is on the page (any text, even none) - put it last as a fallback;
  * equals / contains compare case-insensitively with runs of white space made one; regex searches, case-insensitive;
  * "absent" applies when the page fits a variant but the node is not on it;
  * a field read in every card ("every card") is judged per card, writes tracker targets only, and has no
    "absent" (a card without the slot is not a fact about the page).

Rule texts and values are published to every PC: they are the portal's own wording and the owner's labels,
never a client's value.
"""

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

WHENS = ("present", "equals", "contains", "regex")
TARGETS = ("tracker", "mcl")
MAX_RULES = 20
MAX_SETS = 10
TEXT_MAX = 200


class RulesError(ValueError):
    """Rules the catalog refuses (shown to the owner as is)."""


def norm(s: Any) -> str:
    return " ".join(str(s or "").split()).casefold()


def _sets(raw: Any, where: str, tracker_keys: Optional[Iterable[str]], allow_mcl: bool) -> List[Dict[str, str]]:
    if not isinstance(raw, list):
        raise RulesError(f"{where}: the values to set must be a list")
    if len(raw) > MAX_SETS:
        raise RulesError(f"{where}: at most {MAX_SETS} values")
    keys = set(tracker_keys) if tracker_keys is not None else None
    out = []
    for s in raw:
        if not isinstance(s, dict):
            raise RulesError(f"{where}: each value is {{to, key, value}}")
        to = str(s.get("to") or "tracker")
        key = " ".join(str(s.get("key") or "").split())
        value = " ".join(str(s.get("value") if s.get("value") is not None else "").split())
        if to not in TARGETS:
            raise RulesError(f"{where}: a value goes to a tracker field or an MCL column, not {to!r}")
        if to == "mcl" and not allow_mcl:
            raise RulesError(f"{where}: an evidence read in every card writes tracker fields only (one row per card)")
        if not key:
            raise RulesError(f"{where}: pick the {'tracker field' if to == 'tracker' else 'MCL column'} to set")
        if to == "tracker" and keys is not None and key not in keys:
            raise RulesError(f"{where}: unknown tracker field {key}")
        if not value:
            raise RulesError(f"{where}: give the value to write into {key}")
        if len(value) > TEXT_MAX or len(key) > TEXT_MAX:
            raise RulesError(f"{where}: a key or value is at most {TEXT_MAX} characters")
        out.append({"to": to, "key": key, "value": value})
    return out


def check(raw: Any, tracker_keys: Optional[Iterable[str]] = None, cards: str = "this") -> Dict[str, Any]:
    """An evidence field's rules, checked and cleaned; RulesError when they cannot be used."""
    if not isinstance(raw, dict):
        raise RulesError("evidence needs its rules")
    every = cards == "all"
    rules_in = raw.get("rules") or []
    if not isinstance(rules_in, list):
        raise RulesError("the rules must be a list")
    if len(rules_in) > MAX_RULES:
        raise RulesError(f"at most {MAX_RULES} rules")
    tracker_keys = list(tracker_keys) if tracker_keys is not None else None
    rules = []
    for i, r in enumerate(rules_in, 1):
        if not isinstance(r, dict):
            raise RulesError(f"rule {i}: not a rule")
        when = str(r.get("when") or "present")
        if when not in WHENS:
            raise RulesError(f"rule {i}: unknown condition {when!r}")
        text = str(r.get("text") or "").strip() if when != "present" else ""
        if when != "present" and not text:
            raise RulesError(f"rule {i}: give the text to look for")
        if len(text) > TEXT_MAX:
            raise RulesError(f"rule {i}: the text is at most {TEXT_MAX} characters")
        if when == "regex":
            try:
                re.compile(text, re.I)
            except re.error as e:
                raise RulesError(f"rule {i}: not a valid pattern ({e})") from None
        sets = _sets(r.get("set") or [], f"rule {i}", tracker_keys, not every)
        if not sets:
            raise RulesError(f"rule {i}: set at least one value")
        rules.append({"when": when, "text": text, "set": sets})
    absent = _sets(raw.get("absent") or [], "when absent", tracker_keys, not every)
    if absent and every:
        raise RulesError("an evidence read in every card has no 'when absent' values")
    if not rules and not absent:
        raise RulesError("evidence needs at least one rule")
    return {"rules": rules, "absent": absent}


def match(rule: Dict[str, Any], text: Any) -> bool:
    when = rule.get("when")
    if when == "present":
        return True
    t, want = norm(text), norm(rule.get("text"))
    if when == "equals":
        return t == want
    if when == "contains":
        return bool(want) and want in t
    if when == "regex":
        try:
            return re.search(rule.get("text") or "", str(text or ""), re.I) is not None
        except re.error:
            return False
    return False


def judge(rules: Dict[str, Any], present: bool, text: Any = "") -> Tuple[Optional[Any], List[Dict[str, str]]]:
    """(which, sets): which = the index of the rule that matched, "absent", or None (nothing applies)."""
    if not present:
        sets = list((rules or {}).get("absent") or [])
        return ("absent", sets) if sets else (None, [])
    for i, r in enumerate((rules or {}).get("rules") or []):
        if match(r, text):
            return i, list(r.get("set") or [])
    return None, []


def describe(rules: Dict[str, Any]) -> str:
    """One line for lists: 'present -> filing_status=Submitted; ...'."""
    parts = []
    for r in (rules or {}).get("rules") or []:
        cond = r["when"] if r["when"] == "present" else f"{r['when']} {r['text']!r}"
        parts.append(cond + " -> " + ", ".join(f"{s['key']}={s['value']}" for s in r["set"]))
    if (rules or {}).get("absent"):
        parts.append("absent -> " + ", ".join(f"{s['key']}={s['value']}" for s in rules["absent"]))
    return "; ".join(parts)
