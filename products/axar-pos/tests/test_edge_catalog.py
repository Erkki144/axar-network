"""#72 / #81 (P1-1d): prices and products changed in OFFICE reach a till that is already set up.

Before: the till went on selling at the price of its set-up day, and each such sale waited for review."""

import json
from datetime import timedelta

import pytest
from sqlalchemy import select
from test_auth import open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_drawer_sync import deliver, waiting
from test_edge_login import KATI
from test_edge_setup import central, code_for, make_till, till  # noqa: F401 - fixtures
from test_receipt_number_kept import at_centre, sell

from axar_pos import authority, catalog, edge_catalog, edge_sync
from axar_pos.models import (Device, Location, OutboxEvent, PosSettings, PriceList, PriceVersion, Product,
                             ProductBarcode, ProductGroup, Register, Sale, TaxRate)


@pytest.fixture
def kati(shop, till):
    assert till.enroll(code_for(shop)).status_code == 201
    k = till.unlock(KATI)
    open_drawer(k, till.rows(Register)[0].id, 1_000)
    return k


@pytest.fixture
def news(till, kati):
    till.clock_s = 0.0
    return edge_catalog.Refresher(till.app.state.request_factory, till.settings, lambda: till.clock_s)


def office(shop):
    return shop["w"].app.state.session_factory.begin()


def coffee(s):
    return s.scalar(select(Product).where(Product.tenant_id == "t-a", Product.sku == "KOHV"))


def publish(shop, cents, *, at=None, price_list=None, sku="KOHV"):
    now = shop["w"].clock()
    with office(shop) as s:
        p = s.scalar(select(Product).where(Product.tenant_id == "t-a", Product.sku == sku))
        v = catalog.propose_price(s, "t-a", product_id=p.id, actor="a", now=now, price_list_id=price_list, price_cents=cents,
                                  valid_from=at)
        s.flush()
        catalog.approve_price(s, "t-a", v.id, approver="b", now=now)


def menu(kati, reg):
    return {p["sku"]: p for p in kati.get(f"/api/v1/products?register_id={reg}").json()}


def test_a_new_price_reaches_the_till_and_its_sale_is_accepted(shop, till, kati, news):
    assert news.round() == 0                                  # nothing changed since the set-up
    publish(shop, 300)
    assert news.round() > 0
    assert menu(kati, shop["reg"])["KOHV"]["price_cents"] == 300
    label = sell(kati, till)
    deliver(till)
    assert waiting(shop) == [] and at_centre(shop) == {label: (300, 1)}
    assert news.round() == 0


def test_a_sale_made_before_the_change_keeps_its_price(shop, till, kati, news):
    label = sell(kati, till)
    shop["w"].clock.at += timedelta(minutes=5)
    publish(shop, 300)
    news.round()
    deliver(till)
    assert waiting(shop) == [] and at_centre(shop) == {label: (250, 1)}


def test_a_future_price_arrives_early_and_starts_on_time(shop, till, kati, news):
    publish(shop, 300, at=shop["w"].clock() + timedelta(minutes=10))
    news.round()
    assert menu(kati, shop["reg"])["KOHV"]["price_cents"] == 250
    till.up = False                                           # no line when it starts
    shop["w"].clock.at += timedelta(minutes=11)
    assert menu(kati, shop["reg"])["KOHV"]["price_cents"] == 300


def test_everything_office_changes_is_taken_over(shop, till, kati, news):
    w = shop["w"]
    with office(shop) as s:
        p = coffee(s)
        parent, child = ProductGroup(tenant_id="t-a", name="Joogid"), ProductGroup(tenant_id="t-a", name="Soojad")
        s.add_all([child, parent])
        s.flush()
        child.parent_id = parent.id                           # the parent has the higher id
        extra = Product(tenant_id="t-a", sku="TEE", name="Tee", price_cents=0, group_id=child.id)
        pl = PriceList(tenant_id="t-a", name="Terrass")
        s.add_all([extra, pl])
        s.flush()
        extra.prep_station = None
        p.name, p.active, p.variant_of_id = "Kohv suur", False, extra.id
        s.add(ProductBarcode(tenant_id="t-a", product_id=extra.id, code="4740001"))
        s.get(Location, w.ids[("t-a", "L1")]).price_list_id = pl.id
        s.get(Register, shop["reg"]).name = "Uus nimi"
        lim = s.get(PosSettings, "t-a") or PosSettings(tenant_id="t-a", updated_at=w.clock(), updated_by="x")
        lim.discount_free_pct = 3
        s.add(lim)
        list_id = pl.id
    publish(shop, 180, sku="TEE")
    publish(shop, 210, price_list=list_id, sku="TEE")
    assert news.round() > 0
    tee = menu(kati, shop["reg"])["TEE"]
    assert tee["price_cents"] == 210                          # the place's own list wins
    got = {x.sku: x for x in till.rows(Product)}
    assert (got["KOHV"].name, got["KOHV"].active, got["KOHV"].variant_of_id) == ("Kohv suur", False, tee["id"])
    assert got["TEE"].prep_station is None
    groups = {x.name: x for x in till.rows(ProductGroup)}
    assert groups["Soojad"].parent_id == groups["Joogid"].id
    assert [(x.code, x.product_id) for x in till.rows(ProductBarcode) if x.code == "4740001"] == [("4740001", tee["id"])]
    assert till.rows(Register)[0].name == "Uus nimi" and till.rows(PosSettings)[0].discount_free_pct == 3
    events = [x for x in till.rows(OutboxEvent) if x.type == "catalog.synced"]
    assert len(events) == 1                                   # the open page is told once
    assert news.round() == 0


def test_a_barcode_moves_to_another_product(shop, till, kati, news):
    with office(shop) as s:
        a, b = coffee(s), Product(tenant_id="t-a", sku="TEE", name="Tee", price_cents=180)
        s.add(b)
        s.flush()
        s.add_all([ProductBarcode(tenant_id="t-a", product_id=a.id, code="111"),
                   ProductBarcode(tenant_id="t-a", product_id=b.id, code="222")])
        ids = a.id, b.id
    news.round()
    with office(shop) as s:
        rows = {x.code: x for x in s.scalars(select(ProductBarcode).where(ProductBarcode.code.in_(["111", "222"])))}
        rows["111"].product_id = ids[1]
        s.delete(rows["222"])
    news.round()
    assert {x.code: x.product_id for x in till.rows(ProductBarcode) if x.code in ("111", "222")} == {"111": ids[1]}


def test_a_till_set_up_without_a_prefix_gets_one(shop, till, kati, news):
    with office(shop) as s:
        s.get(Register, shop["reg"]).receipt_prefix = None
    with till.f.begin() as s:
        s.get(Register, shop["reg"]).receipt_prefix = None
    assert sell(kati, till) == "1"
    news.round()
    assert sell(kati, till) == f"K{shop['reg']}-000002"
    assert central(shop, Register, Register.id == shop["reg"])[0].receipt_prefix == f"K{shop['reg']}"


def test_the_receipt_series_follows_office_but_never_goes_back(shop, till, kati, news):
    with till.f.begin() as s:
        s.get(Register, shop["reg"]).receipt_floor = 40
    with office(shop) as s:
        s.get(Register, shop["reg"]).receipt_floor = 20
    news.round()
    assert till.rows(Register)[0].receipt_floor == 40
    with office(shop) as s:
        reg = s.get(Register, shop["reg"])
        reg.receipt_prefix, reg.receipt_floor = "UUS", 500
    news.round()
    assert sell(kati, till) == "UUS-000500"


def snapshot(till):
    return [sorted((x.id, x.name if hasattr(x, "name") else None, getattr(x, "price_cents", None)) for x in till.rows(m))
            for m in (Product, PriceVersion, ProductBarcode, TaxRate)]


def forge(shop, till, change):
    """An answer the centre really signed, with other goods in it."""
    key = shop["w"].app.state.settings.secret_key
    with shop["w"].app.state.session_factory() as s:
        out = edge_catalog.answer(s, s.get(Device, till.settings.edge_device_id), None, key)
    b = json.loads(out["body"])
    change(b)
    text = authority._canonical(b)
    return {**out, "body": text, "signature": authority._sign(key, text)}


@pytest.mark.parametrize("change", [
    lambda b: b["goods"]["products"].pop(),                                   # e.g. a filtered answer
    lambda b: b["goods"].update(products=[]),
    lambda b: b["goods"].update(tax_rates=[]),
    lambda b: b["goods"]["register"].update(id=999),
    lambda b: b["goods"]["tenant"].update(id="t-b"),
    lambda b: b.update(device_id="another"),
    lambda b: b.update(kind="permissions"),
    lambda b: b["goods"].pop("limits"),                                       # late in the transaction
    lambda b: b["goods"]["products"][0].update(unknown=1),
])
def test_an_unusable_set_changes_nothing(shop, till, kati, news, change):
    def bad(b):
        b["goods"]["products"][0]["name"] = "VALE"
        change(b)
    answer = forge(shop, till, bad)
    before = snapshot(till)
    till.tamper = lambda st, d: (200, answer)
    assert news.round() is None and news.problem
    assert snapshot(till) == before and news.version is None
    till.tamper = lambda st, d: (st, d)
    assert news.round() == 0 and news.problem is None


@pytest.mark.parametrize("tamper", [
    lambda st, d: (200, {**d, "body": d["body"].replace("250", "1")}),
    lambda st, d: (200, {**d, "signature": None}),
    lambda st, d: (200, {**d, "device_id": "another"}),
    lambda st, d: (200, {**d, "body": None}),                                 # "unchanged" to a till that has nothing
    lambda st, d: (200, None), lambda st, d: (500, d), lambda st, d: (200, ["x"])])
def test_only_the_centres_signed_answer_counts(shop, till, kati, news, tamper):
    publish(shop, 300)
    before = snapshot(till)
    till.tamper = tamper
    assert news.round() is None and news.problem
    assert snapshot(till) == before


def test_no_line_or_an_older_centre_is_not_a_fault(shop, till, kati, news):
    till.up = False
    assert news.round() is None and news.problem is None
    till.up, till.tamper = True, lambda st, d: (404, None)
    assert news.round() is None and news.problem is None


def test_it_asks_every_half_minute_and_the_answer_is_short_when_nothing_changed(shop, till, kati, news):
    seen = []
    till.tamper = lambda st, d: (seen.append(d), (st, d))[1]
    assert news.due()
    news.round()
    assert not news.due()
    till.clock_s += edge_catalog.EVERY_S
    assert news.due()
    news.round()
    assert seen[0]["body"] and seen[1]["body"] is None and seen[0]["version"] == seen[1]["version"]


def test_the_sending_thread_does_it(shop, till, kati, monkeypatch):
    publish(shop, 300)
    r = edge_sync.Runner(till.app.state.request_factory, till.settings)
    pauses = iter([False, True])
    monkeypatch.setattr(r._stop, "wait", lambda _t: next(pauses))
    r._loop()
    assert menu(kati, shop["reg"])["KOHV"]["price_cents"] == 300


def test_a_till_made_by_hand_is_left_alone(shop, till, kati, news):
    till.settings.edge_state = None                          # its ids are not the centre's
    assert not news.due()


def test_the_page_hears_of_a_problem(shop, till, kati):
    assert kati.get("/api/v1/sync/status").json()["catalog_problem"] is False


def test_only_an_enrolled_till_may_ask(shop, till, kati):
    c = shop["w"].c
    path = "/api/v1/sync/catalog"
    assert c.post(path, json={}).status_code == 401
    assert c.post(path, json={}, headers={"X-Device-Token": "nonsense"}).status_code == 401
    ok = c.post(path, json={}, headers={"X-Device-Token": till.token})
    assert ok.status_code == 200
    text = ok.json()["body"]
    assert not any(x in text for x in ("cost", "staff", "pin", "t-b"))
    r = shop["w"].admin().post(f"/api/v1/admin/devices/{till.settings.edge_device_id}/revoke", {})
    assert r.status_code in (200, 204), r.text
    assert c.post(path, json={}, headers={"X-Device-Token": till.token}).status_code == 401
    assert central(shop, Sale) == []


def publish_menu(shop, label, version=0):
    from axar_pos import menu_studio
    with office(shop) as s:
        p = coffee(s)
        location = s.get(Register, shop["reg"]).location_id
        body = menu_studio.SaveIn(expected_version=version, layout={
            "groups": [{"key": "drinks", "label": "Joogid"}],
            "placements": [{"key": "coffee", "group_key": "drinks", "product_id": p.id, "label": label}]})
        draft, _ = menu_studio.save(s, "t-a", location, body, "office", shop["w"].clock())
        result, _ = menu_studio.publish(s, "t-a", location, draft["version"], "office", shop["w"].clock())
        return result


def test_published_menu_reaches_bound_edge_and_survives_restart(shop, till, kati, news):
    from axar_pos.models import MenuPublication
    first = publish_menu(shop, "Hommikukohv")
    assert news.round() > 0
    local = kati.get('/api/v1/menu').json()
    assert local["published"]["layout"] == first["layout"]
    assert local["published"]["revision"] == first["revision"]
    assert local["products"][0]["price_cents"] == 250
    assert news.round() == 0
    second = publish_menu(shop, "Õhtukohv", first["revision"])
    assert news.round() > 0
    assert len(till.rows(MenuPublication)) == 2
    till.up = False
    till.start()
    k = till.unlock(KATI)
    assert k.get('/api/v1/menu').json()["published"]["layout"] == second["layout"]
    label = sell(k, till)
    till.up = True
    for _ in range(3):
        deliver(till)
    assert waiting(shop) == [] and at_centre(shop) == {label: (250, 1)}
    assert len(till.rows(MenuPublication)) == 2


def test_edge_menu_rejects_signed_older_and_foreign_publication_atomically(shop, till, kati, news):
    from axar_pos.models import MenuPublication
    first = publish_menu(shop, "Vana")
    # Save the genuinely signed older response without ever applying it.
    # PK uniqueness alone cannot stop this replay: the old id is absent.
    old = forge(shop, till, lambda b: None)
    second = publish_menu(shop, "Uus", first["revision"])
    assert news.round() > 0
    assert len(till.rows(MenuPublication)) == 1
    till.start()
    ref = edge_catalog.Refresher(till.app.state.request_factory, till.settings)
    till.tamper = lambda st, d: (200, old)
    assert ref.round() is None and ref.problem
    assert len(till.rows(MenuPublication)) == 1
    # Even a correctly signed answer for this device cannot substitute another location's layout.
    def wrong(b):
        b["goods"]["menu_publication"]["location_id"] += 1
        b["goods"]["products"][0]["name"] = "VALE"
    till.tamper = lambda st, d: (200, forge(shop, till, wrong))
    before = snapshot(till)
    assert ref.round() is None and ref.problem
    assert snapshot(till) == before
    assert len(till.rows(MenuPublication)) == 1
    till.tamper = lambda st, d: (st, d)
    assert ref.round() == 0
    k = till.unlock(KATI)
    assert k.get('/api/v1/menu').json()["published"]["layout"] == second["layout"]


def test_edge_menu_draft_and_other_outlet_are_not_sent(shop, till, kati, news):
    from axar_pos import menu_studio
    from axar_pos.models import MenuPublication
    with office(shop) as s:
        pid = coffee(s).id
        here = s.get(Register, shop["reg"]).location_id
        elsewhere = shop["w"].ids[("t-a", "L2")]
        body = menu_studio.SaveIn(expected_version=0, layout={
            "groups": [{"key": "g", "label": "Grupp"}],
            "placements": [{"key": "p", "group_key": "g", "product_id": pid, "label": "Teise koha nupp"}]})
        menu_studio.save(s, "t-a", here, body, "office", shop["w"].clock())  # draft only
        draft, _ = menu_studio.save(s, "t-a", elsewhere, body, "office", shop["w"].clock())
        menu_studio.publish(s, "t-a", elsewhere, draft["version"], "office", shop["w"].clock())
    assert news.round() == 0
    assert kati.get('/api/v1/menu').json()["published"] is None
    assert till.rows(MenuPublication) == []


@pytest.mark.parametrize("operation", ["missing", "null", "hash", "same-revision"])
def test_edge_menu_never_silently_replaces_known_revision(shop, till, kati, news, operation):
    import hashlib
    from axar_pos.models import MenuPublication
    first = publish_menu(shop, "Ehtne")
    assert news.round() > 0
    def changed(b):
        goods = b["goods"]
        if operation == "missing":
            goods.pop("menu_publication")
        elif operation == "null":
            goods["menu_publication"] = None
        elif operation == "hash":
            goods["menu_publication"]["layout_hash"] = "0"*64
        else:
            p = goods["menu_publication"]
            p["layout"] = p["layout"].replace("Ehtne", "Vale")
            p["layout_hash"] = hashlib.sha256(p["layout"].encode()).hexdigest()
    answer = forge(shop, till, changed)
    till.tamper = lambda st, d: (200, answer)
    # Force a full answer (as after restart), not the unchanged response.
    news.version = None
    result = news.round()
    if operation == "missing":     # legacy centre: does not know menus, no erase
        assert result == 0 and news.problem is None
    else:
        assert result is None and news.problem
    assert len(till.rows(MenuPublication)) == 1
    assert kati.get('/api/v1/menu').json()["published"]["layout"] == first["layout"]
