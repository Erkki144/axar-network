"""The failure catalogue (docs/blueprint/FAILURE_CATALOG.md) is checked, not just read.

Every test it names must exist; every row must name a test or an honest LÜNK (gap);
IDs are unique. A renamed or deleted test therefore breaks CI instead of leaving the
catalogue silently pointing at nothing.
"""

import ast
import re
from pathlib import Path

POS = Path(__file__).resolve().parents[1]
CATALOG = POS.parents[1] / "docs" / "blueprint" / "FAILURE_CATALOG.md"
REF = re.compile(r"tests/(test_[a-z0-9_]+\.py)::(test_[a-z0-9_]+)")


def rows():
    out = []
    for line in CATALOG.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 5 and re.fullmatch(r"F\d{2}", cells[0]):
            out.append(cells)
    return out


def defined_tests(file: str) -> set[str]:
    tree = ast.parse((POS / "tests" / file).read_text(encoding="utf-8"))
    return {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def test_catalog_has_rows_and_unique_ids():
    ids = [r[0] for r in rows()]
    assert len(ids) >= 20
    assert len(ids) == len(set(ids)), "duplicate failure ID"


def test_every_row_names_a_test_or_an_honest_gap():
    for fid, _, _, guard, test in rows():
        refs = REF.findall(test)
        if not refs:
            assert test == "LÜNK" and guard.startswith("LÜNK:"), f"{fid}: no test and no named gap"


def test_every_named_test_exists():
    missing = []
    for fid, *_, test in rows():
        for file, name in REF.findall(test):
            if not (POS / "tests" / file).exists() or name not in defined_tests(file):
                missing.append(f"{fid}: tests/{file}::{name}")
    assert not missing, "catalogue points at tests that do not exist: " + ", ".join(missing)
