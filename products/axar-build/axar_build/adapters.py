"""Model adapters and the GitHub issue mapper.

Every connection reports its ACTUAL state. Nothing is shown as connected
unless it is. External model calls are disabled until the owner approves
credentials, permissions and a budget (default budget: 0 cents).
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Callable, Protocol

from .redact import redact

# ----------------------------------------------------------------- models


@dataclass(frozen=True)
class ModelSpec:
    name: str
    provider: str
    paid: bool
    env_key: str | None          # credential env var NAME (value never read into responses)
    role: str                    # routing by demonstrated capability, to be benchmarked


MODELS = (
    ModelSpec("mock-local", "local", False, None, "deterministic classification and handoff (zero cost)"),
    ModelSpec("ollama", "ollama", False, "AXAR_BUILD_OLLAMA_URL", "low-risk classification (local)"),
    ModelSpec("claude", "anthropic", True, "AXAR_BUILD_ANTHROPIC_KEY", "implementation"),
    ModelSpec("gemini", "google", True, "AXAR_BUILD_GEMINI_KEY", "independent long-context architecture / UI review"),
    ModelSpec("openai", "openai", True, "AXAR_BUILD_OPENAI_KEY", "independent review (benchmark first)"),
)


class PaidCallRefused(Exception):
    code = "paid_call_refused"


def connection_states(budget_cents: int, stopped: bool, env=os.environ) -> list[dict]:
    """What each adapter can do right now. Only `mock-local` is ever 'ready' without owner action."""
    out = []
    for m in MODELS:
        has_cred = bool(m.env_key and env.get(m.env_key))
        if stopped:
            state, why = "stopped", "kill switch is on"
        elif m.name == "mock-local":
            state, why = "ready", "built in, no network, no cost"
        elif not has_cred:
            state, why = "not_configured", f"no credential ({m.env_key} not set)"
        elif m.paid and budget_cents <= 0:
            state, why = "disabled", "budget is 0; owner approval required"
        else:
            # A credential is present but this build never calls the provider: no adapter is wired yet.
            state, why = "configured_not_wired", "credential present; live adapter not implemented in this PR"
        out.append({"name": m.name, "provider": m.provider, "paid": m.paid, "role": m.role,
                    "state": state, "reason": why})
    return out


AREAS = [
    ("pos", r"kassa|till|pos\b|müük|sale|receipt|tšekk|drawer|sahtel|z-?report|x-?report"),
    ("office", r"kontor|office|admin|seaded|settings|töötaja|staff"),
    ("catalog", r"toode|product|hind|price|menüü|menu|retsept|recipe|lisand|modifier|soodus|discount"),
    ("stock", r"ladu|stock|inventuur|inventory|warehouse"),
    ("payments", r"makse|payment|terminal|kaart|card|refund|tagastus"),
    ("books", r"raamatupid|accounting|export|kmd|vat\b"),
    ("build", r"orchestr|control center|juhtpaneel|agent|queue|järjekord|ci\b|blueprint"),
]
RISKY = r"merge|ühenda|deploy|avalda|tootmis|production|real payment|pärismakse|delete|kustuta|secret|parool"


def mock_handoff(text: str) -> dict:
    """Deterministic, zero-cost 'model': classifies a command and writes a structured handoff.

    It does not write code. Its output is labelled simulated so nobody mistakes it for real work.
    """
    low = text.lower()
    areas = [a for a, rx in AREAS if re.search(rx, low)] or ["unclassified"]
    gates = sorted({g for g, rx in (("merge", r"merge|ühenda"), ("deploy", r"deploy|avalda|tootmis|production"),
                                    ("payments", r"real payment|pärismakse")) if re.search(rx, low)})
    return {
        "simulated": True,
        "adapter": "mock-local",
        "areas": areas,
        "risk": "high" if re.search(RISKY, low) else "normal",
        "needs_owner_gate": gates,
        "proposed_reviewers": (["security", "finance"] if {"payments", "books"} & set(areas) else ["ux"]),
        "next_step": "draft PR by an implementation runner (not connected in this build)",
    }


# ----------------------------------------------------------------- GitHub


class IssueMapper(Protocol):
    mode: str

    def create_issue(self, title: str, body: str, labels: list[str]) -> int: ...


class DryRunGitHub:
    """Default: records what WOULD be sent, never touches the network. Issue numbers are local (negative)."""
    mode = "dry_run"

    def __init__(self):
        self.sent: list[dict] = []

    def create_issue(self, title, body, labels):
        self.sent.append({"title": title, "body": body, "labels": labels})
        return -len(self.sent)


class RestGitHub:
    """Live mapping through the GitHub REST API. Enabled only with AXAR_BUILD_GITHUB_LIVE=1 and a token.

    `transport(method, url, headers, body) -> (status, json)` is injectable for tests.
    """
    mode = "live"

    def __init__(self, repo: str, token: str, transport: Callable | None = None):
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
            raise ValueError("repo must be owner/name")
        self.repo, self._token, self._transport = repo, token, transport or _urllib_transport

    def create_issue(self, title, body, labels):
        body, _ = redact(body)
        status, data = self._transport("POST", f"https://api.github.com/repos/{self.repo}/issues",
                                       {"Authorization": f"Bearer {self._token}",
                                        "Accept": "application/vnd.github+json"},
                                       {"title": title[:200], "body": body, "labels": labels})
        if status != 201:
            raise RuntimeError(f"GitHub refused the issue (HTTP {status})")
        return int(data["number"])


def _urllib_transport(method, url, headers, body):
    import urllib.request
    if not url.startswith("https://api.github.com/"):
        raise ValueError("only the GitHub API host is allowed")
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method=method,
                                 headers={**headers, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:  # nosec B310
        return r.status, json.loads(r.read())


def github_from_env(env=os.environ) -> IssueMapper:
    if env.get("AXAR_BUILD_GITHUB_LIVE") == "1" and env.get("AXAR_BUILD_GITHUB_TOKEN") and env.get(
            "AXAR_BUILD_GITHUB_REPO"):
        return RestGitHub(env["AXAR_BUILD_GITHUB_REPO"], env["AXAR_BUILD_GITHUB_TOKEN"])
    return DryRunGitHub()
