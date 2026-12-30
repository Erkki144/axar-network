"""Every browser test file is assigned to AXAR ONE business modules, and every module has browser tests."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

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


def test_the_self_scan_opens_every_view_of_the_office_menu():
    """27.12 (#379): a new view was missing from the list, and only the 24-minute browser job said so."""
    import ast
    office = E2E.parent / "axar_pos/static/office"
    assert "import { OFFICE_GROUPS as GROUPS, officeLabel } from './office-navigation.mjs';" in (office / "office.mjs").read_text(encoding="utf-8")
    menu = (office / "office-navigation.mjs").read_text(encoding="utf-8")          # the one list of views (#415)
    views = re.findall(r"\['([\w-]+)',\s*'([^']+)'(?:,\s*'[^']*')?\]", menu[menu.index("const sections = ["):menu.index("export const OFFICE_GROUPS")])
    scan = ast.parse((E2E / "test_scout_self_scan.py").read_text(encoding="utf-8"))
    listed = next(ast.literal_eval(n.value) for n in scan.body if isinstance(n, ast.Assign) and n.targets[0].id == "OFFICE_TABS")
    not_in_demo = {"log", "safe"}                                                  # these two need a real login
    assert not_in_demo <= {key for key, _ in views}
    assert [label for key, label in views if key not in not_in_demo] == listed


def test_the_office_navigation_module_passes_its_own_tests():
    """30.12 (#416): tests/test_office_navigation.mjs was in the tree, but no job ran it."""
    node = shutil.which("node")
    if node is None:
        assert not os.environ.get("CI"), "CI must run the navigation tests: node is missing"
        pytest.skip("node is not installed")
    run = subprocess.run([node, "--test", "--test-reporter=tap", str(E2E.parent / "tests/test_office_navigation.mjs")],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr
    assert re.search(r"^# pass [1-9]", run.stdout, re.M), run.stdout
