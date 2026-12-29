"""SCOUT in a real Chromium: exploration, flows, guards, knowledge store, comparison."""

from __future__ import annotations

import json
from pathlib import Path

from axar_scout import cli, compare, store
from axar_scout.explore import explore, run_flows
from axar_scout.target import from_dict, load

TARGETS = Path(__file__).resolve().parents[1] / "targets"
AUTH = {"basis": "own", "granted_by": "test", "environment": "local"}


def demo(base, monkeypatch):
    monkeypatch.setenv("SCOUT_DEMO_URL", base)
    return load(TARGETS / "demo-app.json")


def test_explore_maps_every_screen_menu_button_field_and_table(browser, demo_site, monkeypatch, tmp_path):
    base, _ = demo_site
    m = explore(browser, demo(base, monkeypatch), tmp_path / "shots", tmp_path / "aria")
    by_title = {store.screen_title(s): s for s in m["states"]}
    assert set(by_title) == {"Avaleht", "Tooted", "Seaded"}
    assert {(e["via"], by_title["Avaleht"]["id"]) for e in m["edges"]} == {("Tooted", "s01"), ("Seaded", "s01")}
    assert [n["name"] for n in by_title["Avaleht"]["nav"]] == ["Avaleht", "Tooted", "Seaded"]
    p = by_title["Tooted"]
    assert p["tables"] == [{"headers": ["Toode", "Hind", "Laoseis"], "rows": 2}]
    assert {"name": "Kustuta valitud", "disabled": True, "region": "main"} in p["buttons"]
    assert [f["label"] for f in by_title["Seaded"]["fields"]] == ["Poe nimi", "Käibemaks", "Luba võrguühenduseta müük"]
    assert by_title["Seaded"]["fields"][1]["options"] == ["22 %", "24 %", "9 %"]
    assert by_title["Seaded"]["fields"][0]["required"] is True
    # The help dialog is not opened by exploration (only menus are pressed) and nothing was written.
    assert all(not s["dialogs"] for s in m["states"])
    for s in m["states"]:
        assert (tmp_path / "shots" / s["screenshot"]).stat().st_size > 1000
        assert (tmp_path / "aria" / s["aria"]).read_text(encoding="utf-8").strip()
    assert m["page_errors"] == [] and m["blocked_requests"] == []


def test_flows_report_each_step_and_a_failure_with_its_screenshot(browser, demo_site, monkeypatch, tmp_path):
    base, _ = demo_site
    t = demo(base, monkeypatch)
    t.flows.append({"id": "broken", "title": "Vale nupp", "steps": [
        {"do": "goto", "path": "/demo-app.html"}, {"do": "click", "role": "button", "name": "Pole olemas", "timeout": 800},
        {"do": "click", "role": "button", "name": "Tooted"}]})
    res = {f["id"]: f for f in run_flows(browser, t, tmp_path)}
    ok = res["settings-save"]
    assert ok["ok"] and ok["interactions"] == 5 and [s["do"] for s in ok["steps"]][-2:] == ["expect", "screenshot"]
    assert (tmp_path / ok["steps"][-1]["screenshot"]).exists()
    assert res["product-search"]["ok"]
    bad = res["broken"]
    assert not bad["ok"] and len(bad["steps"]) == 2          # stops at the first failing step
    assert "Pole olemas" in json.dumps(bad["steps"][1]) and bad["steps"][1]["error"]
    assert (tmp_path / bad["steps"][1]["screenshot"]).exists()


GUARDED = """<!doctype html><meta charset="utf-8"><title>g</title><nav><a href="/two.html">Kaks</a></nav><h1>Üks</h1>
<script>
fetch('/api/write', {method: 'POST', body: '{}'}).catch(() => {});
fetch('OTHER/api/ping').catch(() => {});
</script>"""


def test_read_only_blocks_every_write_and_every_other_origin(browser, pages, tmp_path):
    d, base, seen, other_base, other_seen = pages
    (d / "one.html").write_text(GUARDED.replace("OTHER", other_base), encoding="utf-8")
    (d / "two.html").write_text("<!doctype html><meta charset='utf-8'><title>2</title><h1>Kaks</h1>", encoding="utf-8")
    t = from_dict({"id": "guarded", "name": "g", "base_url": base, "authorization": AUTH, "entry": ["/one.html"],
                   "limits": {"delay_ms": 0, "settle_ms": 200}})
    m = explore(browser, t, tmp_path / "s", None)
    assert {store.screen_title(s) for s in m["states"]} == {"Üks", "Kaks"}       # same-site link followed
    blocked = {(b["method"], b["reason"]) for b in m["blocked_requests"]}
    assert ("POST", "write blocked (read_only)") in blocked
    assert ("GET", "origin not allowed") in blocked
    assert not [x for x in seen if x[0] == "POST"], "a write reached the server"
    assert other_seen == [], "a request reached another origin"


LATE = """<!doctype html><meta charset="utf-8"><title>late</title>
<nav><a href="/one.html">Üks</a> <a href="/late.html">Hiline</a></nav><main id="m">Laadin…</main>
<script>fetch('/api/slow/places').then(() => { document.getElementById('m').innerHTML = '<h2>Kohad</h2><h3>Kesklinn</h3>'; });</script>"""


def test_a_screen_that_renders_after_its_data_is_recorded_once_and_complete(browser, pages, tmp_path):
    """CI 13.12: a screen whose headings come after an API answer was recorded half-loaded on one path and
    complete on another - the same screen twice. SCOUT now reads a screen once it stops changing."""
    d, base, *_ = pages
    (d / "one.html").write_text('<!doctype html><meta charset="utf-8"><title>1</title>'
                                '<nav><a href="/one.html">Üks</a> <a href="/late.html">Hiline</a></nav><h1>Üks</h1>',
                                encoding="utf-8")
    (d / "late.html").write_text(LATE, encoding="utf-8")
    t = from_dict({"id": "late", "name": "late", "base_url": base, "authorization": AUTH, "entry": ["/one.html"],
                   "limits": {"delay_ms": 0, "settle_ms": 100, "max_depth": 2}})
    m = explore(browser, t, tmp_path / "s", None)
    late = [s for s in m["states"] if s["url"].endswith("/late.html")]
    assert len(late) == 1, [(s["clicks"], s["headings"]) for s in late]
    assert [h["text"] for h in late[0]["headings"]] == ["Kohad", "Kesklinn"]


SWALLOW = """<!doctype html><meta charset="utf-8"><title>tabs</title>
<div role="tablist"><button role="tab" aria-selected="true" id="a">Avaleht</button>
<button role="tab" aria-selected="false" id="b">Seaded</button></div><main id="m"><h1>Avaleht</h1></main>
<script>
const wire = () => { document.getElementById('b').onclick = () => {
  document.getElementById('a').setAttribute('aria-selected', 'false');
  document.getElementById('b').setAttribute('aria-selected', 'true');
  document.getElementById('m').innerHTML = '<h1>Seaded</h1>'; }; };
// the second page load (the first click on "Seaded") is wired late, every other one at once
fetch('/api/count/wire').then((r) => r.json()).then((j) => j.n === 2 ? setTimeout(wire, 1500) : wire());
</script>"""


def test_a_click_the_app_was_not_ready_for_is_tried_again(browser, pages, tmp_path):
    """CI 13.12: one office tab click landed before the screen was wired and changed nothing, so the tab
    was missing from the map. A click that leaves the screen as it was is now replayed once."""
    d, base, *_ = pages
    (d / "tabs.html").write_text(SWALLOW, encoding="utf-8")
    t = from_dict({"id": "tabs", "name": "tabs", "base_url": base, "authorization": AUTH, "entry": ["/tabs.html"],
                   "limits": {"delay_ms": 0, "settle_ms": 100, "max_depth": 1}})
    m = explore(browser, t, tmp_path / "s", None)
    assert [s["clicks"] for s in m["states"]] == [[], ["Seaded"]], [s["clicks"] for s in m["states"]]
    assert m["page_errors"] == []


def test_demo_writes_lets_flows_write_but_never_to_another_origin(browser, pages, tmp_path):
    d, base, seen, other_base, other_seen = pages
    (d / "one.html").write_text(GUARDED.replace("OTHER", other_base), encoding="utf-8")
    t = from_dict({"id": "guarded", "name": "g", "base_url": base, "authorization": AUTH, "entry": ["/one.html"],
                   "mode": "demo_writes", "flows": [{"id": "f", "steps": [{"do": "goto", "path": "/one.html"},
                                                                          {"do": "wait", "ms": 300}]}]})
    f = run_flows(browser, t, tmp_path)[0]
    assert f["ok"]
    assert ("POST", "/api/write") in seen
    assert other_seen == [] and f["blocked_requests"][0]["reason"] == "origin not allowed"


def test_secrets_from_the_environment_never_reach_the_knowledge_store(browser, demo_site, monkeypatch, tmp_path):
    base, _ = demo_site
    secret = "marker-" + "z" * 12 + "-not-a-real-credential"   # built at run time, low entropy
    monkeypatch.setenv("SCOUT_TEST_SECRET", secret)
    t = demo(base, monkeypatch)
    t.flows = [{"id": "secret", "title": "Salajane", "steps": [
        {"do": "goto", "path": "/demo-app.html"}, {"do": "click", "role": "button", "name": "Seaded"},
        {"do": "fill", "label": "Poe nimi", "value": "${ENV:SCOUT_TEST_SECRET}"},
        {"do": "expect", "selector": "#shop-name"}]}]
    rid = store.run_id()
    _, shots, aria = store.run_dirs(tmp_path, t, rid)
    fl = run_flows(browser, t, shots)
    assert fl[0]["ok"] and fl[0]["steps"][2]["value"] == "***"
    out = store.write_run(tmp_path, t, rid, None, fl, {"playwright": "test"})
    for f in out.rglob("*"):
        if f.is_file() and f.suffix in (".json", ".md", ".yml"):
            assert secret not in f.read_text(encoding="utf-8"), f


def test_values_typed_into_forms_are_not_part_of_the_map(browser, demo_site, monkeypatch, tmp_path):
    base, _ = demo_site
    t = demo(base, monkeypatch)
    m = explore(browser, t, tmp_path / "s", None)
    assert "AXAR Kohvik" not in json.dumps(m) and "Tere tulemast" not in json.dumps(m)   # only structure


def scout(*args, env=None):
    """The CLI exactly as an agent runs it: a separate process (own Playwright, own browser)."""
    import os
    import subprocess
    import sys
    r = subprocess.run([sys.executable, "-m", "axar_scout", *args], cwd=TARGETS.parent, capture_output=True,
                       text=True, encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8", **(env or {})}, timeout=300)
    return r.returncode, r.stdout + r.stderr


def test_cli_run_writes_the_knowledge_store_and_compare_finds_gaps(demo_site, tmp_path):
    base, _ = demo_site
    code, out = scout("--store", str(tmp_path), "run", "--target", str(TARGETS / "demo-app.json"), env={"SCOUT_DEMO_URL": base})
    assert code == 0, out
    run_dir = cli.latest(tmp_path, "demo-app")
    run = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert run["totals"]["screens"] == 3 and run["totals"]["flows_passed"] == 2
    assert run["authorization"]["environment"] == "local"
    assert (run_dir / "screens").is_dir() and (run_dir / "report.md").read_text(encoding="utf-8").count("```mermaid") == 1
    idx = json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))
    assert idx["runs"][0]["target"] == "demo-app"

    # "AXAR ONE" side for the test: the same fixture with the help button and settings menu removed.
    d = tmp_path / "axar-side"
    d.mkdir()
    from conftest import FIXTURE, serve
    html = (FIXTURE / "demo-app.html").read_text(encoding="utf-8")
    html = html.replace('<button type="button" id="open-help">Abi</button>', "").replace(
        '<button type="button" data-screen="settings">Seaded</button>', "")
    (d / "demo-app.html").write_text(html, encoding="utf-8")
    srv, abase, _ = serve(d)
    try:
        side = {"id": "axar-one-fake", "name": "fake AXAR", "base_url": abase, "authorization": AUTH,
                "entry": ["/demo-app.html"], "limits": {"delay_ms": 0}}
        (tmp_path / "t.json").write_text(json.dumps(side), encoding="utf-8")
        code, out = scout("--store", str(tmp_path), "run", "--target", str(tmp_path / "t.json"))
        assert code == 0, out
    finally:
        srv.shutdown()
    code, out = scout("--store", str(tmp_path), "compare", "--target-id", "demo-app",
                      "--axar-run", str(cli.latest(tmp_path, "axar-one-fake")))
    assert code == 0, out
    c = json.loads((tmp_path / "comparisons" / "demo-app--vs--axar-one.json").read_text(encoding="utf-8"))
    status = {r["id"]: r["status"] for r in c["capabilities"]}
    assert status["help.docs"] == "missing_in_axar"
    assert status["settings.general"] == "missing_in_axar"
    assert status["catalog.products"] == "both" and status["stock.levels"] == "both"
    assert json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))["comparisons"][0]["summary"] == c["summary"]


def test_compare_flags_a_shorter_flow_elsewhere_as_better_ux(tmp_path):
    def side(name, depth, flow_n):
        d = tmp_path / name
        store.dump(d / "run.json", {"target": name, "name": name, "run_id": "20260101T000000Z"})
        store.dump(d / "map.json", {"states": [{"id": "s01", "depth": depth, "headings": [{"level": 1, "text": "Tagastus"}],
                                                "nav": [], "buttons": [], "fields": [], "tables": [], "dialogs": []}]})
        store.dump(d / "flows.json", {"flows": [{"id": "r", "title": "Tagastus", "capability": "sale.refund", "ok": True,
                                                 "interactions": flow_n, "ms": 1}]})
        return d
    c = compare.compare(side("other", 0, 3), [side("axar", 2, 7)])
    r = next(x for x in c["capabilities"] if x["id"] == "sale.refund")
    assert r["status"] == "both"
    assert len(r["better_ux_elsewhere"]) == 2         # shallower and fewer interactions
    assert c["summary"]["better_ux_elsewhere"] == 1
    assert "Parem kasutuslahendus" in compare.to_markdown(c)


TABS = """<!doctype html><meta charset="utf-8"><title>tabs</title><nav id="n"></nav><h1 id="h"></h1>
<script>
const top_ = ['Avaleht', 'Müük', 'Arved', 'Seaded', 'Ladu']; const store = ['Avaleht', 'Kaubad', 'Laod'];
const show = (menu, at) => { document.getElementById('h').textContent = at; const n = document.getElementById('n'); n.replaceChildren();
  for (const x of menu) { const b = document.createElement('button'); b.textContent = x; if (x === at) b.setAttribute('aria-current', 'page');
    b.onclick = () => show(x === 'Ladu' || (menu === store && x !== 'Avaleht') ? store : top_, x); n.append(b); } };
show(top_, 'Avaleht');
</script>"""


def test_the_same_menu_is_walked_once_and_another_menu_is_still_explored(browser, pages, tmp_path, monkeypatch):
    """CI 27.12: every pair of the office's tabs was pressed, which took over seven minutes. Every screen is still found."""
    from axar_scout import explore as module
    d, base, *_ = pages
    (d / "tabs.html").write_text(TABS, encoding="utf-8")
    opened = []
    real = module.Session
    monkeypatch.setattr(module, "Session", lambda *a, **k: opened.append(1) or real(*a, **k))
    t = from_dict({"id": "tabs", "name": "tabs", "base_url": base, "authorization": AUTH, "entry": ["/tabs.html"],
                   "limits": {"delay_ms": 0, "settle_ms": 50, "max_depth": 2}})
    m = explore(browser, t, tmp_path / "s", None)
    assert {" > ".join(s["clicks"]) for s in m["states"]} == {
        "", "Müük", "Arved", "Seaded", "Ladu", "Ladu > Kaubad", "Ladu > Laod"}
    assert len(opened) == 1 + 4 + 3                                       # not 1 + 4 + 4 * 4: the store's menu only


GROUPED = """<!doctype html><meta charset="utf-8"><title>g</title><nav id=n></nav><h1 id=h></h1><script>
const menu = { Avaleht: null, Müük: ['Aruanded', 'Arved'], Ladu: ['Laoseis', 'Kaubad'] };
let at = 'Avaleht', open = null;
function draw() { h.textContent = at; n.replaceChildren();
  const view = (x) => { const b = document.createElement('button'); b.textContent = x; if (x === at) b.setAttribute('aria-current', 'page');
    b.onclick = () => { at = x; draw(); }; n.append(b); };
  for (const [g, views] of Object.entries(menu)) { if (!views) { view(g); continue; }
    const b = document.createElement('button'); b.textContent = g; b.setAttribute('aria-expanded', String(open === g));
    b.onclick = () => { open = open === g ? null : g; draw(); }; n.append(b); if (open === g) views.forEach(view); } }
draw();
</script>"""


def test_views_inside_a_closed_menu_group_are_found_and_the_group_is_no_screen(browser, pages, tmp_path):
    """30.12: the office menu opens group by group. Pressing a group changes no screen, and its views were never seen."""
    d, base, *_ = pages
    (d / "grouped.html").write_text(GROUPED, encoding="utf-8")
    t = from_dict({"id": "grouped", "name": "grouped", "base_url": base, "authorization": AUTH, "entry": ["/grouped.html"],
                   "limits": {"delay_ms": 0, "settle_ms": 50, "max_depth": 1}})
    m = explore(browser, t, tmp_path / "s", None)
    assert {" > ".join(s["clicks"]) for s in m["states"]} == {
        "", "Müük > Aruanded", "Müük > Arved", "Ladu > Laoseis", "Ladu > Kaubad"}
    assert not m["truncated"] and {s["depth"] for s in m["states"]} == {0, 1}
