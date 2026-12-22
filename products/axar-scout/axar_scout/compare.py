"""Compare an analysed application with AXAR ONE, automatically and repeatably.

Input: the ``map.json`` + ``flows.json`` of one SCOUT run of the other system, and of one or more
SCOUT runs of AXAR ONE itself (till and office). Both sides go through the same capability
vocabulary (``taxonomy.json``), so the result does not depend on wording or screen layout.

Output per capability:
* ``missing_in_axar``   — the other system visibly has it, AXAR ONE's screens do not;
* ``only_in_axar``      — AXAR ONE has it, the other does not (our differentiators or noise);
* ``both``              — with a UX comparison: how deep it sits (menu clicks from the entry screen)
                          and, when both sides have a measured flow for it, the interactions needed.
                          ``better_ux_elsewhere`` is set when the other system needs fewer.
* ``code_evidence``     — for ``missing_in_axar``, whether the term appears in AXAR ONE's code
                          (``axar_pos``): then it exists server-side but is not reachable on screen.

The comparison is advisory: a missing capability is a question for the backlog (issue #60 roadmap),
not a decision. No model is called and nothing leaves the machine.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

TAXONOMY = json.loads(Path(__file__).with_name("taxonomy.json").read_text(encoding="utf-8"))
POS_CODE = Path(__file__).resolve().parents[2] / "axar-pos" / "axar_pos"


def terms(map_doc: dict | None, flows_doc: dict | None) -> list[dict]:
    """Everything a user can read on the screens: (text, kind, state, depth)."""
    out = []
    for s in (map_doc or {}).get("states", []):
        d, sid = s["depth"], s["id"]
        out += [{"text": h["text"], "kind": "heading", "state": sid, "depth": d} for h in s["headings"]]
        out += [{"text": n["name"], "kind": "menu", "state": sid, "depth": d} for n in s["nav"]]
        out += [{"text": b["name"], "kind": "button", "state": sid, "depth": d} for b in s["buttons"]]
        out += [{"text": f["label"], "kind": "field", "state": sid, "depth": d} for f in s["fields"] if f["label"]]
        out += [{"text": h, "kind": "table", "state": sid, "depth": d} for t in s["tables"] for h in t["headers"]]
        out += [{"text": x["name"], "kind": "dialog", "state": sid, "depth": d} for x in s["dialogs"] if x["name"]]
    for f in (flows_doc or {}).get("flows", []):
        out.append({"text": f["title"], "kind": "flow", "state": f["id"], "depth": None})
    return out


def match(caps: list[dict], ts: list[dict]) -> dict[str, dict]:
    found: dict[str, dict] = {}
    for c in caps:
        rx = [re.compile(p, re.I) for p in c["patterns"]]
        hits = [t for t in ts if any(r.search(t["text"]) for r in rx)]
        if hits:
            depths = [t["depth"] for t in hits if t["depth"] is not None]
            found[c["id"]] = {"evidence": sorted({f"{t['kind']}: {t['text']}" for t in hits})[:6],
                              "depth": min(depths) if depths else None,
                              "screens": sorted({t["state"] for t in hits if t["kind"] != "flow"})[:8]}
    return found


def flow_costs(flows_doc: dict | None) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for f in (flows_doc or {}).get("flows", []):
        if f.get("capability") and f["ok"]:
            prev = out.get(f["capability"])
            if prev is None or f["interactions"] < prev["interactions"]:
                out[f["capability"]] = {"flow": f["id"], "interactions": f["interactions"], "ms": f["ms"]}
    return out


def code_evidence(cap: dict, root: Path = POS_CODE) -> list[str]:
    """Files in AXAR ONE's code that mention the capability (server-side support without a screen)."""
    if not root.is_dir():
        return []
    rx = [re.compile(p, re.I) for p in cap["patterns"] if not p.startswith("^")]
    hits = []
    for f in sorted(root.rglob("*")):
        if f.suffix in (".py", ".mjs", ".html") and f.is_file():
            txt = f.read_text(encoding="utf-8", errors="ignore")
            if any(r.search(txt) for r in rx):
                hits.append(str(f.relative_to(root.parent)).replace("\\", "/"))
    return hits[:5]


def _side(run_dir: Path) -> tuple[dict, dict | None, dict | None]:
    run = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    m = run_dir / "map.json"
    f = run_dir / "flows.json"
    return run, (json.loads(m.read_text(encoding="utf-8")) if m.exists() else None), \
        (json.loads(f.read_text(encoding="utf-8")) if f.exists() else None)


def compare(target_dir: Path, axar_dirs: list[Path], taxonomy: dict = TAXONOMY) -> dict:
    caps = taxonomy["capabilities"]
    t_run, t_map, t_flows = _side(target_dir)
    a_sides = [_side(d) for d in axar_dirs]
    t_found = match(caps, terms(t_map, t_flows))
    a_terms = [x for _, m, f in a_sides for x in terms(m, f)]
    a_found = match(caps, a_terms)
    t_cost = flow_costs(t_flows)
    a_cost: dict[str, dict] = {}
    for _, _, f in a_sides:
        for k, v in flow_costs(f).items():
            if k not in a_cost or v["interactions"] < a_cost[k]["interactions"]:
                a_cost[k] = v

    rows = []
    for c in caps:
        cid = c["id"]
        t, a = t_found.get(cid), a_found.get(cid)
        if not t and not a:
            status = "neither"
        elif t and not a:
            status = "missing_in_axar"
        elif a and not t:
            status = "only_in_axar"
        else:
            status = "both"
        row = {"id": cid, "module": c["module"], "title": c["title"], "status": status,
               "target": t, "axar": a, "target_flow": t_cost.get(cid), "axar_flow": a_cost.get(cid)}
        if status == "both":
            ux = []
            if t["depth"] is not None and a["depth"] is not None and t["depth"] < a["depth"]:
                ux.append(f"sügavus: teisel {t['depth']} menüüvajutust, AXAR-is {a['depth']}")
            if row["target_flow"] and row["axar_flow"] and \
                    row["target_flow"]["interactions"] < row["axar_flow"]["interactions"]:
                ux.append(f"töövoog: teisel {row['target_flow']['interactions']} tegevust, "
                          f"AXAR-is {row['axar_flow']['interactions']}")
            row["better_ux_elsewhere"] = ux
        if status == "missing_in_axar":
            row["code_evidence"] = code_evidence(c)
        rows.append(row)

    summary = {k: sum(1 for r in rows if r["status"] == k) for k in ("both", "missing_in_axar", "only_in_axar", "neither")}
    summary["better_ux_elsewhere"] = sum(1 for r in rows if r.get("better_ux_elsewhere"))
    return {"schema": 1,
            "target": {"target": t_run["target"], "name": t_run["name"], "run_id": t_run["run_id"]},
            "axar": [{"target": r["target"], "name": r["name"], "run_id": r["run_id"]} for r, _, _ in a_sides],
            "summary": summary, "capabilities": rows}


def to_markdown(c: dict) -> str:
    s = c["summary"]
    L = [f"# Võrdlus: {c['target']['name']} ↔ AXAR ONE", "",
         f"Sihtmärgi käivitus `{c['target']['run_id']}`; AXAR ONE: " +
         ", ".join(f"`{a['target']}` {a['run_id']}" for a in c["axar"]) + ".", "",
         f"Mõlemas {s['both']} · **puudub AXAR-is {s['missing_in_axar']}** · ainult AXAR-is {s['only_in_axar']} · "
         f"parem kasutus mujal {s['better_ux_elsewhere']}. Nõuandev: iga puudujääk on küsimus #60 tööjärjekorrale, mitte otsus.", ""]
    miss = [r for r in c["capabilities"] if r["status"] == "missing_in_axar"]
    if miss:
        L += ["## Puudub AXAR ONE ekraanidel", "", "| moodul | võimekus | tõend teises süsteemis | AXAR koodis (ilma ekraanita) |", "|---|---|---|---|"]
        for r in miss:
            L.append(f"| {r['module']} | {r['title']} (`{r['id']}`) | {'; '.join(r['target']['evidence'][:3])} | "
                     f"{', '.join(r.get('code_evidence') or []) or '—'} |")
    ux = [r for r in c["capabilities"] if r.get("better_ux_elsewhere")]
    if ux:
        L += ["", "## Parem kasutuslahendus teises süsteemis", ""] + \
             [f"- **{r['title']}** (`{r['id']}`): {'; '.join(r['better_ux_elsewhere'])}" for r in ux]
    both = [r for r in c["capabilities"] if r["status"] == "both"]
    if both:
        L += ["", "## Mõlemas olemas", "", "| moodul | võimekus | sügavus teisel / AXAR | töövoog teisel / AXAR |", "|---|---|---|---|"]
        for r in both:
            tf = r["target_flow"]["interactions"] if r["target_flow"] else "—"
            af = r["axar_flow"]["interactions"] if r["axar_flow"] else "—"
            L.append(f"| {r['module']} | {r['title']} | {r['target']['depth']} / {r['axar']['depth']} | {tf} / {af} |")
    only = [r for r in c["capabilities"] if r["status"] == "only_in_axar"]
    if only:
        L += ["", "## Ainult AXAR ONE-s", "", ", ".join(f"{r['title']} (`{r['id']}`)" for r in only)]
    return "\n".join(L) + "\n"
