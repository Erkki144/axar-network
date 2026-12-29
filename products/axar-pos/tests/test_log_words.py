"""The activity log speaks Estonian: every event the server can write has a name, and its record is told with names, not numbers."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from axar_pos import log_words

ROOT = Path(__file__).resolve().parents[1] / "axar_pos"
WRITERS = {"audit", "changed_by", "changed_fields"}


def written() -> set[str]:
    """Every text shaped like an event's name inside a call that writes the log, wherever in the call it stands."""
    found = set()
    for path in ROOT.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) in WRITERS:
                for arg in node.args[1:4]:
                    joined = {id(v) for x in ast.walk(arg) if isinstance(x, (ast.JoinedStr, ast.BinOp)) for v in ast.walk(x)}
                    for x in ast.walk(arg):
                        if isinstance(x, ast.Constant) and isinstance(x.value, str) and id(x) not in joined \
                                and re.fullmatch(r"[a-z_]+(\.[a-z_]+)+|logout", x.value):
                            found.add(x.value)
    return found


def test_every_event_the_server_writes_has_a_name_in_the_office():
    words = (ROOT / "static/office/log-words.mjs").read_text(encoding="utf-8")
    named = set(re.findall(r"'([a-z_]+(?:\.[a-z_]+)+)':", words)) | {"logout"}
    events = written()
    assert len(events) > 80, "the search for events found too little to mean anything"
    assert events - named == set()


def test_every_approval_a_till_can_ask_for_has_a_name():
    api = (ROOT / "api.py").read_text(encoding="utf-8")
    actions = set(re.findall(r'"([a-z_]+)"', re.search(r'action: Literal\[("refund".*?)\]', api)[1]))
    words = (ROOT / "static/office/log-words.mjs").read_text(encoding="utf-8")
    named = set(re.findall(r"([a-z_]+): '", re.search(r"APPROVAL_ET = \{(.*?)\};", words, re.S)[1]))
    assert len(actions) == 6 and actions - named == set()


def test_a_record_is_told_with_names_money_and_days():
    known = {("item", 4): "Jahu", ("warehouse", 1): "Kesklinna ladu", ("warehouse", 2): "Sadama ladu"}
    say = lambda d: log_words.say(d, known, {2: "Sadam"}, {7: "Kassa 1"})      # noqa: E731
    assert say({"location_id": 2, "business_date": "2026-12-29", "z_no": 1, "hash": "6d4a"}) == "koht: Sadam · päev: 29.12.2026 · Z nr: 1"
    assert say({"transfer": "k", "from": 1, "to": 2, "value_cents": 1250}) == "laost: Kesklinna ladu · lattu: Sadama ladu · väärtus: 12,50 €"
    assert say({"item": 4, "was": "Nisujahu", "now": "Jahu"}) == "kaup: Jahu · enne: Nisujahu · nüüd: Jahu"
    assert say({"to": 9, "items": [{"item": 4, "was": None}]}) is None           # a group, not a warehouse: nothing wrong is said
    assert say({"item": 99}) == "kaup: nr 99"
    assert log_words.euro(-5) == "−0,05 €"


def test_what_is_not_a_record_is_left_alone():
    for text in (None, "", "target=abc", '{"item": 4, "sku', "[1]"):
        assert log_words.parse(text) is None
