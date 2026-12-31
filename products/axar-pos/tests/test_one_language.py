"""One thing has one name on every screen (owner 28.12: "viimistle ühtseks"). An old word that comes back fails here.

koht (not asukoht), juhataja (not juht), kontor (not OFFICE or "juhataja vaade"), teenindaja (not ettekandja),
laoseis (not laojääk). A discount for the guest is „soodustus“, a discount from a supplier is „allahindlus“."""

from __future__ import annotations

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "axar_pos"
OLD = re.compile(r"\b(?:asukoh\w*|juh(?:t|i|ita|il|ti|ilt|ile|iga|id|tide)|ettekandja\w*|laojää\w*|(?-i:OFFICE-is)|juhataja vaade|juhataja vaates)\b", re.I)
TYPED = "office/office-search.mjs"            # what people may type into the search, not what they are shown
MENU, WORDS = "office/office-navigation.mjs", re.compile(r", '[^']*'\](?=,?$)")     # its last column is typed too, the names are shown


def _shown():
    for p in sorted(SRC.rglob("*")):
        if p.suffix in (".mjs", ".html", ".py") and "migrations" not in p.parts and not p.as_posix().endswith(TYPED):
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                yield f"{p.relative_to(SRC)}:{n}", WORDS.sub("]", line) if p.as_posix().endswith(MENU) else line


def test_no_screen_uses_a_second_name_for_the_same_thing():
    bad = [f"{at} {m[0]}" for at, line in _shown() for m in OLD.finditer(line)]
    assert not bad, bad


def test_the_guest_gets_a_soodustus_and_the_supplier_an_allahindlus():
    bad = [at for at, line in _shown() if re.search(r"allahindlus", line, re.I)
           and not at.startswith(("static/office/inventory.mjs", "static/office/stock-words.mjs", "supplier_"))
           and not line.lstrip().startswith(("#", "//", "*"))]
    assert not bad, bad
