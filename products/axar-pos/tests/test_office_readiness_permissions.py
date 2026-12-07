"""OFFICE preview must not broaden identity or outlet visibility."""
from test_auth import MGR_PW, settings, shop, world  # noqa: F401
from test_office_product_readiness import preview


def test_preview_is_office_only_and_outlets_are_scoped(shop, world):
    owner = shop["adm"]
    response = owner.post("/api/v1/catalog/products",
                          {"sku": "PRIME", "name": "Proovitoode", "base_price_cents": 400})
    assert response.status_code == 201, response.text
    pid = response.json()["product"]["id"]
    secret = owner.put(f"/api/v1/admin/staff/{shop['manager']}/credentials",
                       {"login": "previewmanager", "password": MGR_PW}).json()["totp_secret"]
    manager = world.admin(login="previewmanager", password=MGR_PW, secret=secret)
    assert len(preview(owner, pid).json()["outlets"]) > 1
    assert [o["location_id"] for o in preview(manager, pid).json()["outlets"]] == [shop["loc"]]
    assert preview(shop["till"], pid).status_code in (401, 403)
    assert preview(world.admin(tenant="t-b"), pid).status_code == 404
