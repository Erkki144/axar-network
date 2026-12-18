"""Score the T-SQL analyser against hand-labelled column fixtures (column_gold.GOLD).

Reports precision and recall SEPARATELY for writes and reads at (table, column) level, and keeps
fixtures whose answer is unknown (dynamic SQL) in their own denominator instead of scoring them.
Table-level recall (validate()) cannot show column correctness; this can, on the fixtures it has.

    python evaluate_columns.py            # table of results + totals as JSON
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import column_gold as G  # noqa: E402
import tsql_lineage as L  # noqa: E402


def observed(m: L.Module, cat: L.Catalog) -> tuple[set, set]:
    writes, reads = set(), set()
    for t, w in m.writes.items():
        if not cat.has(t):
            continue
        cols = set(w["cols"]) | (cat.columns[t] if w["implicit_all"] else set())
        writes |= {(t, c) for c in cols}
        if "delete" in w["ops"]:
            writes.add((t, "*delete*"))
    for t, cs in m.reads.items():
        if cat.has(t):
            reads |= {(t, c) for c in cs if c in cat.columns[t]}
    return writes, reads


def _pr(tp: int, fp: int, fn: int) -> dict:
    return {"tp": tp, "fp": fp, "fn": fn,
            "precision": round(tp / (tp + fp), 3) if tp + fp else None,
            "recall": round(tp / (tp + fn), 3) if tp + fn else None}


def evaluate(gold=G.GOLD, catalog=G.CATALOG) -> dict:
    cat = L.Catalog(catalog)
    rows, tot = [], {"writes": [0, 0, 0], "reads": [0, 0, 0]}
    unknown = {"fixtures": 0, "flagged_dynamic": 0}
    ambiguous = {"expected": 0, "counted": 0}
    for f in gold:
        m = L.analyse(f["sql"], cat, name=f["id"])
        if f.get("unknown"):
            unknown["fixtures"] += 1
            unknown["flagged_dynamic"] += int(m.flags.get("dynamic_sql", 0) > 0)
            rows.append({"id": f["id"], "unknown": True, "flagged_dynamic": m.flags.get("dynamic_sql", 0) > 0,
                         "invented": sorted(map(list, observed(m, cat)[0]))})
            continue
        w, r = observed(m, cat)
        row = {"id": f["id"]}
        for kind, got, want in (("writes", w, f["writes"]), ("reads", r, f["reads"])):
            tp, fp, fn = len(got & want), len(got - want), len(want - got)
            for i, v in enumerate((tp, fp, fn)):
                tot[kind][i] += v
            row[kind] = {"fp": sorted(map(list, got - want)), "fn": sorted(map(list, want - got))}
        if "ambiguous" in f:
            ambiguous["expected"] += f["ambiguous"]
            ambiguous["counted"] += m.unresolved_columns
        rows.append(row)
    return {"fixtures": len(gold), "scored": len(gold) - unknown["fixtures"],
            "writes": _pr(*tot["writes"]), "reads": _pr(*tot["reads"]),
            "unknown": unknown, "ambiguous": ambiguous, "rows": rows}


if __name__ == "__main__":
    res = evaluate()
    for r in res["rows"]:
        bad = {k: v for k, v in r.items() if k in ("writes", "reads") and (v["fp"] or v["fn"])}
        print(("MISS " if bad else "ok   ") + r["id"], json.dumps(bad, ensure_ascii=False) if bad else "")
    print(json.dumps({k: v for k, v in res.items() if k != "rows"}, indent=1))
