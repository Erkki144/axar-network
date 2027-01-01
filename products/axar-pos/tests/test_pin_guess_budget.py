"""F193/F194: how many wrong PINs a till takes, whoever stands at it.

A PIN has four digits, so the lockout IS the protection. The person guessing a manager's PIN usually has a
PIN of their own on the same till: a correct PIN in between must not buy them more guesses, on the centre or
on the till's own node. And a long row of wrong ones must never end the lockout."""

from datetime import timedelta

import pytest
from sqlalchemy import select
from test_auth import OWNER_PW, TEST_KEY, Client, settings, shop, world  # noqa: F401 - fixtures
from test_edge_login import KATI, MART, edge  # noqa: F401 - fixtures

from axar_pos import auth
from axar_pos.models import AuthEvent, Device

DAY = timedelta(hours=24)


def login(http, dev, pin):
    return http.post("/api/v1/auth/pin-login", json={"pin": pin}, headers={"X-Device-Token": dev})


def step_up(http, dev, token, pin):
    """The cashier's own open session asks for a manager's PIN (no sale is needed to ask)."""
    return Client(http, token, dev).post("/api/v1/auth/approvals", {
        "action": "drawer_close", "pin": pin, "request": {"drawer_id": 1, "counted_cents": 100}})


def wrong_pins():
    known = {KATI, MART, "9164"}
    return (p for p in (f"{n:04d}" for n in range(2000, 9999)) if p not in known)


def guess_for_a_day(app, http, dev, clock):
    """Four guesses, own PIN, four guesses ... and back the second a lock ends. Returns the number of
    guesses the till really checked in 24 hours."""
    pins, checked, end = wrong_pins(), 0, clock.at + DAY
    while clock.at < end:
        mine = login(http, dev, KATI)
        answers = [mine.status_code]
        if mine.status_code == 200:
            for _ in range(auth.LOCK_AFTER - 1):
                answers.append(step_up(http, dev, mine.json()["token"], next(pins)).status_code)
        assert set(answers) <= {200, 401, 429}, answers
        checked += answers.count(401)
        assert checked < 200, "nothing stops the guessing"
        if 429 in answers:
            with app.state.session_factory() as s:
                until = s.scalar(select(Device.pin_locked_until).where(Device.token_hash == auth.token_hash(dev)))
            assert until > clock.at
            clock.at = until
    return checked


# ------------------------------------------------------------------ F193: own PIN in between


def test_ones_own_pin_does_not_buy_more_guesses(shop, world):
    http, dev, clock = world.c, shop["dev"], world.clock
    pins, checked = wrong_pins(), 0
    while True:
        mine = login(http, dev, KATI)
        assert mine.status_code == 200, mine.text
        got = [step_up(http, dev, mine.json()["token"], next(pins)).status_code for _ in range(auth.LOCK_AFTER - 1)]
        checked += got.count(401)
        assert checked <= auth.PIN_BUDGET + 1, "nothing stops the guessing"
        if 429 in got:
            break
    assert checked == auth.PIN_BUDGET + 1
    # The right PIN is no answer either while the till is locked, and it does not end the lock ...
    assert step_up(http, dev, mine.json()["token"], MART).status_code == 429
    assert login(http, dev, KATI).status_code == 429
    clock.at += auth.LOCK_BASE + timedelta(seconds=1)
    # ... afterwards everybody works again, but the next wrong one locks at once, and for longer.
    mine = login(http, dev, KATI)
    assert mine.status_code == 200
    assert step_up(http, dev, mine.json()["token"], MART).status_code == 201
    assert login(http, dev, next(pins)).status_code == 401
    clock.at += auth.LOCK_BASE + timedelta(seconds=1)
    assert login(http, dev, KATI).status_code == 429
    clock.at += auth.LOCK_BASE
    assert login(http, dev, KATI).status_code == 200


def test_a_whole_day_of_guessing_at_the_centre_stays_small(shop, world):
    assert guess_for_a_day(world.app, world.c, shop["dev"], world.clock) <= 60       # of 10 000


def test_a_whole_day_of_guessing_without_the_centre_stays_small(edge):
    edge.unlock(KATI)
    edge.up = False
    assert guess_for_a_day(edge.app, edge.http, edge.shop["dev"], edge.clock) <= 60


def test_a_yes_from_the_centre_does_not_reopen_guessing_on_the_till(edge):
    """The till checks a manager's step-up itself, so the centre knows nothing of these guesses."""
    http, dev, pins, answer = edge.http, edge.shop["dev"], wrong_pins(), 401
    while answer == 401:
        mine = edge.login(KATI).json()["token"]
        for _ in range(auth.LOCK_AFTER - 1):
            answer = step_up(http, dev, mine, next(pins)).status_code
    assert answer == 429
    mine = edge.login(KATI)                             # the centre lets them in, and they may sell ...
    assert mine.status_code == 200
    assert step_up(http, dev, mine.json()["token"], next(pins)).status_code == 429     # ... but not guess on
    edge.clock.at += DAY + auth.LOCK_MAX
    assert guess_for_a_day(edge.app, edge.http, edge.shop["dev"], edge.clock) <= 60
    edge.clock.at += DAY + auth.LOCK_MAX
    edge.unlock(MART)
    mine = edge.login(KATI)
    assert step_up(edge.http, edge.shop["dev"], mine.json()["token"], MART).status_code == 201


def test_ordinary_typing_mistakes_never_lock_the_till(shop, world):
    pins = wrong_pins()
    for _ in range(auth.PIN_BUDGET):                    # one slip per unlock, a whole day's allowance
        assert login(world.c, shop["dev"], next(pins)).status_code == 401
        assert login(world.c, shop["dev"], KATI).status_code == 200
        world.clock.at += timedelta(minutes=20)
    world.clock.at += DAY                               # and the next day starts from nothing
    for _ in range(auth.LOCK_AFTER - 1):
        assert login(world.c, shop["dev"], next(pins)).status_code == 401
    assert login(world.c, shop["dev"], KATI).status_code == 200


def test_the_allowance_is_the_tills_own_and_only_checked_pins_count(shop, world):
    pins, other = wrong_pins(), world.device(world.admin(), reg="R2", name="Kassa 2")
    for _ in range(auth.PIN_BUDGET + 5):                # a named person is refused before any PIN is checked
        r = world.c.post("/api/v1/auth/pin-login", json={"pin": MART, "staff_id": shop["manager"]},
                         headers={"X-Device-Token": shop["dev"]})
        assert r.status_code == 403
    for _ in range(auth.PIN_BUDGET):
        assert login(world.c, shop["dev"], next(pins)).status_code == 401
        assert login(world.c, shop["dev"], KATI).status_code == 200
    assert login(world.c, shop["dev"], next(pins)).status_code == 401
    assert login(world.c, shop["dev"], KATI).status_code == 429
    assert login(world.c, other, KATI).status_code == 200


# ------------------------------------------------------------------ F194: a long row of wrong ones


def test_the_wait_has_a_ceiling_after_any_number_of_failures():
    waits = [auth._backoff(n) for n in range(auth.LOCK_AFTER, 3000)]
    assert waits[0] == auth.LOCK_BASE and waits == sorted(waits) and waits[-1] == auth.LOCK_MAX


def test_the_hundredth_wrong_pin_still_locks_and_is_still_written_down(shop, world):
    pins = wrong_pins()
    for n in range(100):
        assert login(world.c, shop["dev"], next(pins)).status_code == 401, n
        world.clock.at += auth.LOCK_MAX + timedelta(seconds=1)
    assert login(world.c, shop["dev"], next(pins)).status_code == 401
    assert login(world.c, shop["dev"], KATI).status_code == 429
    with world.app.state.session_factory() as s:
        from axar_pos.db import bind_tenant

        bind_tenant(s, "t-a")
        assert s.scalar(select(Device.failed_pin_attempts)) == 101
        assert len(s.scalars(select(AuthEvent).where(AuthEvent.event == "login.pin",
                                                     AuthEvent.outcome == "fail")).all()) == 101


def test_the_hundredth_wrong_password_still_locks(world):
    """Straight at ``auth``: the limit per address in front of it is of the process and forgets at a restart."""
    box, settings_ = auth.SecretBox(TEST_KEY), world.app.state.settings

    def office(password):
        with world.app.state.session_factory() as s:
            auth.password_login(s, tenant_id="t-a", login="owner", password=password, box=box, settings=settings_,
                                totp=world.totp(world.owner_secrets["t-a"]), now=world.clock.at, ip=None)

    for _ in range(100):
        world.clock.at += auth.LOCK_MAX
        with pytest.raises(auth.InvalidCredentials):
            office("wrong-password-1")
    with pytest.raises(auth.Locked):
        office(OWNER_PW)
    world.clock.at += auth.LOCK_MAX
    office(OWNER_PW)
