"""Owner's decision 31.12: a manager's PIN is changed by the owner or by that manager, nobody else (F213).

With somebody else's PIN a manager could approve their own refund or cash-out as a second person."""

import pytest
from test_auth import MGR_PW, settings, world  # noqa: F401 - fixtures

BASE = "/api/v1/admin/staff"
SAYS = "only an owner or the manager themself can change the PIN of a manager"


@pytest.fixture()
def office(world):  # noqa: F811
    """The owner; Mart and Mari, managers of one place; Kati, a cashier there; Liis, manager of the whole company."""
    adm, loc = world.admin(), world.ids[("t-a", "L1")]
    ids = {"mart": world.staff(adm, "Mart", [("manager", loc)], "7351"),
           "mari": world.staff(adm, "Mari", [("cashier", loc), ("manager", loc)], "8462"),
           "liis": world.staff(adm, "Liis", [("manager", None)], "6618"),
           "kati": world.staff(adm, "Kati", [("cashier", loc)], "4829")}

    def sign_in(name):
        got = adm.put(f"{BASE}/{ids[name]}/credentials", {"login": name, "password": MGR_PW})
        assert got.status_code == 200, got.text
        return world.admin(login=name, password=MGR_PW, secret=got.json()["totp_secret"])

    return {"w": world, "adm": adm, "ids": ids, "dev": world.device(adm), **{n: sign_in(n) for n in ("mart", "liis")}}


def _refused(r):
    assert r.status_code == 403 and SAYS in r.text and "pin\":" not in r.text, r.text


@pytest.mark.parametrize("who,target", [("mart", "mari"), ("liis", "mart"), ("mart", "liis")])
def test_a_manager_never_gets_the_pin_of_another_manager(office, who, target):
    me, staff = office[who], office["ids"][target]
    for r in (me.put(f"{BASE}/{staff}/pin", {"pin": "5937"}), me.post(f"{BASE}/{staff}/pin/generate")):
        assert r.status_code == 403, r.text
        if (who, target) != ("mart", "liis"):              # there the place alone refuses already
            _refused(r)
    old = {"mari": "8462", "mart": "7351", "liis": "6618"}[target]
    office["w"].till(office["dev"], staff, old)            # the old one still opens the till: nothing was changed


def test_the_owner_and_the_manager_themself_change_it(office):
    w, ids = office["w"], office["ids"]
    assert office["adm"].put(f"{BASE}/{ids['mari']}/pin", {"pin": "5937"}).status_code == 204
    w.till(office["dev"], ids["mari"], "5937")
    open_till = w.till(office["dev"], ids["mart"], "7351")
    own = office["mart"].post(f"{BASE}/{ids['mart']}/pin/generate")
    assert own.status_code == 200, own.text
    assert open_till.get("/api/v1/auth/me").status_code == 401          # F197: also when one changes one's own
    assert office["mart"].get("/api/v1/auth/me").status_code == 200     # the office, where the PIN is shown, stays open
    w.till(office["dev"], ids["mart"], own.json()["pin"])


def test_a_refused_change_locks_nobodys_till(office):
    """Otherwise a manager could throw a colleague out of the till by trying."""
    till = office["w"].till(office["dev"], office["ids"]["mart"], "7351")
    _refused(office["liis"].post(f"{BASE}/{office['ids']['mart']}/pin/generate"))
    assert till.get("/api/v1/auth/me").status_code == 200


def test_a_manager_still_gives_the_people_of_the_place_their_pins(office):
    r = office["mart"].post(f"{BASE}/{office['ids']['kati']}/pin/generate")
    assert r.status_code == 200, r.text
    office["w"].till(office["dev"], office["ids"]["kati"], r.json()["pin"])


def test_leaving_and_coming_back_is_no_way_round(office):
    """Taking a manager back makes a new PIN, so that is the owner's as well."""
    mari = office["ids"]["mari"]
    assert office["adm"].post(f"{BASE}/{mari}/deactivate").status_code == 200
    _refused(office["mart"].post(f"{BASE}/{mari}/return"))
    row = next(x for x in office["adm"].get(BASE).json() if x["id"] == mari)
    assert row["active"] is False                          # nothing half done
    back = office["adm"].post(f"{BASE}/{mari}/return")
    assert back.status_code == 200, back.text
    office["w"].till(office["dev"], mari, back.json()["pin"])


@pytest.mark.parametrize("who,target", [("mart", "mari"), ("liis", "mart")])
def test_only_the_owner_takes_a_manager_out_of_work(office, who, target):
    """Owner's decision 01.01. What a manager is given only by the owner, a colleague does not take away."""
    w, staff = office["w"], office["ids"][target]
    r = office[who].post(f"{BASE}/{staff}/deactivate")
    assert r.status_code == 403 and "only an owner can take a manager out of work" in r.text, r.text
    w.till(office["dev"], staff, {"mari": "8462", "mart": "7351"}[target])       # works on as before
    assert office["mart"].get("/api/v1/auth/me").status_code == 200               # and the office session too
    assert office["adm"].post(f"{BASE}/{staff}/deactivate").status_code == 200


def test_a_manager_still_takes_a_cashier_out_of_work(office):
    assert office["mart"].post(f"{BASE}/{office['ids']['kati']}/deactivate").status_code == 200


ROLE = "only an owner can give or take the manager role"


def test_only_the_owner_makes_and_unmakes_a_manager(office):
    """Otherwise the PIN rule is walked round: take the role, give a PIN, give the role back; or add a manager of one's own."""
    loc, ids = office["w"].ids[("t-a", "L1")], office["ids"]

    def change(who, name, roles):
        row = next(x for x in office["adm"].get(BASE).json() if x["id"] == ids[name])
        return who.put(f"{BASE}/{ids[name]}", {"display_name": row["display_name"], "roles": roles,
                                               "register_ids": row["register_ids"], "version": row["version"]})

    mgr, cash, cook = ({"role": r, "location_id": loc} for r in ("manager", "cashier", "kitchen"))
    everywhere = {"role": "manager", "location_id": None}
    for who in (office["mart"], office["liis"]):
        made = [who.post(BASE, {"display_name": "Oma", "roles": [mgr], "register_ids": [], "generate_pin": True}),
                who.post(BASE, {"display_name": "Oma", "roles": [cash, mgr], "pin": "5937"}),
                change(who, "mari", [cash]), change(who, "mari", [cash, cook]), change(who, "kati", [cash, mgr])]
        assert [r.status_code for r in made] == [403] * 5 and all(ROLE in r.text for r in made), [r.text for r in made]
    moved = change(office["liis"], "mari", [cash, everywhere])                          # nor to another place
    assert moved.status_code == 403 and ROLE in moved.text
    assert change(office["mart"], "mari", [cash, cook, mgr]).status_code == 200         # the rest stays the manager's work
    assert change(office["mart"], "kati", [cook]).status_code == 200
    assert "Oma" not in [x["display_name"] for x in office["adm"].get(BASE).json()]
    assert change(office["adm"], "mari", [cash]).status_code == 200                     # the owner does both
    assert change(office["adm"], "mari", [cash, mgr]).status_code == 200


def test_the_list_says_whose_pin_one_may_change(office):
    names = {v: k for k, v in office["ids"].items()}
    seen = {names[x["id"]]: x["may_set_pin"] for x in office["liis"].get(BASE).json() if x["id"] in names}
    assert seen == {"mart": False, "mari": False, "liis": True, "kati": True}
    assert all(x["may_set_pin"] for x in office["adm"].get(BASE).json())
