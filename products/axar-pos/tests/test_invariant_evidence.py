"""Regression tests for the CI evidence gate, including false-green reports."""
import ast
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import pytest

from scripts.check_invariant_evidence import MANIFEST, requirements, verify


def registry():
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def written(tmp_path, lane, manifest, mutation=None):
    root = ET.Element("testsuites")
    suite = ET.SubElement(root, "testsuite")
    for iid, _, minimum, classname, name in requirements(manifest, lane):
        for i in range(minimum):
            case = ET.SubElement(suite, "testcase", classname=classname,
                                 name=name if minimum == 1 else f"{name}[{i}]")
            if mutation:
                mutation(suite, iid, case)
    unrelated = ET.SubElement(suite, "testcase", classname="tests.test_not_required", name="test_other")
    ET.SubElement(unrelated, "skipped")
    path = tmp_path / "report.xml"
    ET.ElementTree(root).write(path)
    return path


@pytest.mark.parametrize("lane", ["sqlite", "postgres", "browser"])
def test_accepts_all_required_passes_and_unrelated_skips(tmp_path, lane):
    manifest = registry()
    path = written(tmp_path, lane, manifest)
    errors, selectors, cases = verify(manifest, lane, path)
    assert not errors and selectors > 0 and cases >= selectors


@pytest.mark.parametrize("defect", ["skip", "xfail", "fail", "error", "missing", "duplicate",
                                     "wrong_module", "wrong_name", "partial_parameters"])
def test_green_suite_cannot_hide_missing_or_nonpassing_invariant(tmp_path, defect):
    manifest = registry()
    target = "test_all_money_arguments_require_actual_integer_type[0]"
    def mutate(suite, iid, case):
        if case.get("name") != target:
            return
        if defect in ("skip", "xfail", "fail", "error"):
            ET.SubElement(case, {"skip": "skipped", "xfail": "skipped", "fail": "failure",
                                 "error": "error"}[defect],
                          type="pytest.xfail" if defect == "xfail" else defect)
        elif defect in ("missing", "partial_parameters"):
            suite.remove(case)
        elif defect == "duplicate":
            ET.SubElement(suite, "testcase", **case.attrib)
        elif defect == "wrong_module":
            case.set("classname", "tests.test_some_other_file")
        elif defect == "wrong_name":
            case.set("name", "test_all_money_arguments_require_actual_integer_types")
    path = written(tmp_path, "sqlite", manifest, mutate)
    errors, _, _ = verify(manifest, "sqlite", path)
    assert errors and all("I01" in x for x in errors)


def test_wrong_lane_is_not_evidence(tmp_path):
    manifest = registry()
    path = written(tmp_path, "sqlite", manifest)
    errors, selectors, _ = verify(manifest, "browser", path)
    assert len(errors) == selectors


@pytest.mark.parametrize("defect", ["empty", "no_browser", "zero_minimum", "bool_minimum", "duplicate", "wrong_folder"])
def test_invalid_manifest_is_rejected(defect):
    manifest = registry()
    first = manifest["invariants"][0]
    if defect == "empty":
        manifest["invariants"] = []
    elif defect == "no_browser":
        first["browser"] = []
    elif defect == "zero_minimum":
        first["backend"][0]["minimum_cases"] = 0
    elif defect == "bool_minimum":
        first["backend"][0]["minimum_cases"] = True
    elif defect == "duplicate":
        first["backend"].append(first["backend"][0])
    elif defect == "wrong_folder":
        first["backend"][0]["node"] = first["browser"][0]["node"]
    with pytest.raises(ValueError):
        list(requirements(manifest, "sqlite"))


def test_manifest_refers_to_existing_catalogue_and_source_files():
    manifest = registry()
    root = MANIFEST.parents[2].parent
    # POS is products/axar-pos, so repo is its grandparent.
    catalogue = root / "docs" / "blueprint" / "FAILURE_CATALOG.md"
    valid = set(re.findall(r"^\| (F\d{2,3}) \|", catalogue.read_text(encoding="utf-8"), re.M))
    for rule in manifest["invariants"]:
        assert rule["failure_catalog_ids"] and set(rule["failure_catalog_ids"]) <= valid
    for lane in ["sqlite", "browser"]:
        for _, node, _, _, _ in requirements(manifest, lane):
            assert (MANIFEST.parent.parent / node.split("::")[0]).is_file()


@pytest.mark.parametrize("defect", ["remove_rule", "remove_selector", "reduce_floor", "move_selector"])
def test_baseline_floor_cannot_be_weakened(defect):
    from scripts.check_invariant_evidence import baseline_errors
    old, new = registry(), registry()
    if defect == "remove_rule":
        new["invariants"].pop()
    elif defect == "remove_selector":
        new["invariants"][0]["backend"].pop()
    elif defect == "reduce_floor":
        new["invariants"][0]["backend"][1]["minimum_cases"] -= 1
    else:
        new["invariants"][1]["backend"].append(new["invariants"][0]["backend"].pop())
    assert baseline_errors(old, new)


def test_baseline_accepts_equal_or_stronger_evidence_floor():
    from scripts.check_invariant_evidence import baseline_errors
    old, new = registry(), registry()
    assert baseline_errors(old, new) == []
    new["invariants"][0]["backend"][0]["minimum_cases"] += 1
    assert baseline_errors(old, new) == []


def test_no_required_backend_evidence_skips_itself():
    """The same list is asked of SQLite and of PostgreSQL: evidence that skips on one of them is red only at the end of the CI."""
    asked: dict[str, set[str]] = {}
    for _, node, *_ in requirements(registry(), "postgres"):
        path, *_, name = node.split("[")[0].split("::")
        asked.setdefault(path, set()).add(name)
    assert asked
    found = {}
    for path, names in asked.items():
        for f in ast.walk(ast.parse((MANIFEST.parents[1] / path).read_text(encoding="utf-8"))):
            if isinstance(f, ast.FunctionDef) and f.name in names:
                used = {n.attr for n in ast.walk(f) if isinstance(n, ast.Attribute)}
                found[f"{path}::{f.name}"] = bool(used & {"skip", "skipif", "xfail"})
    assert len(found) == sum(map(len, asked.values()))
    assert [n for n, skips in found.items() if skips] == []
