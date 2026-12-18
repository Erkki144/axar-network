"""AXAR ONE multi-layer lineage: button -> API call -> route (permission) -> tables -> columns ->
events -> consumers -> accounting export, and back. Same questions as the CC4000 analyser, asked of
our own code so that the two can be compared link by link.

Layers and their evidence (never mixed up):
  UI call site   static-heuristic  api('...') calls in static/**/*.mjs, enclosing function, button
                                   labels created in that function or wired to it by a click handler
  route          measured          #186 system map (docs/blueprint/elupuu.json): permission, roles,
                                   committed table writes, emitted events, per successful test call
  consumer       measured          same file: CONSUMER x < event, its writes
  columns        measured          colmap.json: INSERT column lists / UPDATE SET lists executed by the
                                   unit suite, per TABLE (not yet per action: see README, ask to #186)

    python -I axar_lineage.py <axar-pos dir> <elupuu.json> <colmap.json> --out axar-lineage.json
"""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

CALL = re.compile(r"""\bapi\(\s*(['"`])(/api/v1/[^'"`]*)\1\s*(?:,\s*\{([^}]{0,200}))?""")
METHOD = re.compile(r"""method:\s*['"](GET|POST|PUT|DELETE|PATCH)['"]""")
FUNC = re.compile(r"""^\s*(?:export\s+)?(?:async\s+)?function\s+(\w+)|^\s*(?:const|let)\s+(\w+)\s*=\s*(?:async\s*)?\(?[\w\s,{}]*\)?\s*=>""")
BTN = re.compile(r"""(?:(?:const|let)\s+(\w+)\s*=\s*)?el\(\s*'button'\s*,[^,]*,\s*(['"`])([^'"`]{1,40})\2""")
CLICK = re.compile(r"""(\w+)\.addEventListener\(\s*'click'[^\n]*?\b(\w+)\(""")
ROUTE = re.compile(r"""@app\.(get|post|put|delete|patch)\(\s*["']([^"']+)["']""")


def norm(path: str) -> str:
    path = path.split("?")[0]
    path = re.sub(r"(?<!/)\$\{[^}]*\}$", "", path)  # `/products${q}`: a query string, not a segment
    path = re.sub(r"\$\{[^}]*\}", "{}", path)
    return re.sub(r"\{[^}]*\}", "{}", path).rstrip("/")


def ui_calls(static: Path) -> list[dict]:
    out = []
    for f in sorted(static.rglob("*.mjs")):
        lines = f.read_text(encoding="utf-8").splitlines()
        func_at, cur = [], None
        for i, ln in enumerate(lines):
            m = FUNC.match(ln)
            if m:
                cur = m.group(1) or m.group(2)
            func_at.append(cur)
        labels_in = defaultdict(set)
        var_label = {}
        for i, ln in enumerate(lines):
            for bm in BTN.finditer(ln):
                if func_at[i]:
                    labels_in[func_at[i]].add(bm.group(3).strip())
                if bm.group(1):
                    var_label[bm.group(1)] = bm.group(3).strip()
        wired = defaultdict(set)  # function -> labels of buttons whose click calls it
        for i, ln in enumerate(lines):
            for cm in CLICK.finditer(ln):
                if cm.group(1) in var_label:
                    wired[cm.group(2)].add(var_label[cm.group(1)])
        for i, ln in enumerate(lines):
            for m in CALL.finditer(ln):
                opts = m.group(3) or ""
                mm = METHOD.search(opts)
                fn = func_at[i]
                out.append({
                    "file": str(f.relative_to(static)), "line": i + 1, "function": fn,
                    "method": mm.group(1) if mm else "GET", "path": m.group(2), "key": norm(m.group(2)),
                    "buttons": sorted(labels_in.get(fn, set()) | wired.get(fn, set())),
                })
    return out


def routes(pkg: Path) -> dict[str, str]:
    out = {}
    for f in sorted(pkg.rglob("*.py")):
        for m in ROUTE.finditer(f.read_text(encoding="utf-8")):
            out[f"{m.group(1).upper()} {norm(m.group(2))}"] = f"{m.group(1).upper()} {m.group(2)}"
    return out


def build(root: Path, elupuu: dict, colmap: dict) -> dict:
    pkg = root / "axar_pos"
    rts = routes(pkg)
    calls = ui_calls(pkg / "static")
    acts = {}
    for a in elupuu["actions"]:
        if a["action"].startswith("CONSUMER"):
            continue
        meth, path = a["action"].split(" ", 1)
        acts[f"{meth} {norm(path)}"] = a
    consumers = defaultdict(list)  # event -> consumer actions
    for a in elupuu["actions"]:
        if a["action"].startswith("CONSUMER"):
            name, ev = a["action"][len("CONSUMER "):].split(" < ")
            consumers[ev].append({"consumer": name, "calls": a["calls"], "writes": sorted(a["writes"]),
                                  "events": a.get("events", [])})
    cols = defaultdict(lambda: defaultdict(set))
    for row in colmap["writes"]:
        t, c, op = row[:3]
        if len(row) == 5 and row[3] != "app":  # tamper tests write ledgers on purpose: not product behaviour
            continue
        cols[t][c].add(op)
    app_deletes = sorted({r[0] for r in colmap.get("deletes", []) if isinstance(r, list) and r[1] == "app"})
    catalog = colmap["catalog"]

    nodes = []
    for key, decl in sorted(rts.items()):
        a = acts.get(key)
        ui = [c for c in calls if f"{c['method']} {c['key']}" == key]
        writes = sorted(a["writes"]) if a else []
        nodes.append({
            "route": decl, "ui": [{k: c[k] for k in ("file", "line", "function", "buttons")} for c in ui],
            "measured": bool(a and a["calls"]), "calls": a["calls"] if a else 0,
            "realm": a.get("realm") if a else None, "permission": a.get("permission") if a else None,
            "roles": a.get("roles", []) if a else [],
            "writes": {t: {"op": a["writes"][t]["op"], "cols": sorted(cols.get(t, {}))} for t in writes} if a else {},
            "events": a.get("events", []) if a else [],
            "downstream": [dict(c) for ev in (a.get("events", []) if a else []) for c in consumers.get(ev, [])],
        })
    orphan_ui = sorted({f"{c['method']} {c['path']}" for c in calls if f"{c['method']} {c['key']}" not in rts})
    all_cols = {(t, c) for t, cs in catalog.items() for c in cs}
    written = {(t, c) for t, cs in cols.items() for c in cs} & all_cols
    tables_written = {t for n in nodes for t in n["writes"]} | {t for cs in consumers.values() for c in cs for t in c["writes"]}
    gen = {(t, "id") for t in catalog if "id" in catalog[t]} - written  # autoincrement keys: the DB writes them
    writes_decl = [n for n in nodes if not n["route"].startswith("GET ")]
    cov = {
        "routes_declared": len(rts),
        "write_routes_declared": len(writes_decl),
        "write_routes_measured_by_tests": sum(1 for n in writes_decl if n["measured"]),
        "routes_with_ui_call_site": sum(1 for n in nodes if n["ui"]),
        "routes_measured_by_tests": sum(1 for n in nodes if n["measured"]),
        "ui_call_sites": len(calls),
        "ui_call_sites_with_button_label": sum(1 for c in calls if c["buttons"]),
        "ui_call_sites_without_route": len(orphan_ui),
        "tables": len(catalog),
        "tables_written_by_measured_actions": len(tables_written & set(catalog)),
        "columns": len(all_cols),
        "columns_written_in_unit_suite": len(written),
        "columns_generated_ids": len(gen),
        "columns_never_written_in_unit_suite": len(all_cols - written - gen),
        "tables_hard_deleted_by_app_code": len(app_deletes),
        "event_types_with_consumers": len(consumers),
    }
    never = defaultdict(list)
    for t, c in sorted(all_cols - written - gen):
        never[t].append(c)
    return {"format": "axar-lineage/1", "system_map_commit": elupuu.get("commit"), "coverage": cov,
            "nodes": nodes, "consumers": {k: v for k, v in sorted(consumers.items())},
            "ui_calls_without_route": orphan_ui, "app_hard_deletes": app_deletes,
            "unmeasured_write_routes": [n["route"] for n in writes_decl if not n["measured"]], "columns_never_written": dict(never),
            "catalog": catalog}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("root", type=Path)
    ap.add_argument("elupuu", type=Path)
    ap.add_argument("colmap", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    res = build(a.root, json.loads(a.elupuu.read_text(encoding="utf-8")), json.loads(a.colmap.read_text(encoding="utf-8")))
    a.out.write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(res["coverage"], indent=1))


if __name__ == "__main__":
    main()
