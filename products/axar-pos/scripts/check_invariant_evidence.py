"""Require actual passing JUnit evidence for Product Core invariants.

A successful pytest exit alone does not distinguish an executed regression from
a missing, skipped, xfailed or deselected one. Existing test suites remain the
source of evidence; this gate neither duplicates nor replaces their assertions.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

POS = Path(__file__).resolve().parents[1]
MANIFEST = POS / "docs" / "INVARIANTS.json"
NODE = re.compile(r"(tests(?:_e2e)?)/([a-z0-9_]+)\.py::(test_[a-z0-9_]+)")
LANES = ("sqlite", "postgres", "browser")


def requirements(manifest, lane):
    if lane not in LANES or manifest.get("version") != 1:
        raise ValueError("unknown evidence lane or manifest version")
    invariants = manifest["invariants"]
    if not invariants:
        raise ValueError("no invariants registered")
    ids = set()
    seen = set()
    for entry in invariants:
        iid = entry["id"]
        if not re.fullmatch(r"I[0-9]{2}", iid) or iid in ids or not entry["rule"].strip():
            raise ValueError(f"invalid or duplicate invariant: {iid}")
        ids.add(iid)
        for group, folder in (("backend", "tests"), ("browser", "tests_e2e")):
            if not entry[group]:
                raise ValueError(f"{iid}: missing {group} evidence")
            for rule in entry[group]:
                node, minimum = rule["node"], rule["minimum_cases"]
                match = NODE.fullmatch(node)
                if (not match or match[1] != folder or type(minimum) is not int or minimum < 1
                        or node in seen):
                    raise ValueError(f"{iid}: invalid or duplicate evidence selector {node}")
                seen.add(node)
                if (lane == "browser") == (group == "browser"):
                    yield iid, node, minimum, f"{match[1]}.{match[2]}", match[3]


def verify(manifest, lane, *reports):
    wanted = list(requirements(manifest, lane))
    indexed = defaultdict(list)
    for report in reports:                 # the browser tests run in parts, each with a report of its own
        root = ET.parse(report).getroot()
        if root.tag not in ("testsuites", "testsuite"):
            raise ValueError("not a JUnit testsuite report")
        for case in root.iter("testcase"):
            name = case.get("name", "")
            indexed[(case.get("classname"), name.split("[", 1)[0])].append(case)
    errors = []
    actual = 0
    for iid, node, minimum, classname, name in wanted:
        cases = indexed.get((classname, name), [])
        names = {case.get("name") for case in cases}
        if len(cases) != len(names):
            errors.append(f"{iid} {node}: duplicate testcase evidence")
        if len(names) < minimum:
            errors.append(f"{iid} {node}: expected at least {minimum} distinct case(s), got {len(names)}")
        for case in cases:
            if any(child.tag in ("failure", "error", "skipped") for child in case):
                errors.append(f"{iid} {node}: {case.get('name')} did not pass")
        actual += len(cases)
    return errors, len(wanted), actual


def baseline_errors(old, new):
    """Do not silently remove or weaken the previously accepted evidence floor."""
    errors = []
    for lane in ("sqlite", "browser"):  # backend is shared with PostgreSQL
        before = {(iid, node): minimum for iid, node, minimum, _, _ in requirements(old, lane)}
        after = {(iid, node): minimum for iid, node, minimum, _, _ in requirements(new, lane)}
        for key, floor in before.items():
            if after.get(key, 0) < floor:
                errors.append(f"{key[0]} {key[1]}: baseline requires {floor}; proposed {after.get(key, 0)}")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lane", choices=LANES)
    parser.add_argument("--report", type=Path, nargs="+")
    parser.add_argument("--baseline", type=Path, help="compare proposed registry with the exact base commit")
    args = parser.parse_args()
    if args.baseline is not None:
        if args.lane or args.report:
            parser.error("--baseline is separate from --lane/--report")
    elif not args.lane or not args.report:
        parser.error("--lane and --report are required together")
    try:
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        if args.baseline is not None:
            errors = baseline_errors(json.loads(args.baseline.read_text(encoding="utf-8")), manifest)
            if errors:
                print("\n".join(errors), file=sys.stderr)
                return 1
            print("Invariant evidence floor: not reduced relative to base")
            return 0
        errors, selectors, cases = verify(manifest, args.lane, *args.report)
    except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as exc:
        print(f"Invariant evidence invalid: {exc}", file=sys.stderr)
        return 1
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"Invariant evidence {args.lane}: {selectors} required selectors, {cases} actual passing cases")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
