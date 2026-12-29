"""Drive a real browser through an authorised web application.

* ``explore``: breadth-first over menus, tabs and same-site links. Only navigation controls are
  pressed (never buttons whose names suggest a change: see ``target.DEFAULT_SKIP``). Every distinct
  screen is inventoried (``inventory.js``), screenshotted and stored with the click path to reach it.
* ``run_flows``: scripted user journeys (open, click, fill, select, check, expect, screenshot) with a
  result, duration and the number of user interactions per step — the measured cost of a workflow.

Guards, enforced in the browser for every request: only ``allowed_origins``; in ``read_only`` mode
every non-GET/HEAD/OPTIONS request is aborted and recorded. Login steps may write only when the
target says ``login_allows_writes`` (a login form usually POSTs).
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Browser, BrowserContext, Page, expect, sync_playwright

from .target import Target, resolve_env

JS = (Path(__file__).with_name("inventory.js")).read_text(encoding="utf-8")
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
INTERACTIONS = {"click", "fill", "select", "check", "press"}


@dataclass
class Guard:
    target: Target
    allow_writes: bool = False
    blocked: list[dict] = field(default_factory=list)
    requests: int = 0

    def __call__(self, route, request):
        self.requests += 1
        url = request.url
        if not self.target.origin_allowed(url):
            self._block(request, "origin not allowed")
            return route.abort("blockedbyclient")
        if request.method not in SAFE_METHODS and not self.allow_writes:
            self._block(request, "write blocked (read_only)")
            return route.abort("blockedbyclient")
        return route.continue_()

    def _block(self, request, why):
        p = urlsplit(request.url)
        self.blocked.append({"method": request.method, "url": f"{p.scheme}://{p.netloc}{p.path}", "reason": why})


class Session:
    """One browser context with guards, console/page-error capture and a screenshot sink."""

    def __init__(self, browser: Browser, target: Target, shots: Path, allow_writes: bool):
        self.target, self.shots = target, shots
        self.guard = Guard(target, allow_writes)
        self.ctx: BrowserContext = browser.new_context(viewport=target.viewport, locale="et-EE")
        self.ctx.route("**/*", self.guard)
        self.page: Page = self.ctx.new_page()
        self.errors: list[str] = []
        self.page.on("pageerror", lambda e: self.errors.append(f"pageerror: {str(e)[:200]}"))
        self.page.on("console", lambda m: m.type == "error" and self.errors.append(f"console: {m.text[:200]}"))
        self.page.on("response", lambda r: r.status >= 400 and self.errors.append(
            f"http {r.status}: {r.request.method} {urlsplit(r.url).path}"))
        self.page.on("dialog", lambda d: d.dismiss())          # never accept a confirm() while exploring
        # API calls in flight (fetch / XHR; an EventSource stream never ends and is not counted).
        self.inflight: set = set()
        busy = lambda r: r.resource_type in ("fetch", "xhr")   # noqa: E731
        self.page.on("request", lambda r: busy(r) and self.inflight.add(r))
        self.page.on("requestfinished", lambda r: self.inflight.discard(r))
        self.page.on("requestfailed", lambda r: self.inflight.discard(r))
        # A server-sent event stream read with fetch() (AXAR ONE live updates) answers once and then stays
        # open: it counts as done when its answer starts.
        self.page.on("response", lambda r: "event-stream" in (r.headers.get("content-type") or "")
                     and self.inflight.discard(r.request))
        self.page.set_default_timeout(int(target.limit["step_timeout_ms"]))
        self.page.set_default_navigation_timeout(int(target.limit["step_timeout_ms"]) * 2)

    def settle(self):
        """Page loaded + a short pause for client rendering. Waiting for network idle is opt-in
        (``limits.network_idle``): apps that poll or stream never go idle, and the wait would be
        counted as the user's time in flow measurements."""
        try:
            self.page.wait_for_load_state("load", timeout=10000)
            if self.target.limit.get("network_idle"):
                self.page.wait_for_load_state("networkidle", timeout=3000)
        except Exception:   # noqa: BLE001 - a slow page is recorded by the next step, not here
            pass
        self.page.wait_for_timeout(self.target.limit["settle_ms"])

    def shot(self, name: str) -> str:
        self.shots.mkdir(parents=True, exist_ok=True)
        f = self.shots / f"{name}.jpg"
        self.page.screenshot(path=str(f), type="jpeg", quality=60)
        return f.name

    def inventory(self) -> dict:
        return self.page.evaluate(JS, {"navSelectors": self.target.nav_selectors, "mark": None,
                                       "rootOnceSelector": self.target.limit.get("root_once_selector")})

    def stable_inventory(self, max_ms: int = 4000, step_ms: int = 200) -> dict:
        """The inventory once the screen stopped changing: no API call in flight and two reads ``step_ms``
        apart give the same signature. A screen that renders its content after an API answer (headings per
        place) would otherwise be recorded half-loaded on a slow machine and again fully loaded on another
        path - one screen counted twice (CI 13.12, office "browser-e2e")."""
        waited = 0
        while self.inflight and waited < max_ms:
            self.page.wait_for_timeout(50)
            waited += 50
        inv = self.inventory()
        while waited < max_ms:
            self.page.wait_for_timeout(step_ms)
            waited += step_ms
            nxt = self.inventory()
            if not self.inflight and signature(nxt) == signature(inv):
                return nxt
            inv = nxt
        return inv

    def click_nav(self, name: str, occurrence: int) -> bool:
        # Replay starts in a fresh browser context. API-backed navigation may not yet be
        # rendered after the fixed settle delay (especially on a loaded CI runner).
        self.stable_inventory()
        if not self.page.evaluate(JS, {"navSelectors": self.target.nav_selectors,
                                       "mark": {"name": name, "occurrence": occurrence}})["marked"]:
            return False
        self.page.click("[data-scout-target='1']", timeout=5000)
        self.settle()
        return True

    def close(self):
        self.ctx.close()


def _depth(clicks: list) -> int:
    """How many screens deep: opening a menu group (aria-expanded) only shows its views and is no screen of its own."""
    return sum(1 for c in clicks if not c[2])


def signature(inv: dict) -> str:
    """Same screen = same path, headings, selected menu items and open dialogs."""
    key = {"path": urlsplit(inv["url"]).path + (urlsplit(inv["url"]).fragment and "#" + urlsplit(inv["url"]).fragment),
           "h": sorted(h["text"] for h in inv["headings"]),
           "sel": sorted(n["name"] for n in inv["nav"] if n["selected"]),
           "dlg": sorted(d["name"] for d in inv["dialogs"])}
    return hashlib.sha256(json.dumps(key, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]


# ------------------------------------------------------------------ steps (login + flows)

def _locator(page: Page, s: dict):
    if "selector" in s:
        return page.locator(s["selector"]).first
    if "role" in s:
        return page.get_by_role(s["role"], name=s.get("name"), exact=bool(s.get("exact"))).first
    if "label" in s:
        return page.get_by_label(s["label"], exact=bool(s.get("exact"))).first
    if "text" in s:
        return page.get_by_text(s["text"], exact=bool(s.get("exact"))).first
    raise ValueError("step needs selector, role(+name), label or text")


def run_step(sess: Session, s: dict, shot_prefix: str) -> dict:
    page, t = sess.page, sess.target
    timeout = int(s.get("timeout", 8000))
    do = s["do"]
    out: dict = {"do": do, **{k: v for k, v in s.items() if k not in ("do", "value")}}
    if "value" in s:
        out["value"] = "***" if "${ENV:" in str(s["value"]) else s["value"]
    t0 = time.perf_counter()
    try:
        if do == "goto":
            page.goto(t.url(s["path"]), timeout=timeout)
            sess.settle()
        elif do == "click":
            _locator(page, s).click(timeout=timeout)
            sess.settle()
        elif do == "fill":
            _locator(page, s).fill(resolve_env(str(s["value"])), timeout=timeout)
        elif do == "select":
            _locator(page, s).select_option(label=s["option"]) if "option" in s else \
                _locator(page, s).select_option(str(s["value"]), timeout=timeout)
        elif do == "check":
            _locator(page, s).set_checked(bool(s.get("checked", True)), timeout=timeout)
        elif do == "press":
            (_locator(page, s) if any(k in s for k in ("selector", "role", "label", "text")) else page.keyboard).press(s["key"])
            sess.settle()
        elif do == "expect":
            if "url_contains" in s:
                expect(page).to_have_url(re.compile(".*" + re.escape(s["url_contains"]) + ".*"), timeout=timeout)
            elif "count" in s:
                expect(_locator_all(page, s)).to_have_count(int(s["count"]), timeout=timeout)
            else:
                expect(_locator(page, s)).to_be_visible(timeout=timeout)
        elif do == "screenshot":
            out["screenshot"] = sess.shot(f"{shot_prefix}-{s.get('name', 'shot')}")
        elif do == "wait":
            page.wait_for_timeout(int(s.get("ms", 300)))
        out["ok"] = True
    except Exception as e:     # noqa: BLE001 - every failure is a recorded result, never a crash
        out["ok"] = False
        out["error"] = str(e).splitlines()[0][:300]
        try:
            out["screenshot"] = sess.shot(f"{shot_prefix}-failed")
        except Exception:      # noqa: BLE001
            pass
    out["ms"] = round((time.perf_counter() - t0) * 1000)
    return out


def _locator_all(page: Page, s: dict):
    if "selector" in s:
        return page.locator(s["selector"])
    if "role" in s:
        return page.get_by_role(s["role"], name=s.get("name"), exact=bool(s.get("exact")))
    return page.get_by_text(s["text"], exact=bool(s.get("exact")))


def login(sess: Session) -> list[dict]:
    if not sess.target.login:
        return []
    sess.guard.allow_writes = sess.target.login_allows_writes or sess.target.mode == "demo_writes"
    res = [run_step(sess, s, "login") for s in sess.target.login]
    sess.guard.allow_writes = sess.target.mode == "demo_writes"
    if not all(r["ok"] for r in res):
        raise RuntimeError(f"login failed: {next(r for r in res if not r['ok'])}")
    return res


# ------------------------------------------------------------------ explore

def explore(browser: Browser, target: Target, shots: Path, aria: Path | None = None) -> dict:
    lim = target.limit
    states: dict[str, dict] = {}
    edges: list[dict] = []
    queue: deque = deque((entry, []) for entry in target.entry)
    started = time.perf_counter()
    blocked: list[dict] = []
    errors: list[str] = []
    requests = 0

    def collect_session(sess):
        nonlocal requests
        blocked.extend(sess.guard.blocked)
        errors.extend(sess.errors)
        requests += sess.guard.requests
        sess.close()

    def open_path(entry, clicks) -> Session | None:
        sess = Session(browser, target, shots, allow_writes=False)
        try:
            login(sess)
            sess.page.goto(target.url(entry))
            sess.settle()
            for name, occ, _group in clicks:
                if not sess.click_nav(name, occ):
                    collect_session(sess)
                    return None
            return sess
        except Exception:
            collect_session(sess)
            raise

    def reach(entry, clicks):
        """Open a path and read its screen. A click that changed nothing (the app was still wiring its
        buttons) or a replay that failed is tried once more before it counts: CI 13.12, office "Kassa
        seaded" was reached only through a longer path."""
        for attempt in (1, 2):
            try:
                sess = open_path(entry, clicks)
            except Exception as e:     # noqa: BLE001 - one unreachable screen does not stop the map
                if attempt == 2:
                    errors.append(f"replay {' > '.join(c[0] for c in clicks)}: {str(e).splitlines()[0][:160]}")
                    return None, None
                continue
            if sess is None:
                if attempt == 1:
                    continue
                return None, None
            try:
                inv = sess.stable_inventory()
            except Exception:
                collect_session(sess)
                raise
            parent = path_sig.get((entry, tuple(c[0] for c in clicks[:-1])))
            if attempt == 1 and clicks and not clicks[-1][2] and signature(inv) == parent:
                collect_session(sess)
                continue
            return sess, inv
        return None, None

    path_sig: dict[tuple, str] = {}
    path_menu: dict[tuple, list[str]] = {}
    # Opt-in only for an application's declared stable root navigation IDs.
    # Do not prune anonymous, local or duplicate IDs in a different context.
    root_once: dict[str, set[str]] = {}
    groups: dict[str, set[str]] = {}        # menu groups already opened (each once per entry)
    root_pruned = 0
    deadline = time.monotonic() + lim["max_seconds"]
    while queue and len(states) < lim["max_states"] and time.monotonic() < deadline:
        entry, clicks = queue.popleft()
        sess, inv = reach(entry, clicks)
        if sess is None:
            continue
        try:
            sig = signature(inv)
            path_sig[(entry, tuple(c[0] for c in clicks))] = sig
            if clicks and clicks[-1][2]:
                # A menu group was opened: what it shows is explored like the menu itself.
                known = path_menu.get((entry, tuple(c[0] for c in clicks[:-1])), [])
                path_menu[(entry, tuple(c[0] for c in clicks))] = [n["name"] for n in inv["nav"]]
                seen = {}
                for n in inv["nav"]:
                    occ = seen.get(n["name"], 0)
                    seen[n["name"]] = occ + 1
                    if n["name"] in known or n["selected"] or n.get("disabled") or "expanded" in n or target.skips(n["name"]):
                        continue
                    rid = n.get("root_once_id")
                    if rid and rid in root_once.setdefault(entry, set()):
                        root_pruned += 1
                        continue
                    if rid:
                        root_once[entry].add(rid)
                    queue.append((entry, clicks + [(n["name"], occ, False)]))
                continue
            if sig in states:
                continue
            sid = f"s{len(states) + 1:02d}"
            state = {**inv, "id": sid, "signature": sig, "entry": entry, "clicks": [c[0] for c in clicks],
                     "depth": _depth(clicks), "screenshot": sess.shot(sid)}
            if aria is not None:
                aria.mkdir(parents=True, exist_ok=True)
                txt = sess.page.locator("body").aria_snapshot()
                for secret in target.secrets():
                    txt = txt.replace(secret, "***")
                (aria / f"{sid}.yml").write_text(txt, encoding="utf-8")
                state["aria"] = f"{sid}.yml"
            states[sig] = state
            log(f"{sid} depth={_depth(clicks)} {' > '.join(state['clicks']) or entry}")
            # The same menu as one click earlier leads to the same places, and they are in the queue already. Pressing
            # every pair of tabs made the office scan grow with the square of its tabs (17 tabs: 290 paths, over 7
            # minutes, CI 27.12). A screen with another menu is explored from there as before.
            menu = [n["name"] for n in inv["nav"]]
            path_menu[(entry, tuple(c[0] for c in clicks))] = menu
            same_menu = bool(clicks) and menu == path_menu.get((entry, tuple(c[0] for c in clicks[:-1])))
            if _depth(clicks) < lim["max_depth"] and (lim.get("root_once_selector") or not same_menu):
                seen: dict[str, int] = {}
                nav = inv["nav"][: lim["max_controls_per_state"]]
                ids = [n.get("root_once_id") for n in nav]
                unique_ids = {k for k in ids if k and ids.count(k) == 1}
                if not clicks:
                    # Root-selected screen was observed; all other eligible IDs
                    # are about to be queued from the root once.
                    root_once[entry] = {n["root_once_id"] for n in nav
                                        if n.get("root_once_id") in unique_ids and
                                        (n["selected"] or (not n.get("disabled") and not target.skips(n["name"])))}
                for n in nav:
                    occ = seen.get(n["name"], 0)
                    seen[n["name"]] = occ + 1
                    if n["selected"] or n.get("disabled") or target.skips(n["name"]):
                        continue
                    if "expanded" in n:
                        if not n["expanded"] and n["name"] not in groups.setdefault(entry, set()):
                            groups[entry].add(n["name"])
                            queue.append((entry, clicks + [(n["name"], occ, True)]))
                        continue
                    if clicks and n.get("root_once_id") in unique_ids and n["root_once_id"] in root_once.get(entry, set()):
                        root_pruned += 1
                        continue
                    queue.append((entry, clicks + [(n["name"], occ, False)]))
            time.sleep(lim["delay_ms"] / 1000)
        finally:
            collect_session(sess)

    # Edges: the last click of each state's path, from the state reached by the shorter path.
    by_path = {(s["entry"], tuple(s["clicks"])): s["id"] for s in states.values()}
    for s in states.values():
        if s["clicks"]:
            parent = by_path.get((s["entry"], tuple(s["clicks"][:-1])))
            if parent:
                edges.append({"from": parent, "to": s["id"], "via": s["clicks"][-1]})
    return {"states": sorted(states.values(), key=lambda s: s["id"]), "edges": edges,
            "blocked_requests": _dedupe(blocked), "page_errors": sorted(set(errors))[:50],
            "requests": requests, "seconds": round(time.perf_counter() - started, 1),
            "truncated": bool(queue), "stopped_by_time": time.monotonic() >= deadline,
            "root_navigation_revisits_pruned": root_pruned}


def log(msg: str) -> None:
    import sys
    print(f"[scout] {msg}", file=sys.stderr, flush=True)


def _dedupe(rows):
    seen, out = set(), []
    for r in rows:
        k = json.dumps(r, sort_keys=True)
        if k not in seen:
            seen.add(k)
            out.append({**r})
    return out


# ------------------------------------------------------------------ flows

def run_flows(browser: Browser, target: Target, shots: Path, only: set[str] | None = None) -> list[dict]:
    out = []
    for f in target.flows:
        if only and f["id"] not in only:
            continue
        sess = Session(browser, target, shots, allow_writes=target.mode == "demo_writes")
        t0 = time.perf_counter()
        try:
            login(sess)
            steps = []
            for i, s in enumerate(f["steps"]):
                r = run_step(sess, s, f"flow-{f['id']}-{i + 1:02d}")
                steps.append(r)
                if not r["ok"]:
                    break
        except RuntimeError as e:
            steps = [{"do": "login", "ok": False, "error": str(e)[:300], "ms": 0}]
        ok = all(s["ok"] for s in steps) and len(steps) == len(f["steps"])
        out.append({"id": f["id"], "title": f.get("title", f["id"]), "capability": f.get("capability"),
                    "module": f.get("module"), "ok": ok, "steps": steps,
                    "interactions": sum(1 for s in steps if s["do"] in INTERACTIONS),
                    "ms": round((time.perf_counter() - t0) * 1000),
                    "blocked_requests": _dedupe(sess.guard.blocked), "page_errors": sorted(set(sess.errors))[:20]})
        sess.close()
    return out


def launch(p):
    """Chromium from Playwright; ``AXAR_BROWSER_EXECUTABLE`` overrides (same variable as the MCP launcher)."""
    import os
    exe = os.environ.get("AXAR_BROWSER_EXECUTABLE")
    return p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()


__all__ = ["explore", "run_flows", "launch", "sync_playwright", "signature"]
