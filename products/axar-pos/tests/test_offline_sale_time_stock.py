"""The moment of an offline sale in stock, on an ENROLLED till with signed permissions
(see test_offline_sale_time.py). Simulated money only."""

from datetime import timedelta

from sqlalchemy import select

from axar_pos import inventory, reconcile, services, worker
from axar_pos.db import bind_tenant
from axar_pos.models import Sale, StockMovement
from test_auth import settings, shop, world  # noqa: F401 - fixtures
from test_inventory import KG, deliver
from test_offline_authority import ready, till  # noqa: F401 - fixture


def test_enrolled_till_stock_moves_at_the_sale_and_a_later_count_is_not_charged_twice(till, shop, settings):  # noqa: F811
    """Real permissions, stock and a count between the sale and its arrival."""
    adm, app = shop["adm"], shop["w"].app

    def created(path, data):
        r = adm.post(path, data)
        assert r.status_code == 201, r.text
        return r.json()["id"]
    wh = created("/api/v1/inventory/warehouses", {"location_id": shop["loc"], "code": "W1", "name": "Ladu",
                                                  "is_default": True})
    item = created("/api/v1/inventory/items", {"sku": "PACK", "name": "Pakk", "kind": "resale", "uom": "pcs"})
    sup = created("/api/v1/inventory/suppliers", {"code": "SUP", "name": "Tarnija"})
    pid = next(p["id"] for p in shop["till"].get("/api/v1/products").json() if p["sku"] == "KOHV")
    assert adm.post("/api/v1/inventory/sell-item", {"product_id": pid, "item_id": item}).status_code == 200
    deliver({"m": adm, "wh": wh, "potato": item, "sup": sup}, qty=10 * KG, net=1000)
    kati = ready(till)
    till.up = False
    assert kati.sell([("KOHV", 2)], 1000, register="L1R1").status_code == 201
    made = till.clock()
    till.clock.at += timedelta(hours=2)
    with app.state.session_factory() as s:                                 # eight are really on the shelf
        bind_tenant(s, "t-a")
        c = inventory.create_count(s, "t-a", warehouse_id=wh, as_of=None, note=None, actor="mart", now=till.clock())
        inventory.set_count_lines(s, "t-a", c.id, [(item, 8 * KG, False)], now=till.clock())
        cid = c.id
    till.clock.at += timedelta(hours=1)
    till.up = True
    till.session = shop["w"].till(shop["dev"], shop["cashier"], "4829")     # the morning's session has ended
    till.contact()
    worker.run_once(app.state.request_factory, settings, "sale-time")
    with app.state.session_factory() as s:
        bind_tenant(s, "t-a")
        [move] = s.scalars(select(StockMovement).where(StockMovement.kind == "sale_consumption"))
        assert (move.created_at, s.scalar(select(Sale)).created_at) == (made, made)
        c, _ = inventory.post_count(s, "t-a", cid, actor="mart", now=till.clock(),
                                    bdate_for=lambda at: services.business_date_for(at, settings))
        assert (c.gain_cents, c.loss_cents) == (0, 0)                      # was a false loss of two
        assert [c for c in reconcile.check(s, "t-a")["checks"] if c["status"] == "fail"] == []
