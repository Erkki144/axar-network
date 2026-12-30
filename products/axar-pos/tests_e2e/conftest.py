"""Browser end-to-end tests for the AXAR ONE cashier UI (issue #11).

Each test gets a fresh uvicorn server with its own SQLite file and demo seed,
bound to 127.0.0.1 only. Run with:  python -m pytest tests_e2e
"""

from __future__ import annotations

import fcntl
import itertools
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
from playwright.sync_api import Error, Locator, Page, TimeoutError, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("FONTCONFIG_FILE", str(Path(__file__).with_name("fonts.conf")))      # one width of letters everywhere
MODULES = json.loads((Path(__file__).with_name("modules.json")).read_text(encoding="utf-8"))


# ------------------------------------------------- business modules (tests_e2e/modules.json)

def pytest_addoption(parser):
    parser.addoption("--axar-module", action="append", default=[],
                     help=f"run only browser tests of these modules: {', '.join(MODULES['modules'])}")
    parser.addoption("--axar-part", default="", metavar="K/N", help="run part K of N: every Nth file, so the parts together are all tests")


def pytest_configure(config):
    for m, title in MODULES["modules"].items():
        config.addinivalue_line("markers", f"{m}: {title}")


def pytest_collection_modifyitems(config, items):
    """Every browser test is marked with its modules (``-m ladu`` works too)."""
    wanted = set(config.getoption("--axar-module"))
    unknown = wanted - set(MODULES["modules"])
    if unknown:
        raise pytest.UsageError(f"unknown module(s) {sorted(unknown)}; known: {sorted(MODULES['modules'])}")
    keep, drop = [], []
    for it in items:
        mods = MODULES["files"].get(Path(str(it.fspath)).name, [])
        for m in mods:
            it.add_marker(getattr(pytest.mark, m))
        (keep if not wanted or wanted & set(mods) else drop).append(it)
    if part := config.getoption("--axar-part"):
        k, n = map(int, part.split("/"))
        if not 1 <= k <= n:
            raise pytest.UsageError(f"--axar-part {part}: 1 to {n}")
        files = sorted(MODULES["files"])                    # all of them (test_e2e_module_map.py), whatever is asked for
        mine = set(files[k - 1::n])
        drop += [it for it in keep if Path(str(it.fspath)).name not in mine]
        keep = [it for it in keep if Path(str(it.fspath)).name in mine]
    if drop:
        config.hook.pytest_deselected(items=drop)
        items[:] = keep


@pytest.hookimpl(trylast=True)
def pytest_runtest_logreport(report):
    """Why a test failed is written at once: a job stopped by its time limit never comes to the summary (30.12)."""
    if report.failed and "PYTEST_XDIST_WORKER" not in os.environ:
        print(f"\n--- {report.nodeid}\n{report.longreprtext[-3000:]}\n---", file=sys.__stdout__, flush=True)


def _wait_for_function(self, expression, *, arg=None, timeout=30_000, polling=None):
    """Playwright's own version calls eval() in the page, which the till rightly forbids (F78). Asking from
    outside needs no eval, so the tests keep running against the same guard as a real browser."""
    end = time.monotonic() + timeout / 1000
    while True:
        try:
            if self.evaluate(expression, arg):
                return
        except Error as e:
            if "context was destroyed" not in str(e):     # the page is being reloaded: ask again
                raise
        if time.monotonic() > end:
            raise TimeoutError(f"still not true after {timeout} ms: {expression}")
        self.wait_for_timeout(20)


Page.wait_for_function = _wait_for_function


# ------------------------------------------------- the office menu (menu.mjs)
# A view stands inside its group, and on a phone the menu itself is opened first. A test presses the view it wants;
# the way there is walked with real presses, as a person does.

_IN_MENU = re.compile(r"^#office-tab-|^\[id\^=.?office-tab-|^\[data-tab[\]=]")


def _way_in_the_menu(target) -> None:
    target.wait_for(state="attached")
    page = target.page
    if target.is_visible() or not target.evaluate("(b) => !!b.closest('#office-menu')"):
        return
    opener = page.locator("#office-menu-open")
    if opener.is_visible() and opener.get_attribute("aria-expanded") == "false":
        _press(opener)
    if not target.is_visible():
        _press(target.locator("xpath=ancestor::div[contains(@class, 'menu-part')]").locator(".menu-group"))


_press, _tap, _page_click = Locator.click, Locator.tap, Page.click


def _locator_click(self, **kw):
    if any(_IN_MENU.search(x) for x in str(self).split("selector='")[-1].split(" >> ")):
        _way_in_the_menu(self)
    return _press(self, **kw)


def _locator_tap(self, **kw):
    if any(_IN_MENU.search(x) for x in str(self).split("selector='")[-1].split(" >> ")):
        _way_in_the_menu(self)
    return _tap(self, **kw)


def _click(self, selector, **kw):
    if _IN_MENU.search(selector):
        _way_in_the_menu(self.locator(selector))
    return _page_click(self, selector, **kw)


Locator.click, Locator.tap, Page.click = _locator_click, _locator_tap, _click


def office_views(page) -> list[str]:
    """Every view in this person's office menu, as something to press."""
    page.wait_for_selector("#office-menu [aria-current]", state="attached")
    found = page.evaluate("""[...document.querySelectorAll('#office-menu [id^=office-tab-], #office-menu [data-tab]')]
        .map((b) => b.id ? '#' + b.id : `[data-tab="${b.dataset.tab}"]`)""")
    assert len(found) > 25, found
    return found


HEADERS = {"X-Tenant-ID": "demo", "X-Cashier-ID": "kassa1"}


# A stopped server must find its own port free when it starts again, so ports come from below the range the
# system hands out by itself (32768+), and each parallel test process (gw0, gw1, ...) has a range of its own.
_PORTS = itertools.count(20_000 + 1_000 * int((os.environ.get("PYTEST_XDIST_WORKER") or "gw0")[2:]))


_TAKEN = []


def _free_port() -> int:
    """Two test runs started by themselves (both "gw0") found the same port free, and the second then talked to the
    first one's server, whose data it changed. A lock file per port, held until this process ends, decides."""
    for port in _PORTS:
        lock = open(Path(tempfile.gettempdir()) / f"axar-e2e-{port}.lock", "w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            lock.close()
            continue
        _TAKEN.append(lock)
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue


def _not_across_midnight(room: float = 60) -> None:
    """These tests use the real clock. One that starts seconds before midnight in the
    till's time zone has its sales on two business days, and rightly gets two Z reports
    (CI, 22.12.2026, 23:59:57 in Tallinn). So start such a test just after midnight."""
    now = datetime.now(ZoneInfo("Europe/Tallinn"))
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    left = midnight.timestamp() - now.timestamp()
    if left < room:
        time.sleep(left + 1)


class Server:
    def __init__(self, tmp: Path, extra_env: dict | None = None, before_start=None):
        _not_across_midnight()
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        env = {**os.environ,
               "AXAR_POS_DATABASE_URL": f"sqlite:///{tmp / 'e2e.db'}",
               "AXAR_POS_DEMO_IDENTITY": "1", "AXAR_POS_SEED_DEMO": "1", **(extra_env or {})}
        env = {k: v for k, v in env.items() if v is not None}
        self.env = env
        if before_start:
            before_start(env)
        self.start()

    def start(self):
        """Also after ``stop``: the same database and the same address again."""
        # keep-alive: at uvicorn's 5 s an idle connection closes just as Playwright's route.fetch() reuses it
        # ("socket hang up", #285 CI 27.12); a browser hides that by itself, route.fetch() does not.
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "axar_pos.main:app", "--timeout-keep-alive", "75",
             "--host", "127.0.0.1", "--port", str(self.port), "--log-level", "warning"],
            cwd=ROOT, env=self.env)
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                if httpx.get(f"{self.base}/health", timeout=1).status_code == 200:
                    return
            except httpx.HTTPError:
                time.sleep(0.1)
        self.stop()
        raise RuntimeError("uvicorn did not start")

    def api(self, path, **kw):
        r = httpx.get(f"{self.base}{path}", headers=HEADERS, timeout=5, **kw)
        r.raise_for_status()
        return r.json()

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()


@pytest.fixture
def server(tmp_path):
    srv = Server(tmp_path)
    yield srv
    srv.stop()


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


def _page(browser, server, width, height):
    ctx = browser.new_context(viewport={"width": width, "height": height})
    page = ctx.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.errors = errors  # type: ignore[attr-defined]
    page.goto(f"{server.base}/one/")
    page.wait_for_selector("#product-grid .product")
    return page


@pytest.fixture
def phone(browser, server):
    page = _page(browser, server, 390, 844)
    yield page
    assert page.errors == [], page.errors
    page.context.close()


@pytest.fixture
def laptop(browser, server):
    page = _page(browser, server, 1366, 768)
    yield page
    assert page.errors == [], page.errors
    page.context.close()


@pytest.fixture
def tablet(browser, server):
    page = _page(browser, server, 1024, 768)
    yield page
    assert page.errors == [], page.errors
    page.context.close()
