"""Real Office MFA and device sessions, not permissive demo identities."""
from test_auth import shop, world, settings  # noqa:F401
from test_receiving_source import request_body, ARCHIVE, PNG


def test_owner_archive_and_original_recheck_real_auth_scope(shop):
    w=shop["w"];owner=shop["adm"]
    wh=owner.post("/api/v1/inventory/warehouses",{"location_id":shop["loc"],"code":"W","name":"Ladu","is_default":True})
    item=owner.post("/api/v1/inventory/items",{"sku":"POTATO","name":"Kartul","kind":"ingredient","uom":"kg"})
    supplier=owner.post("/api/v1/inventory/suppliers",{"code":"FARM","name":"Talu"})
    assert [r.status_code for r in (wh,item,supplier)]==[201,201,201]
    inv={"wh":wh.json()["id"],"potato":item.json()["id"],"sup":supplier.json()["id"]}
    body=request_body(inv,owner)
    r=owner.post(ARCHIVE,body);assert r.status_code==201,r.text
    d=r.json()["document_id"];path=f"/api/v1/admin/ai/receiving/sources/{d}"
    assert owner.get(path+"/original").content==PNG
    assert shop["till"].post(ARCHIVE,body).status_code==403
    assert shop["till"].get(path+"/original").status_code==403
    other=w.admin(tenant="t-b")
    assert other.get(path+"/original").status_code==404
    assert other.post(ARCHIVE,body).status_code==404
