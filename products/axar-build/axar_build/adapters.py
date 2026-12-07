"""The zero-cost mock-local classifier and the GitHub issue mapper.

Model providers, routing and the budget guard are in gateway.py.
"""

from __future__ import annotations

import json
import os
import re
from typing import Callable, Protocol

from .redact import redact

# ------------------------------------------------------------ mock-local
# Model connections, routing, prices and the budget guard live in gateway.py.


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

    def comment(self, number: int, body: str) -> int | None: ...

    def find_comment(self, number: int, marker: str, since: str = "") -> int | None: ...


class DryRunGitHub:
    """Default: records what WOULD be sent, never touches the network. Issue numbers are local (negative)."""
    mode = "dry_run"

    def __init__(self):
        self.sent: list[dict] = []

    def create_issue(self, title, body, labels):
        self.sent.append({"title": title, "body": body, "labels": labels})
        return -len(self.sent)

    def comment(self, number, body):
        self.sent.append({"comment_on": number, "body": body})
        return -len(self.sent)

    def find_comment(self, number, marker, since=""):
        for i, m in enumerate(self.sent):
            if m.get("comment_on") == number and marker in m.get("body", ""):
                return -(i + 1)
        return None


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

    def comment(self, number, body):
        body, _ = redact(body)
        status, data = self._transport("POST", f"https://api.github.com/repos/{self.repo}/issues/{int(number)}/comments",
                                       {"Authorization": f"Bearer {self._token}",
                                        "Accept": "application/vnd.github+json"}, {"body": body})
        if status != 201:
            raise RuntimeError(f"GitHub refused the comment (HTTP {status})")
        return int(data["id"])

    def find_comment(self, number, marker, since=""):
        """The id of our own comment carrying ``marker`` among comments since ``since`` (ISO time), or None.
        Used to reconcile a send whose answer was lost before anything is posted again."""
        query = "per_page=100" + (f"&since={since}" if since else "")
        for page in range(1, 11):
            status, data = self._transport(
                "GET", f"https://api.github.com/repos/{self.repo}/issues/{int(number)}/comments?{query}&page={page}",
                {"Authorization": f"Bearer {self._token}", "Accept": "application/vnd.github+json"}, None)
            if status != 200 or not isinstance(data, list):
                raise RuntimeError(f"GitHub did not list comments (HTTP {status})")
            for c in data:
                if marker in str(c.get("body") or ""):
                    return int(c["id"])
            if len(data) < 100:
                return None
        raise RuntimeError("too many comments to reconcile safely")


def _urllib_transport(method, url, headers, body):
    import urllib.request
    if not url.startswith("https://api.github.com/"):
        raise ValueError("only the GitHub API host is allowed")
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), method=method,
                                 headers={**headers, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:  # nosec B310
        return r.status, json.loads(r.read())


def github_from_env(env=os.environ) -> IssueMapper:
    if env.get("AXAR_BUILD_GITHUB_LIVE") == "1" and env.get("AXAR_BUILD_GITHUB_TOKEN") and env.get(
            "AXAR_BUILD_GITHUB_REPO"):
        return RestGitHub(env["AXAR_BUILD_GITHUB_REPO"], env["AXAR_BUILD_GITHUB_TOKEN"])
    return DryRunGitHub()
