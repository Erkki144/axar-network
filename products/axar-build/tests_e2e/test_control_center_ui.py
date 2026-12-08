"""Browser test of the AXAR CONTROL CENTER against a real local uvicorn (127.0.0.1 only).

Screenshots go to $AXAR_BUILD_SHOTS (default: tests_e2e/shots, git-ignored).
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
WEBHOOK_SECRET = "e2e-only-webhook-secret"
SHOTS = Path(os.environ.get("AXAR_BUILD_SHOTS", ROOT / "tests_e2e" / "shots"))


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def server(tmp_path):
    port = _port()
    env = {**os.environ, "AXAR_BUILD_DEV": "1", "AXAR_BUILD_DATABASE_URL": f"sqlite:///{tmp_path / 'b.db'}",
           "AXAR_BUILD_WEBHOOK_SECRET": WEBHOOK_SECRET, "AXAR_BUILD_GITHUB_REPO": "Erkki144/axar-network",
           "AXAR_BUILD_REQUIRED_CHECKS": "build-test,build-e2e", "AXAR_BUILD_REVIEWERS": "erkki"}
    for k in ("AXAR_BUILD_GITHUB_LIVE", "AXAR_BUILD_ANTHROPIC_KEY", "AXAR_BUILD_GEMINI_KEY", "AXAR_BUILD_OPENAI_KEY",
              "AXAR_BUILD_OLLAMA_URL"):
        env.pop(k, None)
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "axar_build.api:app", "--host", "127.0.0.1",
                          "--port", str(port), "--log-level", "warning"], cwd=ROOT, env=env)
    base = f"http://127.0.0.1:{port}"
    for _ in range(200):
        try:
            if httpx.get(f"{base}/health", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    else:
        p.kill()
        raise RuntimeError("server did not start")
    yield base
    p.terminate()
    p.wait(10)


@pytest.fixture
def browser():
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        yield pw, b
        b.close()


def github(base, event, payload):
    import hashlib
    import hmac
    import json
    import uuid
    body = json.dumps({**payload, "repository": {"full_name": "Erkki144/axar-network"}}).encode()
    sig = "sha256=" + hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    r = httpx.post(f"{base}/api/github/webhook", content=body, timeout=5, headers={
        "X-GitHub-Event": event, "X-GitHub-Delivery": str(uuid.uuid4()), "X-Hub-Signature-256": sig})
    r.raise_for_status()
    return r.json()["outcome"]


def login(page, base, token):
    page.goto(base)
    page.fill("#token", token)
    page.click("#login-btn")
    expect(page.locator("#app")).to_be_visible()
    expect(page.locator("#login")).to_be_hidden()


def test_phone_command_to_queue_to_worker_to_status(server, browser):
    pw, b = browser
    SHOTS.mkdir(parents=True, exist_ok=True)
    ctx = b.new_context(**pw.devices["iPhone 13"])
    page = ctx.new_page()
    login(page, server, "dev-operator")
    expect(page.locator("#who")).to_contain_text("operator")
    # actual connection states, nothing shown as connected that is not
    expect(page.locator('#model-list li[data-model="mock-local"]')).to_contain_text("valmis")
    expect(page.locator('#model-list li[data-model="claude"]')).to_contain_text("seadistamata")
    expect(page.locator("#status-body")).to_contain_text("kuiv käivitus")
    expect(page.locator("#status-body")).to_contain_text("seadistatud")
    page.screenshot(path=str(SHOTS / "phone-1-empty.png"), full_page=True)

    page.fill("#command-text", "Lisa kassasse lisandid ja köögimärkused")
    page.click("#command-send")
    expect(page.locator("#command-status")).to_contain_text("AXB-0001")
    page.fill("#command-text", "Soodustused juhi kinnitusega")
    page.fill("#command-deps", "AXB-0001")
    page.click("#command-send")
    expect(page.locator("#command-status")).to_contain_text("AXB-0002")
    row2 = page.locator('#task-list button[data-key="AXB-0002"]')
    expect(row2).to_contain_text("ootab: AXB-0001")
    page.screenshot(path=str(SHOTS / "phone-2-queued.png"), full_page=True)

    page.click("#worker-btn")
    expect(page.locator("#command-status")).to_contain_text("Worker tegi AXB-0001")
    page.click("#worker-btn")                                   # AXB-0002 waits for AXB-0001
    expect(page.locator("#command-status")).to_contain_text("polnud midagi teha")
    row1 = page.locator('#task-list button[data-key="AXB-0001"]')
    expect(row1).to_contain_text("ootab jooksutajat")
    expect(row1).to_contain_text("simuleeritud")
    row1.click()
    expect(page.locator("#model-calls")).to_contain_text("mock-local · classify · ok (simuleeritud) · 0.00 €")

    # a PR on the task's branch, green GitHub Actions, an independent approval (signed webhooks)
    head = "f" * 40
    pr = {"number": 7, "title": "Lisandid", "html_url": "https://github.com/Erkki144/axar-network/pull/7",
          "user": {"login": "claude-bot"}, "head": {"ref": "claude/axb-0001", "sha": head}, "base": {"ref": "main"},
          "updated_at": "2026-12-07T12:00:00Z"}
    assert github(server, "pull_request", {"action": "opened", "pull_request": pr}) == "ci_check"
    for i, name in enumerate(("build-test", "build-e2e")):
        outcome = github(server, "check_run", {"action": "completed", "check_run": {
            "id": 100 + i, "name": name, "status": "completed", "conclusion": "success", "head_sha": head,
            "completed_at": f"2026-12-07T12:0{i + 1}:00Z", "html_url": "https://github.com/x",
            "pull_requests": [{"number": 7}]}})
    assert outcome == "review"
    assert github(server, "pull_request_review", {"action": "submitted", "pull_request": {"number": 7}, "review": {
        "id": 900, "user": {"login": "erkki"}, "state": "approved", "commit_id": head,
        "submitted_at": "2026-12-07T12:05:00Z"}}) == "human_approval"
    page.reload()
    expect(row1).to_contain_text("PR #7")
    expect(row1).to_contain_text("CI roheline")
    expect(row1).to_contain_text("ootab kinnitust")
    row1.click()
    expect(page.locator("#pr-link")).to_have_attribute("href", pr["html_url"])
    expect(page.locator("#ci-runs")).to_contain_text("build-e2e · success")
    expect(page.locator("#review-state")).to_contain_text("erkki")
    expect(page.locator("#detail")).to_contain_text("claude/axb-0001")
    # send the task to Gemini from the phone; Gemini's answer comes back through the webhook
    page.click('#detail button[data-agent="gemini-review"]')
    expect(page.locator("#command-status")).to_contain_text("gemini review → #7")
    assert github(server, "issue_comment", {"action": "created", "issue": {"number": 7}, "comment": {
        "id": 77, "user": {"login": "github-actions[bot]"}, "html_url": "https://github.com/Erkki144/axar-network/pull/7#c",
        "body": "<!-- axar-agent:gemini hop=1 -->\nBlokeerivaid leide pole.\nHANDOFF: owner kinnita ühendamine"}}
    ) == "agent:gemini"
    row1.click()
    expect(page.locator('#agent-messages li[data-agent="gemini"]')).to_contain_text("Blokeerivaid leide pole")
    expect(page.locator('#agent-messages li[data-agent="gemini"]')).to_contain_text("ootab sind")
    page.screenshot(path=str(SHOTS / "phone-3-done.png"), full_page=True)
    # no sideways scroll on a phone
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    ctx.close()


def test_owner_kill_switch_and_viewer_is_read_only_on_desktop(server, browser):
    _pw, b = browser
    SHOTS.mkdir(parents=True, exist_ok=True)
    page = b.new_page(viewport={"width": 1366, "height": 900})
    login(page, server, "dev-owner")
    expect(page.locator("#owner-controls")).to_be_visible()
    page.fill("#command-text", "Ühenda PR pärast ülevaatust")
    page.click("#command-send")
    expect(page.locator("#detail")).to_contain_text("AXB-0001")
    expect(page.locator('#detail button[data-gate="merge"]')).to_have_count(0)    # no PR yet
    page.click('#detail button[data-gate="deploy"]')
    expect(page.locator("#detail")).to_contain_text("deploy: approved")
    page.fill("#stop-reason", "ülevaatus")
    page.click("#stop-btn")
    expect(page.locator("#stop-badge")).to_contain_text("PEATATUD")
    page.click("#worker-btn")
    expect(page.locator("#command-status")).to_contain_text("peatatud")
    page.screenshot(path=str(SHOTS / "desktop-owner-stopped.png"), full_page=True)
    page.click("#resume-btn")
    expect(page.locator("#stop-badge")).to_be_hidden()

    page.evaluate("sessionStorage.clear()")
    v = b.new_page(viewport={"width": 1366, "height": 900})
    login(v, server, "dev-viewer")
    expect(v.locator("#command-send")).to_be_disabled()
    expect(v.locator("#worker-btn")).to_be_hidden()
    expect(v.locator("#owner-controls")).to_be_hidden()


def test_wrong_token_is_refused(server, browser):
    _pw, b = browser
    page = b.new_page()
    page.goto(server)
    page.fill("#token", "nope")
    page.click("#login-btn")
    expect(page.locator("#login-error")).to_contain_text("Vale tõend")


def test_viewer_sees_scout_analyses_from_the_knowledge_store(server, browser):
    """AXAR SCOUT results (docs/discovery/scout/index.json, committed) appear in the control center."""
    import json
    from axar_build.api import SCOUT_INDEX
    idx = json.loads(SCOUT_INDEX.read_text(encoding="utf-8"))
    targets = sorted({r["target"] for r in idx["runs"]})
    _pw, b = browser
    page = b.new_page(viewport={"width": 1280, "height": 900})
    login(page, server, "dev-viewer")
    expect(page.locator("#scout-list li.scout-run")).to_have_count(len(targets))
    for t in targets:
        expect(page.locator(f'#scout-list li[data-target="{t}"]')).to_contain_text("töövood")
    expect(page.locator("#scout-compare li.scout-compare")).to_have_count(len(idx["comparisons"]))
    SHOTS.mkdir(parents=True, exist_ok=True)
    page.locator("section.scout").screenshot(path=str(SHOTS / "scout-panel.png"))
