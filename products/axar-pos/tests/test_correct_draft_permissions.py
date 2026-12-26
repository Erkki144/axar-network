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
