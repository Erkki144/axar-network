"""Every browser test file is assigned to AXAR ONE business modules, and every module has browser tests."""

from __future__ import annotations

import json
import re
from pathlib import Path

E2E = Path(__file__).resolve().parents[1] / "tests_e2e"
MAP = json.loads((E2E / "modules.json").read_text(encoding="utf-8"))
REQUIRED = {"kassa", "kontor", "ladu", "retseptuur", "finantsid", "tootajad", "oigused", "kook", "offline"}


def test_every_browser_test_file_is_mapped_and_nothing_stale():
    files = {p.name for p in E2E.glob("test_*.py")}
    assert files == set(MAP["files"]), (files ^ set(MAP["files"]))


def test_every_module_the_owner_named_has_browser_tests():
    assert REQUIRED <= set(MAP["modules"])
    for mod in REQUIRED:
        n = sum(len(re.findall(r"^def test_", (E2E / f).read_text(encoding="utf-8"), re.M))
                for f, mods in MAP["files"].items() if mod in mods)
        assert n >= 1, mod
    for f, mods in MAP["files"].items():
        assert mods and set(mods) <= set(MAP["modules"]), f


def test_no_browser_test_leaves_the_till_before_the_payment_is_answered():
    """25.12 (#316): pay() only presses the button. A page left at once never sends the payment on a slow
    machine, and the test then looks for a sale that was not made."""
    leaves = re.compile(r"^[ \t]+pay\([^\n]*\)[^\n]*\n[ \t]+(?:\w+\.(?:goto|reload|close)|open_inventory|open_till)\(", re.M)
    bad = [f"{p.name}: {m[0].strip()}" for p in E2E.glob("test_*.py") for m in leaves.finditer(p.read_text(encoding="utf-8"))]
    assert not bad, f"wait for the receipt (#change-due) first: {bad}"
