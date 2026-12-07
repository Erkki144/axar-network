import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import relay  # noqa: E402

REPO = {"full_name": "Erkki144/axar-network"}


def comment(body, login="Erkki144", assoc="OWNER", number=60):
    return {"comment": {"body": body, "user": {"login": login}, "author_association": assoc},
            "issue": {"number": number}}


def test_owner_command_starts_gemini_with_task_and_note():
    r = relay.parse_event("issue_comment", comment("/gemini audit vaata auth.py"), {})
    assert (r.agent, r.task, r.note, r.number, r.hop) == ("gemini", "audit", "vaata auth.py", 60, 1)


def test_strangers_and_plain_comments_are_ignored():
    with pytest.raises(relay.Skip):
        relay.parse_event("issue_comment", comment("/gemini audit", login="rando", assoc="NONE"), {})
    with pytest.raises(relay.Skip):
        relay.parse_event("issue_comment", comment("tänan"), {})


def test_kill_switch_stops_everything():
    with pytest.raises(relay.Skip, match="kill switch"):
        relay.parse_event("issue_comment", comment("/gemini ask x"), {"AXAR_AGENTS_STOPPED": "1"})


def test_agent_answer_is_followed_only_on_explicit_handoff_from_an_agent_bot():
    body = "<!-- axar-agent:claude hop=2 -->\ntehtud\nHANDOFF: gemini review PR #110"
    r = relay.parse_event("issue_comment", comment(body, login="claude[bot]", assoc="NONE"), {})
    assert (r.agent, r.hop, r.note) == ("gemini", 3, "review PR #110")
    with pytest.raises(relay.Skip):           # a person pasting a marker cannot fake an agent hop
        relay.parse_event("issue_comment", comment(body, login="rando", assoc="NONE"), {})
    with pytest.raises(relay.Skip):
        relay.parse_event("issue_comment", comment(body.replace("gemini", "owner"), login="claude[bot]"), {})


def test_pull_request_events():
    pr = {"number": 7, "draft": False, "head": {"repo": REPO}}
    r = relay.parse_event("pull_request", {"action": "ready_for_review", "pull_request": pr, "repository": REPO}, {})
    assert (r.task, r.number) == ("review", 7)
    with pytest.raises(relay.Skip):
        relay.parse_event("pull_request", {"action": "labeled", "label": {"name": "bug"}, "pull_request": pr,
                                           "repository": REPO}, {})
    fork = {**pr, "head": {"repo": {"full_name": "x/y"}}}
    with pytest.raises(relay.Skip, match="fork"):
        relay.parse_event("pull_request", {"action": "ready_for_review", "pull_request": fork,
                                           "repository": REPO}, {})


def test_hop_limit_and_handoff():
    run = relay.Run("gemini", "ask", "", 60, 6, "x")
    assert relay.next_dispatch(run, "HANDOFF: claude fix it", 6) == {"stop": True}
    run.hop = 2
    assert relay.next_dispatch(run, "ok\nHANDOFF: claude fix auth", 6) == {
        "agent": "claude", "task": "ask", "note": "fix auth", "number": "60", "hop": "3"}
    assert relay.next_dispatch(run, "no handoff", 6) is None
    assert relay.hops_so_far([{"body": "<!-- axar-agent:gemini hop=1 -->"}, {"body": "x"}]) == 1


def test_secrets_never_reach_the_model_or_the_comment():
    key = "AIza" + "x" * 35
    run = relay.Run("gemini", "audit", f"key {key}", 60, 1, "x")
    head, ctx = relay.build_prompt(run, f"token: {key}", "ghp_" + "a" * 30)
    assert key not in head + ctx and "ghp_" + "a" * 30 not in ctx
    assert key not in relay.answer_body(run, "gemini", f"found {key}")


def test_main_posts_answer_and_dispatches_claude(tmp_path, monkeypatch):
    ev = tmp_path / "e.json"
    ev.write_text(json.dumps(comment("/gemini ask kas auth on korras?")))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(ev))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "issue_comment")
    monkeypatch.setenv("GITHUB_REPOSITORY", "Erkki144/axar-network")
    calls = []

    def fake_gh(*args, input_text=None):
        calls.append((args, input_text))
        if args[:2] == ("api", "repos/Erkki144/axar-network/issues/60"):
            return json.dumps({"title": "t", "user": {"login": "Erkki144"}, "body": "b"})
        if "--paginate" in args:
            return json.dumps([[]])
        return ""

    monkeypatch.setattr(relay, "gh", fake_gh)
    seen = {}

    def fake_model(instruction, context, model):
        seen["ctx"] = context
        return "Leidsin vea.\nHANDOFF: claude paranda auth.py"

    assert relay.main(fake_model) == 0
    posted = [c for c in calls if "body=@-" in c[0]]
    assert posted and posted[0][1].startswith("<!-- axar-agent:gemini hop=1 -->")
    assert any(c[0][:3] == ("workflow", "run", "claude.yml") for c in calls)
    assert "git ls-files" in seen["ctx"]                     # issue (not PR): repository overview attached
