"""Who may cancel or correct a draft purchase document (24.12; real identity)."""

from test_auth import settings, shop, world  # noqa: F401  (fixtures)
from test_office_places import manager_office
from test_production import KG, kitchen  # noqa: F401  (fixture)

DOCS = "/api/v1/inventory/documents"


def test_only_a_stockkeeper_of_the_same_company(kitchen, shop, world):  # noqa: F811
    """Real identity: a till session and another company's admin change nothing; the place's manager may."""
    adm = kitchen["adm"]
    old = adm.post(DOCS, {"supplier_id": adm.get("/api/v1/inventory/suppliers").json()[0]["id"], "doc_type": "invoice",
                          "doc_no": "A-1", "doc_date": "2026-03-10", "warehouse_id": kitchen["w1"],
                          "lines": [{"item_id": kitchen["pot"], "qty_micro": KG, "net_cents": 500,
                                     "vat_rate_bp": 2400}]}).json()["id"]
    assert shop["till"].post(f"{DOCS}/{old}/cancel").status_code in (401, 403)
    assert world.admin(tenant="t-b").post(f"{DOCS}/{old}/cancel").status_code == 404
    assert adm.get(f"{DOCS}/{old}").json()["status"] == "draft"
    assert manager_office(shop, world, shop["manager"]).post(f"{DOCS}/{old}/cancel").status_code == 200


def test_who_sees_what_goods_last_cost(kitchen, shop, world):  # noqa: F811
    """Real identity: neither a till session nor another company's admin."""
    adm, url = kitchen["adm"], f"/api/v1/inventory/items/{kitchen['pot']}/last-prices"
    assert adm.get(url).status_code == 200
    assert shop["till"].get(url).status_code in (401, 403)
    assert world.admin(tenant="t-b").get(url).status_code == 404


def _receipt(kitchen, who, wh, doc_no, **more):
    supplier=kitchen["adm"].get("/api/v1/inventory/suppliers").json()[0]["id"]
    body={"supplier_id":supplier,"doc_type":"delivery_note","doc_no":doc_no,
          "doc_date":"2026-03-10","warehouse_id":wh,
          "lines":[{"item_id":kitchen["pot"],"qty_micro":KG,"net_cents":500,"vat_rate_bp":2400}],**more}
    return who.post(DOCS,body)


def _created(response):
    assert response.status_code==201,response.text
    return response.json()["id"]


def test_receipt_location_scope_prevents_every_foreign_warehouse_write(kitchen,shop,world):
    from test_production import bal
    from axar_pos.models import ReceivingCheck, SupplierDocument, StockMovement
    from sqlalchemy import select
    adm=kitchen["adm"]; local=manager_office(shop,world,shop["manager"]); w1,w2=kitchen["w1"],kitchen["w2"]
    remote=_created(_receipt(kitchen,adm,w2,"REMOTE",review=True))
    posted=_created(_receipt(kitchen,adm,w2,"ALREADY"))
    assert adm.post(f"{DOCS}/{posted}/post").status_code==200
    own=_created(_receipt(kitchen,adm,w1,"OWN"))
    def snapshot():
        with world.app.state.session_factory() as s:
            return (list(s.execute(select(SupplierDocument.id,SupplierDocument.status,SupplierDocument.doc_no))),
                    list(s.execute(select(ReceivingCheck.id))),list(s.execute(select(StockMovement.id))))
    before=snapshot()
    # Creation, moving a draft, replacing somebody else's draft, and matching a foreign note.
    for wh,number,more in ((w2,"BAD",{}),(w2,"BAD-MOVE",{"replaces_document_id":own}),
        (w1,"BAD-REPLACE",{"replaces_document_id":remote}),(w1,"BAD-LINK",{"doc_type":"invoice","matches_document_id":posted})):
        assert _receipt(kitchen,local,wh,number,**more).status_code==403
    for url,body in ((f"{DOCS}/{remote}/lines/1/check",{"status":"ok"}),
        (f"{DOCS}/{remote}/post",{}),(f"{DOCS}/{remote}/cancel",{}),
        (f"{DOCS}/{posted}/returns",{"item_id":kitchen["pot"],"qty_micro":KG,"return_no":"REMOTE-RETURN"})):
        assert local.post(url,body).status_code==403
    assert snapshot()==before
    assert bal(world,kitchen,"pot","w2")== (KG,500)
    for endpoint in (f"{DOCS}/{remote}",f"{DOCS}/{posted}/stock-entries",f"{DOCS}/{posted}/stock-entries?include_cost_evidence=true"):
        assert local.get(endpoint).status_code==403
        assert world.admin(tenant="t-b").get(endpoint).status_code==404
    assert _receipt(kitchen,local,999999,"UNKNOWN").status_code==404
    # Positive same-location path, and exactly-once return.
    good=_created(_receipt(kitchen,local,w1,"LOCAL",review=True))
    assert local.post(f"{DOCS}/{good}/lines/1/check",{"status":"ok"}).status_code==200
    assert local.post(f"{DOCS}/{good}/post").status_code==200
    body={"item_id":kitchen["pot"],"qty_micro":KG,"return_no":"LOCAL-RETURN"}
    assert local.post(f"{DOCS}/{good}/returns",body).status_code==201
    assert local.post(f"{DOCS}/{good}/returns",body).status_code==200
    assert bal(world,kitchen,"pot","w1")== (10*KG,5000)
    assert bal(world,kitchen,"pot","w2")== (KG,500)
    assert local.get(f"{DOCS}/{good}/stock-entries").status_code==200


def test_receipt_list_scope_precedes_limit_and_preserves_linked_status(kitchen,shop,world,monkeypatch):
    from axar_pos import inventory
    adm=kitchen["adm"]; local=manager_office(shop,world,shop["manager"]); w1,w2=kitchen["w1"],kitchen["w2"]
    remote=_created(_receipt(kitchen,adm,w2,"SECRET-NOTE"))
    assert adm.post(f"{DOCS}/{remote}/post").status_code==200
    own=_created(_receipt(kitchen,adm,w1,"MY-NOTE"))
    assert adm.post(f"{DOCS}/{own}/post").status_code==200
    # Tenant-wide accountants may create an invoice for a different warehouse in the existing model.
    external_invoice=_created(_receipt(kitchen,adm,w2,"SECRET-INVOICE",doc_type="invoice",matches_document_id=own))
    local_invoice=_created(_receipt(kitchen,adm,w1,"MY-INVOICE",doc_type="invoice",matches_document_id=remote))
    docs={d["id"]:d for d in local.get(DOCS).json()}
    assert remote not in docs and external_invoice not in docs
    assert docs[own]["linked_no"] is None and docs[own]["linked_restricted"]
    assert docs[local_invoice]["matches_document_id"] is None and docs[local_invoice]["source_restricted"]
    assert "SECRET-INVOICE" not in str(docs) and "SECRET-NOTE" not in str(docs)
    row=local.get(f"{DOCS}/{local_invoice}").json()
    assert row["matches_document_id"] is None and row["source_restricted"]
    assert local.get(f"{DOCS}/{local_invoice}/stock-entries?include_cost_evidence=true").status_code==403
    for action in ("post","cancel"):
        assert local.post(f"{DOCS}/{local_invoice}/{action}").status_code==403
    assert _receipt(kitchen,local,w1,"BAD-LOCAL",replaces_document_id=local_invoice,doc_type="invoice").status_code==403
    assert local.get(DOCS+"?q=SECRET").json()==[]
    assert adm.get(f"{DOCS}/{remote}").status_code==200
    assert adm.get(f"{DOCS}/{local_invoice}").json()["matches_document_id"]==remote
    allowed={w["id"]:w["can_receive"] for w in local.get("/api/v1/inventory/warehouses").json()}
    assert allowed[w1] and not allowed[w2]  # other destinations remain selectable for transfers
    from datetime import timedelta
    world.clock.at += timedelta(minutes=1)
    _created(_receipt(kitchen,adm,w2,"NEWER-REMOTE"))
    monkeypatch.setattr(inventory,"LISTED",1)
    assert [d["id"] for d in local.get(DOCS+"?status=draft").json()]==[local_invoice]


def test_last_price_source_respects_document_scope(kitchen,shop,world):
    from datetime import timedelta
    adm=kitchen["adm"]; local=manager_office(shop,world,shop["manager"]); w1,w2=kitchen["w1"],kitchen["w2"]
    first=_created(_receipt(kitchen,local,w1,"LOCAL-PRICE"))
    assert local.post(f"{DOCS}/{first}/post").status_code==200
    world.clock.at += timedelta(minutes=1)
    supplier=adm.get("/api/v1/inventory/suppliers").json()[0]["id"]
    foreign=_created(_receipt(kitchen,adm,w2,"FOREIGN-PRICE",lines=[{"item_id":kitchen["pot"],"qty_micro":KG,"net_cents":900,"vat_rate_bp":2400}]))
    assert adm.post(f"{DOCS}/{foreign}/post").status_code==200
    url=f"/api/v1/inventory/items/{kitchen['pot']}/last-prices"
    assert adm.get(url).json()==[{"supplier_id":supplier,"doc_no":"FOREIGN-PRICE","doc_date":"2026-03-10","unit_cost_micro":900_000_000}]
    assert local.get(url).json()==[{"supplier_id":supplier,"doc_no":"LOCAL-PRICE","doc_date":"2026-03-10","unit_cost_micro":500_000_000}]
    world.clock.at += timedelta(minutes=1)
    # A tenant-wide user can book an invoice under this warehouse that adjusts
    # another warehouse's receipt. It is not a local purchase-price observation.
    adjusted=_created(_receipt(kitchen,adm,w1,"FOREIGN-ADJUSTMENT",doc_type="invoice",matches_document_id=foreign,
        lines=[{"item_id":kitchen["pot"],"qty_micro":KG,"net_cents":1000,"vat_rate_bp":2400}]))
    assert adm.post(f"{DOCS}/{adjusted}/post").status_code==200
    assert adm.get(url).json()[0]["doc_no"]=="FOREIGN-ADJUSTMENT"
    assert local.get(url).json()[0]["doc_no"]=="LOCAL-PRICE"


def test_an_open_price_difference_is_seen_by_its_own_place(kitchen, shop, world):  # noqa: F811
    """F112: the list names an invoice and a sum, so it follows the same right as the invoice itself."""
    adm, local = kitchen["adm"], manager_office(shop, world, shop["manager"])
    url = "/api/v1/inventory/price-variances"

    def late(wh, no, invoice_wh=None):
        item = adm.post("/api/v1/inventory/items", {"sku": no, "name": no, "kind": "ingredient", "uom": "kg"}).json()["id"]

        def line(cents):
            return [{"item_id": item, "qty_micro": KG, "net_cents": cents, "vat_rate_bp": 2400}]

        note = _created(_receipt(kitchen, adm, wh, f"{no}-S", lines=line(500)))
        assert adm.post(f"{DOCS}/{note}/post").status_code == 200
        back = adm.post(f"{DOCS}/{note}/returns", {"item_id": item, "qty_micro": KG // 2, "return_no": no})
        assert back.status_code == 201, back.text
        inv = _created(_receipt(kitchen, adm, invoice_wh or wh, f"{no}-A", doc_type="invoice", matches_document_id=note,
                                lines=line(900)))
        assert adm.post(f"{DOCS}/{inv}/post").status_code == 200

    late(kitchen["w1"], "OMA")
    late(kitchen["w2"], "VOORAS")
    late(kitchen["w2"], "SEGA", invoice_wh=kitchen["w1"])              # an invoice here for the goods of another place
    assert {v["doc_no"] for v in adm.get(url).json()} == {"OMA-A", "VOORAS-A", "SEGA-A"}
    assert {v["doc_no"] for v in local.get(url).json()} == {"OMA-A"}
    assert world.admin(tenant="t-b").get(url).json() == []
