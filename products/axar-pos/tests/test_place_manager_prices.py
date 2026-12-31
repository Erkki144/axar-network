"""Owner 28.12: the manager of a place may propose the prices of that place; the whole company's manager or the
owner approves. Real sessions: the demo identity has every right. The two places may be asked in either order."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import func, select

from axar_pos.models import Location, PriceList, PriceVersion
from test_auth import MGR_PW, settings, shop, world  # noqa: F401 - fixtures


@pytest.fixture
def team(shop, world):  # noqa: F811
    adm = shop["adm"]

    def person(name, login, where, pin):
        who = world.staff(adm, name, [("manager", where)], pin)
        secret = adm.put(f"/api/v1/admin/staff/{who}/credentials", {"login": login, "password": MGR_PW}).json()["totp_secret"]
        return world.admin(login=login, password=MGR_PW, secret=secret)
    one, two = world.ids[("t-a", "L1")], world.ids[("t-a", "L2")]
    boss = person("Liis", "liis", None, "6618")
    made = adm.post("/api/v1/catalog/products", {"sku": "SELJ", "name": "Seljanka", "base_price_cents": 650}).json()
    assert boss.post(f"/api/v1/pricing/prices/{made['price_draft']['id']}/approve", {}).status_code == 200
    return {"adm": adm, "boss": boss, "pid": made["product"]["id"], "one": one, "two": two, "w": world,
            "mari": person("Mari", "mari", one, "9264"), "jaan": person("Jaan", "jaan", two, "5183")}


def ask(t, who, *prices):
    return t[who].post(f"/api/v1/pricing/products/{t['pid']}/prices", {"prices": list(prices)})


def rows(t, who):
    return {tuple(x["id"] for x in r["places"]): r for r in t[who].get(f"/api/v1/catalog/products/{t['pid']}").json()["places"]}


def stored(t):
    with t["w"].app.state.session_factory() as s:
        return [s.scalar(select(func.count()).select_from(m).filter_by(tenant_id="t-a")) for m in (PriceVersion, PriceList)]


def test_a_place_manager_proposes_and_the_whole_company_approves(team):
    t = team
    assert {k: r["yours"] for k, r in rows(t, "mari").items()} == {(t["one"],): True, (t["two"],): False}
    assert all(r["yours"] for r in rows(t, "boss").values())
    r = ask(t, "mari", {"location_id": t["one"], "price_cents": 700})
    assert r.status_code == 201, r.text
    v = r.json()[0]["id"]
    assert rows(t, "mari")[(t["one"],)]["price_cents"] == 650                   # a proposal changes nothing yet
    for who in ("mari", "jaan"):
        assert t[who].post(f"/api/v1/pricing/prices/{v}/approve", {}).status_code == 403
        assert t[who].post("/api/v1/pricing/prices/approve", {"version_ids": [v]}).status_code == 403
        assert t[who].post(f"/api/v1/pricing/prices/{v}/reject", {}).status_code == 403
    assert t["jaan"].post(f"/api/v1/pricing/prices/{v}/withdraw", {}).status_code == 403
    assert t["boss"].post(f"/api/v1/pricing/prices/{v}/approve", {}).status_code == 200
    now = rows(t, "mari")
    assert (now[(t["one"],)]["price_cents"], now[(t["two"],)]["price_cents"]) == (700, 650)
    mine = now[(t["one"],)]["price_list_id"]                                    # the second time the place has its own list
    again = ask(t, "mari", {"price_list_id": mine, "price_cents": None, "follows_base": True})
    assert again.status_code == 201, again.text
    assert t["mari"].post(f"/api/v1/pricing/prices/{again.json()[0]['id']}/withdraw", {}).status_code == 200


@pytest.mark.parametrize("first", [True, False])
def test_nothing_that_reaches_further(team, first):
    t = team
    own = {"location_id": t["one"], "price_cents": 700}
    before = stored(t)
    for more in ({"price_cents": 990}, {"location_id": t["two"], "price_cents": 990}):
        assert ask(t, "mari", more).status_code == 403
        assert ask(t, "mari", *((own, more) if first else (more, own))).status_code == 403
    assert t["mari"].post(f"/api/v1/pricing/outlets/{t['one']}/own-list", {}).status_code == 403
    assert t["mari"].post("/api/v1/pricing/prices", {"product_id": t["pid"], "price_cents": 990}).status_code == 403
    assert stored(t) == before                                                  # not even an empty price list is left


def test_a_shared_or_unused_list_belongs_to_the_whole_company(team):
    t = team
    lists = [t["adm"].post("/api/v1/pricing/lists", {"name": n}).json()["id"] for n in ("Ühine", "Tulevane")]
    with t["w"].app.state.session_factory() as s:
        for loc in s.scalars(select(Location).where(Location.id.in_([t["one"], t["two"]]))):
            loc.price_list_id = lists[0]
        s.commit()
    assert [r["yours"] for r in rows(t, "mari").values()] == [False, False]
    for pl in lists:
        assert ask(t, "mari", {"price_list_id": pl, "price_cents": 700}).status_code == 403
    assert t["adm"].post(f"/api/v1/pricing/outlets/{t['one']}/own-list", {}).status_code == 201
    mine = next(r for k, r in rows(t, "mari").items() if k == (t["one"],))
    assert mine["yours"] and ask(t, "mari", {"price_list_id": mine["price_list_id"], "price_cents": 700}).status_code == 201


def test_a_till_worker_and_another_company_have_no_way_in(team, shop):  # noqa: F811
    t = team
    body = {"prices": [{"location_id": t["one"], "price_cents": 700}]}
    assert shop["till"].post(f"/api/v1/pricing/products/{t['pid']}/prices", body).status_code == 403
    other = t["w"].ids[("t-b", "L1")] if ("t-b", "L1") in t["w"].ids else 10**6
    assert ask(t, "mari", {"location_id": other, "price_cents": 700}).status_code in (403, 404)


@pytest.mark.parametrize("who", ["adm", "boss"])
def test_a_save_answers_with_the_card_the_same_person_reads(team, who):
    """The card of a new product had no „yours“ until it was read again: the form drew other fields than after a reload."""
    t = team
    read = lambda pid: t[who].get(f"/api/v1/catalog/products/{pid}").json()          # noqa: E731
    made = t[who].post("/api/v1/catalog/products", {"name": "Borš", "base_price_cents": 590}).json()["product"]
    assert made == read(made["id"])
    assert {tuple(x["id"] for x in r["places"]): r["yours"] for r in made["places"]} == {(t["one"],): True, (t["two"],): True}
    saved = t[who].put(f"/api/v1/catalog/products/{made['id']}", {"version": made["version"], "name": "Boršš"})
    assert saved.status_code == 200 and saved.json() == read(made["id"])
    variant = t[who].post(f"/api/v1/catalog/products/{made['id']}/variants", {"label": "suur", "base_price_cents": 790})
    assert variant.status_code == 201 and variant.json()["product"] == read(variant.json()["product"]["id"])
    asked = t[who].post(f"/api/v1/pricing/products/{made['id']}/prices", {"prices": [
        {"location_id": t["one"], "price_cents": 610}, {"location_id": t["two"], "price_cents": 620}]})
    assert asked.status_code == 201, asked.text
    by_id = lambda rows: {v["id"]: v for v in rows}                                   # noqa: E731
    assert by_id(asked.json()).items() <= by_id(read(made["id"])["pending"]).items()


@pytest.mark.parametrize("who,own", [("mari", "one"), ("jaan", "two")])
def test_a_place_manager_saves_no_product_and_reads_back_the_own_proposal(team, who, own):
    t = team
    card = t[who].get(f"/api/v1/catalog/products/{t['pid']}").json()
    assert {tuple(x["id"] for x in r["places"]): r["yours"] for r in card["places"]} == {(t["one"],): own == "one", (t["two"],): own == "two"}
    path = f"/api/v1/catalog/products/{t['pid']}"
    assert t[who].post("/api/v1/catalog/products", {"name": "Borš", "base_price_cents": 590}).status_code == 403
    assert t[who].put(path, {"version": card["version"], "name": "Borš"}).status_code == 403
    assert t[who].post(f"{path}/variants", {"label": "suur", "base_price_cents": 790}).status_code == 403
    assert t[who].get(path).json() == card
    asked = ask(t, who, {"location_id": t[own], "price_cents": 700}).json()
    assert asked == t[who].get(path).json()["pending"]
    assert asked == [
        {k: v[k] for k in asked[0]} for v in t[who].get("/api/v1/pricing/prices/pending").json() if v["id"] == asked[0]["id"]]


def test_every_product_card_leaves_through_one_door():
    """A new route that answers with a bare card would miss what depends on the person."""
    src = (Path(__file__).resolve().parents[1] / "axar_pos/api.py").read_text(encoding="utf-8")
    assert src.count("catalog.product_card(") == 1 and src.count("card_for(who, s, ") == 5


def test_time_prices_follow_the_same_rights(team):
    """Owner 30.12 (docs/AJAHINNAD_K7.md, rule 6): the own place's; every place's and every approval need the whole company."""
    t = team
    url = f"/api/v1/pricing/products/{t['pid']}/time-prices"

    def new(who, where, **kw):
        return t[who].post(url, {"location_id": where, "price_cents": 550, "days": 31, "from_minute": 660, "to_minute": 840, **kw})
    for where in (None, t["two"]):
        assert new("mari", where).status_code == 403
    assert t["boss"].get(url).json()["rows"] == []                              # nothing is left of a refused one
    made = new("mari", t["one"])
    assert made.status_code == 201, made.text
    v = f"/api/v1/pricing/time-prices/{made.json()['id']}"
    everywhere = new("adm", None, from_minute=900, to_minute=960)
    assert everywhere.status_code == 201, everywhere.text
    all_places = f"/api/v1/pricing/time-prices/{everywhere.json()['id']}"
    for who in ("mari", "jaan"):
        for x in (v, all_places):
            assert t[who].post(f"{x}/approve", {}).status_code == 403
        assert t[who].post(f"{all_places}/reject", {}).status_code == 403
    assert t["jaan"].post(f"{v}/reject", {}).status_code in (403, 404)
    assert made.json()["id"] not in str(t["jaan"].get(url).json()["rows"])      # another place's prices are not shown
    assert [r["id"] for r in t["mari"].get(url).json()["rows"]] != []
    for x in (v, all_places):
        assert t["boss"].post(f"{x}/approve", {}).status_code == 200
    assert t["jaan"].post(f"{v}/end", {}).status_code in (403, 404)
    assert t["mari"].post(f"{all_places}/end", {}).status_code == 403
    assert t["mari"].post(f"{v}/end", {}).status_code == 200
