"""F135: identical displayed TOTP can occur in adjacent accepted time steps."""
from axar_pos import auth
from test_auth import world, settings, OWNER_PW  # noqa:F401


def test_overlapping_totp_windows_never_accept_same_displayed_code_twice(world, clock, monkeypatch):
    # Synthetic deterministic collision, not a real seed or brute-force probe.
    step = int(clock().timestamp()) // 30
    monkeypatch.setattr(auth, "totp_at", lambda secret, at: "123456" if at in (step, step+1) else "654321")
    body={"tenant_id":"t-a","login":"owner","password":OWNER_PW,"totp":"123456"}
    assert world.c.post("/api/v1/auth/login",json=body).status_code==200
    assert world.c.post("/api/v1/auth/login",json=body).status_code==401


def test_collision_after_clock_advances_is_not_a_replay_bypass(clock, monkeypatch):
    from datetime import timedelta
    step=int(clock().timestamp())//30
    monkeypatch.setattr(auth,"totp_at",lambda secret,at: "123456" if at in (step,step+2) else "654321")
    assert auth.totp_match("synthetic","123456",clock(),None)==step
    # Newly eligible window collides with the earlier consumed window.
    assert auth.totp_match("synthetic","123456",clock()+timedelta(seconds=30),step) is None
    # An unambiguous current code still works after the last accepted window.
    assert auth.totp_match("synthetic","654321",clock()+timedelta(seconds=30),step)==step+1
