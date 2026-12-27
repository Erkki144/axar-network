"""Who may take stock files out and in (real identity; SQLite + PostgreSQL). A file reaches every outlet."""

from __future__ import annotations

import pytest

from test_auth import settings, shop, world  # noqa: F401  (fixtures)
from test_office_places import audits, manager_office

GOODS = "Kaubakood;Nimi;Liik;Ühik\nKARTUL;Kartul;tooraine;kg\nPOHI;Supipõhi;valmistoode;l\n"
FILES = {"items": GOODS.replace("Kartul;", "Uus kartul;"),
         "recipes": "Tootenumber;Koostisosa;Kogus;Ühik\nSUPP;Kartul;200;g\n",
         "batch-recipes": "Valmib;Valmib kogus;Valmib ühik;Koostisosa;Kogus;Ühik\nSupipõhi;5;l;Kartul;2;kg\n"}
EVENT = {"items": "stock.items_imported", "recipes": "stock.recipes_imported", "batch-recipes": "stock.batch_recipes_imported"}


@pytest.mark.parametrize("what", list(FILES))
def test_only_somebody_of_the_whole_company_uses_stock_files(shop, world, what):  # noqa: F811
    adm, path = shop["adm"], f"/api/v1/inventory/{what}"
    seen = adm.post("/api/v1/inventory/items/import/preview", {"text": GOODS}).json()["hash"]
    assert adm.post("/api/v1/inventory/items/import", {"text": GOODS, "hash": seen}).status_code == 200
    assert adm.post("/api/v1/catalog/products", {"sku": "SUPP", "name": "Supp", "base_price_cents": 500}).status_code == 201
    body = {"text": FILES[what]}
    body |= {"hash": adm.post(f"{path}/import/preview", body).json()["hash"]}
    done = len(audits(world, EVENT[what]))
    place_manager = manager_office(shop, world, shop["manager"])
    for who, codes in ((shop["till"], (401, 403)), (place_manager, (403,))):
        assert who.get(f"{path}/export").status_code in codes
        assert who.post(f"{path}/import/preview", {"text": body["text"]}).status_code in codes
        assert who.post(f"{path}/import", body).status_code in codes
    assert len(audits(world, EVENT[what])) == done
    assert adm.post(f"{path}/import", body).status_code == 200
    assert len(audits(world, EVENT[what])) == done + 1
