"""AXAR shared knowledge store for SCOUT results (``docs/discovery/scout`` by default).

    <store>/index.json                         every run, newest first (read by AXAR BUILD)
    <store>/<target>/<run_id>/run.json         who/what/when, authorisation, guards, totals
    <store>/<target>/<run_id>/map.json         functionality map: screens, menus, buttons, fields, tables, edges
    <store>/<target>/<run_id>/flows.json       user journeys: each step, result, ms, interactions
    <store>/<target>/<run_id>/report.md        the same for people (Mermaid navigation graph)
    <store>/<target>/<run_id>/screens/*.jpg    only when the target may publish them (our own systems)
    <store>/comparisons/<a>--vs--<b>.json|.md  output of ``compare``

Screenshots and accessibility snapshots of other vendors' systems stay in the git-ignored
``.scout-private/`` folder of the repository: the repository is public.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_STORE = ROOT / "docs" / "discovery" / "scout"
PRIVATE = Path(os.environ.get("AXAR_SCOUT_PRIVATE") or ROOT / ".scout-private")


def run_id(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")


def dump(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def run_dirs(store: Path, target, rid: str) -> tuple[Path, Path, Path | None]:
    """(public run dir, screenshot dir, aria dir or None)."""
    pub = store / target.id / rid
    priv = PRIVATE / target.id / rid
    shots = pub / "screens" if target.publish.get("screenshots") else priv / "screens"
    aria = pub / "aria" if target.publish.get("aria") else priv / "aria"
    return pub, shots, aria


def write_run(store: Path, target, rid: str, crawl: dict | None, flows: list[dict], versions: dict) -> Path:
    pub, shots, _ = run_dirs(store, target, rid)
    states = crawl["states"] if crawl else []
    totals = {"screens": len(states), "edges": len(crawl["edges"]) if crawl else 0,
              "menu_items": sum(len(s["nav"]) for s in states), "buttons": sum(len(s["buttons"]) for s in states),
              "fields": sum(len(s["fields"]) for s in states), "tables": sum(len(s["tables"]) for s in states),
              "flows": len(flows), "flows_passed": sum(1 for f in flows if f["ok"]),
              "flows_failed": sum(1 for f in flows if not f["ok"])}
    run = {"schema": 1, "run_id": rid, "target": target.id, "name": target.name,
           "base_url": target.base_url, "authorization": target.authorization, "mode": target.mode,
           "allowed_origins": target.allowed_origins, "publish": target.publish,
           "screenshots_at": str(shots.relative_to(ROOT)) if shots.is_relative_to(ROOT) else str(shots),
           "versions": {**versions, "python": platform.python_version(), "os": platform.system()},
           "totals": totals,
           "guards": {"requests": crawl["requests"] if crawl else 0,
                      "blocked": (crawl["blocked_requests"] if crawl else []) +
                                 [b for f in flows for b in f["blocked_requests"]]},
           "crawl_seconds": crawl["seconds"] if crawl else 0, "truncated": crawl["truncated"] if crawl else False,
           "page_errors": sorted(set((crawl["page_errors"] if crawl else []) + [e for f in flows for e in f["page_errors"]])),
           "notes": target.notes}
    dump(pub / "run.json", run)
    if crawl:
        dump(pub / "map.json", {"target": target.id, "run_id": rid, "states": states, "edges": crawl["edges"]})
    dump(pub / "flows.json", {"target": target.id, "run_id": rid, "flows": flows})
    (pub / "report.md").write_text(report_md(run, states, crawl["edges"] if crawl else [], flows), encoding="utf-8")
    rebuild_index(store)
    return pub


def rebuild_index(store: Path) -> list[dict]:
    rows = []
    for rj in sorted(store.glob("*/*/run.json")):
        r = json.loads(rj.read_text(encoding="utf-8"))
        rows.append({"target": r["target"], "name": r["name"], "run_id": r["run_id"],
                     "path": str(rj.parent.relative_to(store)).replace("\\", "/"),
                     "environment": r["authorization"].get("environment"), "mode": r["mode"], **r["totals"]})
    comps = []
    for cj in sorted((store / "comparisons").glob("*.json")):
        c = json.loads(cj.read_text(encoding="utf-8"))
        comps.append({"file": f"comparisons/{cj.name}", "target": c["target"]["target"],
                      "axar": [a["target"] for a in c["axar"]], "summary": c["summary"]})
    rows.sort(key=lambda r: r["run_id"], reverse=True)
    dump(store / "index.json", {"schema": 1, "runs": rows, "comparisons": comps})
    return rows


def prune(store: Path, target_id: str, keep: int) -> None:
    """Keep the newest ``keep`` runs of a target (the knowledge store is a summary, not an archive)."""
    runs = sorted((p for p in (store / target_id).glob("*T*Z") if p.is_dir()), reverse=True)
    for old in runs[keep:]:
        shutil.rmtree(old)
    rebuild_index(store)


def screen_title(s: dict) -> str:
    """The screen's name from what the application already exposes, in this order: the selected menu items
    and tabs (aria-current / aria-selected / active), then the most specific heading, then the click path.
    SCOUT adapts to the application: a screen without a visible heading is not a defect for SCOUT."""
    sel = [n["name"] for n in s.get("nav", []) if n.get("selected")]
    if sel:
        return " › ".join(dict.fromkeys(sel))
    if s.get("headings"):
        low = [h for h in s["headings"] if h["level"] <= 2] or s["headings"]
        deepest = max(h["level"] for h in low)
        return [h["text"] for h in low if h["level"] == deepest][-1]
    return (s.get("clicks") or [None])[-1] or s.get("title") or s["id"]


def _cell(s: str) -> str:
    return (s or "").replace("|", "\\|").replace("\n", " ")


def report_md(run: dict, states: list[dict], edges: list[dict], flows: list[dict]) -> str:
    t = run["totals"]
    a = run["authorization"]
    L = [f"# SCOUT: {run['name']} · {run['run_id']}", "",
         f"Sihtmärk `{run['target']}` · keskkond **{a.get('environment')}** · alus: {a.get('basis')} "
         f"({a.get('granted_by')}{', ' + a['reference'] if a.get('reference') else ''}) · režiim `{run['mode']}`", "",
         f"Ekraane {t['screens']}, menüüpunkte {t['menu_items']}, nuppe {t['buttons']}, välju {t['fields']}, "
         f"tabeleid {t['tables']}; töövooge {t['flows']} (läbis {t['flows_passed']}, kukkus {t['flows_failed']}).", "",
         f"Valvur: {run['guards']['requests']} päringut, blokeeritud {len(run['guards']['blocked'])}. "
         f"Ekraanipildid: `{run['screenshots_at']}`.", ""]
    if states:
        L += ["## Navigatsioonikaart", "", "```mermaid", "graph LR"]
        for s in states:
            title = _cell(screen_title(s)).replace('"', "'")
            L.append(f'  {s["id"]}["{s["id"]}: {title}"]')
        for e in edges:
            L.append(f'  {e["from"]} -->|{_cell(e["via"]).replace("|", "/")}| {e["to"]}')
        L += ["```", "", "## Ekraanid", "",
              "| id | ekraan | tee | pealkirjad | menüü | nupud | väljad | tabelid |", "|---|---|---|---|---|---|---|---|"]
        for s in states:
            L.append(f"| {s['id']} | {_cell(screen_title(s))} | {_cell(' › '.join(s['clicks']) or s['entry'])} | "
                     f"{_cell('; '.join(h['text'] for h in s['headings'][:4]))} | {len(s['nav'])} | "
                     f"{_cell(', '.join(sorted({b['name'] for b in s['buttons']})[:12]))} | "
                     f"{_cell(', '.join(f['label'] or f['type'] for f in s['fields'][:10]))} | "
                     f"{_cell('; '.join('/'.join(tb['headers'][:6]) for tb in s['tables'][:3]))} |")
    if flows:
        L += ["", "## Töövood", "", "| töövoog | võimekus | tulemus | interaktsioone | ms | viga |", "|---|---|---|---|---|---|"]
        for f in flows:
            err = next((s.get("error", "") for s in f["steps"] if not s["ok"]), "")
            L.append(f"| {_cell(f['title'])} | {f.get('capability') or ''} | {'✅' if f['ok'] else '❌'} | "
                     f"{f['interactions']} | {f['ms']} | {_cell(err)[:160]} |")
    if run["guards"]["blocked"]:
        L += ["", "## Blokeeritud päringud", ""] + [f"- `{b['method']} {b['url']}` — {b['reason']}" for b in run["guards"]["blocked"][:30]]
    if run["page_errors"]:
        L += ["", "## Brauseri vead", ""] + [f"- {_cell(e)}" for e in run["page_errors"][:30]]
    return "\n".join(L) + "\n"
