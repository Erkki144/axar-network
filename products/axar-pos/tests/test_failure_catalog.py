"""The failure catalogue (docs/blueprint/FAILURE_CATALOG.md) is checked, not just read.

Every test it names must exist; every row must name a test or an honest LÜNK (gap);
IDs are unique and pytest really collects each named test. A renamed, deleted or
non-collectable test therefore breaks CI instead of leaving the catalogue pointing at nothing.
"""

import ast
import re
import os
import subprocess
import sys
from pathlib import Path

POS = Path(__file__).resolve().parents[1]
CATALOG = POS.parents[1] / "docs" / "blueprint" / "FAILURE_CATALOG.md"
REF = re.compile(r"tests/(test_[a-z0-9_]+\.py)::(test_[a-z0-9_]+)")
BROWSER = re.compile(r"tests_e2e/(test_[a-z0-9_]+\.py)::(test_[a-z0-9_]+)")      # collected by the browser job, not here


def rows():
    out = []
    for line in CATALOG.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 5 and re.fullmatch(r"F\d{2,3}", cells[0]):
            out.append(cells)
    return out


def defined_tests(file: str, folder: str = "tests") -> set[str]:
    tree = ast.parse((POS / folder / file).read_text(encoding="utf-8"))
    return {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def test_catalog_has_rows_and_unique_ids():
    ids = [r[0] for r in rows()]
    assert len(ids) >= 20
    assert len(ids) == len(set(ids)), "duplicate failure ID"


def test_every_row_names_a_test_or_an_honest_gap():
    for fid, _, _, guard, test in rows():
        refs = REF.findall(test) + BROWSER.findall(test)
        if not refs:
            assert test == "LÜNK" and guard.startswith("LÜNK:"), f"{fid}: no test and no named gap"


def test_every_named_test_exists():
    missing = []
    for fid, *_, test in rows():
        for file, name in REF.findall(test):
            if not (POS / "tests" / file).exists() or name not in defined_tests(file):
                missing.append(f"{fid}: tests/{file}::{name}")
        for file, name in BROWSER.findall(test):
            if not (POS / "tests_e2e" / file).exists() or name not in defined_tests(file, "tests_e2e"):
                missing.append(f"{fid}: tests_e2e/{file}::{name}")
    assert not missing, "catalogue points at tests that do not exist: " + ", ".join(missing)



def test_every_named_test_is_collected():
    """AST alone cannot detect non-collected functions or disabled modules."""
    wanted = {f"tests/{file}::{name}" for row in rows() for file, name in REF.findall(row[-1])}
    files = sorted({node.split("::", 1)[0] for node in wanted})
    env = os.environ.copy()
    env.pop("PYTEST_ADDOPTS", None)
    # Only collect: child never executes this test or makes a database.
    result = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q",
                             "-o", "addopts=", *files], cwd=POS, env=env,
                            text=True, capture_output=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
    collected = {line.strip().split("[", 1)[0] for line in result.stdout.splitlines()
                 if line.startswith("tests/") and "::" in line}
    assert wanted <= collected, sorted(wanted - collected)
