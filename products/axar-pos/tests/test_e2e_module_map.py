"""Every browser test file is assigned to AXAR ONE business modules, and every module has browser tests."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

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
    menu = (E2E.parent / "axar_pos/static/office/office-navigation.mjs").read_text(encoding="utf-8")
    menu = menu[:menu.index("export const MENU")]
    views = re.findall(r"\['(?!inventory:)[a-z-]+', '([^']+)', '", menu)
    scan = ast.parse((E2E / "test_scout_self_scan.py").read_text(encoding="utf-8"))
    listed = next(ast.literal_eval(n.value) for n in scan.body if isinstance(n, ast.Assign) and n.targets[0].id == "OFFICE_TABS")
    assert [v for v in views if v not in ("Tegevuslogi", "Enesekontroll")] == listed          # these need a real login: not in the demo


def test_the_parts_of_the_browser_suite_are_together_every_test_once(tmp_path):
    """CI runs the browser tests in three parts (30.12): none may fall between them, and the job that sums up reads all three."""
    import subprocess
    import sys
    from concurrent.futures import ThreadPoolExecutor

    def collected(*args):
        r = subprocess.run([sys.executable, "-m", "pytest", "tests_e2e", "--collect-only", "-q", "-p", "no:cacheprovider", "-o", "addopts=", *args],
                           cwd=ROOT, capture_output=True, text=True, timeout=100)
        assert r.returncode == 0, r.stdout[-500:] + r.stderr[-500:]
        return [x for x in r.stdout.splitlines() if "::" in x]

    with ThreadPoolExecutor(2) as pool:
        whole, *parts = pool.map(lambda a: collected(*a), [(), *((f"--axar-part={k}/3",) for k in (1, 2, 3))])
    assert sorted(x for p in parts for x in p) == sorted(whole) and all(parts) and len(whole) > 700
    flow = (ROOT.parents[1] / ".github/workflows/axar-pos.yml").read_text(encoding="utf-8")
    assert "part: [1, 2, 3]" in flow and "--axar-part=${{ matrix.part }}/3" in flow
    assert all(f"/axar-browser-{k}.xml" in flow for k in (1, 2, 3))


def test_the_parts_of_the_postgres_suite_are_together_every_test_once():
    """CI runs the server tests on PostgreSQL in two parts (30.12): together they are the whole suite, and both are read."""
    import subprocess
    import sys
    from concurrent.futures import ThreadPoolExecutor

    def collected(*args):
        r = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", "-o", "addopts=", *args],
                           cwd=ROOT, capture_output=True, text=True, timeout=100)
        assert r.returncode == 0, r.stdout[-500:] + r.stderr[-500:]
        return [x for x in r.stdout.splitlines() if "::" in x]

    with ThreadPoolExecutor(2) as pool:
        whole, *parts = pool.map(lambda a: collected(*a), [(), *((f"--axar-server-part={k}/2",) for k in (1, 2))])
    assert sorted(parts[0] + parts[1]) == sorted(whole) and abs(len(parts[0]) - len(parts[1])) <= 1 and len(whole) > 2000
    flow = (ROOT.parents[1] / ".github/workflows/axar-pos.yml").read_text(encoding="utf-8")
    assert "part: [1, 2]\n" in flow and "--axar-server-part=${{ matrix.part }}/2" in flow
    assert all(f"/axar-postgres-{k}.xml" in flow for k in (1, 2))
