"""Owner 07.12 (zoo): several points of sale, each with its own kitchen. A ticket must reach
the kitchen of the place where it was sold, and no other kitchen may see or close it.

Real sessions (PIN + enrolled device bound to a register), two locations of one company.
"""

from test_auth import open_drawer, settings, world  # noqa: F401  (fixtures)


def place(w, adm, loc, cashier_pin, cook_pin):
    cashier = w.staff(adm, f"Kassa {loc}", [("cashier", w.ids[("t-a", loc)])], cashier_pin)
    cook = w.staff(adm, f"Kokk {loc}", [("kitchen", w.ids[("t-a", loc)])], cook_pin)
    till = w.till(w.device(adm, loc=loc, reg="R1", name=f"Kassa {loc}"), cashier, cashier_pin)
    kds = w.till(w.device(adm, loc=loc, reg="R2", name=f"Köök {loc}"), cook, cook_pin)
    return till, kds, w.ids[("t-a", loc, "R1")]


def test_each_point_of_sale_sends_to_its_own_kitchen_only(world):
    adm = world.admin()
    lion_till, lion_kds, lion_reg = place(world, adm, "L1", "4829", "9164")
    peng_till, peng_kds, peng_reg = place(world, adm, "L2", "5372", "6481")
    open_drawer(lion_till, lion_reg)
    open_drawer(peng_till, peng_reg)
    lion = lion_till.sell(lion_reg, qty=2)
    peng = peng_till.sell(peng_reg, qty=1)
    assert lion.status_code == 201 and peng.status_code == 201, (lion.text, peng.text)

    lion_tickets = lion_kds.get("/api/v1/kitchen/tickets").json()
    peng_tickets = peng_kds.get("/api/v1/kitchen/tickets").json()
    assert [t["sale_id"] for t in lion_tickets] == [lion.json()["id"]]
    assert [t["sale_id"] for t in peng_tickets] == [peng.json()["id"]]
    assert lion_tickets[0]["table_name"] == "Leti tellimus · Kassa L1R1"      # the cook sees which till
    assert lion_tickets[0]["lines"][0]["quantity"] == 2

    other = peng_kds.post(f"/api/v1/kitchen/tickets/{lion_tickets[0]['id']}/ready", {})
    assert other.status_code in (403, 404), other.text                           # not their kitchen
    assert lion_kds.get("/api/v1/kitchen/tickets").json()[0]["status"] == "new"
    mine = lion_kds.post(f"/api/v1/kitchen/tickets/{lion_tickets[0]['id']}/ready", {})
    assert mine.status_code == 200 and mine.json()["status"] == "ready"
    # a till of the other place cannot pull the ticket of this sale either
    r = peng_till.post(f"/api/v1/sales/{lion.json()['id']}/kitchen", {})
    assert r.status_code in (403, 404), r.text


def test_a_busy_kitchen_elsewhere_never_pushes_an_unfinished_ticket_off_this_screen(world):
    """AION #127: A has one unfinished ticket, then B sells 55 newer ones. A still sees its own;
    B sees all 55 unfinished; finished history is short and separate."""
    adm = world.admin()
    lion_till, lion_kds, lion_reg = place(world, adm, "L1", "4829", "9164")
    peng_till, peng_kds, peng_reg = place(world, adm, "L2", "5372", "6481")
    open_drawer(lion_till, lion_reg)
    open_drawer(peng_till, peng_reg)
    mine = lion_till.sell(lion_reg).json()["id"]
    for _ in range(55):
        assert peng_till.sell(peng_reg).status_code == 201
    assert [t["sale_id"] for t in lion_kds.get("/api/v1/kitchen/tickets").json()] == [mine]
    peng = peng_kds.get("/api/v1/kitchen/tickets").json()
    assert len(peng) == 55 and all(t["status"] == "new" for t in peng)
    for t in peng[:30]:                                                  # B finishes 30
        assert peng_kds.post(f"/api/v1/kitchen/tickets/{t['id']}/ready", {}).status_code == 200
    peng = peng_kds.get("/api/v1/kitchen/tickets").json()
    assert sum(t["status"] == "new" for t in peng) == 25                 # every unfinished one stays
    assert sum(t["status"] == "ready" for t in peng) == 20               # short "ready" history
    assert [t["sale_id"] for t in lion_kds.get("/api/v1/kitchen/tickets").json()] == [mine]


def test_only_the_office_sets_routes_and_a_kitchen_screen_reads_only_its_place(world):
    """Owner 08.12: routes are an office setting (password + TOTP), never a till action."""
    adm = world.admin()
    lion_till, lion_kds, lion_reg = place(world, adm, "L1", "4829", "9164")
    peng_till, peng_kds, peng_reg = place(world, adm, "L2", "5372", "6481")
    l1 = world.ids[("t-a", "L1")]
    grill = adm.post("/api/v1/admin/kitchens", {"location_id": l1, "name": "Grill", "printer_name": "P1"})
    assert grill.status_code == 201, grill.text
    gid = grill.json()["id"]
    body = {"location_id": l1, "routes": [{"register_id": lion_reg, "station": "kitchen", "kitchen_id": gid}]}
    assert lion_till.c.put("/api/v1/admin/kitchen-routes", headers=lion_till.h, json=body).status_code == 403
    assert adm.c.put("/api/v1/admin/kitchen-routes", headers=adm.h, json=body).status_code == 200
    open_drawer(lion_till, lion_reg)
    sale = lion_till.sell(lion_reg).json()
    mine = lion_kds.get(f"/api/v1/kitchen/tickets?kitchen_id={gid}").json()
    assert [t["sale_id"] for t in mine] == [sale["id"]] and mine[0]["lines"][0]["printer"] == "P1"
    assert peng_kds.get(f"/api/v1/kitchen/tickets?kitchen_id={gid}").status_code in (403, 404)
    assert [k["name"] for k in lion_kds.get("/api/v1/kitchen/kitchens").json()] == ["Grill"]
    assert peng_kds.get("/api/v1/kitchen/kitchens").json() == []


def test_only_the_office_sets_timers_and_a_screen_reads_its_own_place(world):
    adm = world.admin()
    lion_till, lion_kds, _ = place(world, adm, "L1", "4829", "9164")
    _, peng_kds, _ = place(world, adm, "L2", "5372", "6481")
    l1 = world.ids[("t-a", "L1")]
    body = {"location_id": l1, "warn_min": 4, "late_min": 9}
    assert lion_till.c.put("/api/v1/admin/kitchen-timers", headers=lion_till.h, json=body).status_code == 403
    assert lion_kds.c.put("/api/v1/admin/kitchen-timers", headers=lion_kds.h, json=body).status_code == 403
    assert adm.c.put("/api/v1/admin/kitchen-timers", headers=adm.h, json=body).status_code == 200
    assert lion_kds.get("/api/v1/kitchen/timers").json() == {"location_id": l1, "warn_min": 4, "late_min": 9}
    assert peng_kds.get("/api/v1/kitchen/timers").json()["warn_min"] == 8           # the other place: default


def test_only_the_office_adds_tables_and_a_till_sees_only_its_places_tables(world):
    """Owner 09.12 (saalikaart): tables are an office setting (password + TOTP)."""
    adm = world.admin()
    lion_till, _, _ = place(world, adm, "L1", "4829", "9164")
    peng_till, _, _ = place(world, adm, "L2", "5372", "6481")
    l1 = world.ids[("t-a", "L1")]
    body = {"location_id": l1, "code": "T9", "name": "Terrass 9", "seats": 4, "map_row": 1, "map_col": 1}
    assert lion_till.c.post("/api/v1/admin/tables", headers=lion_till.h, json=body).status_code == 403
    r = adm.post("/api/v1/admin/tables", body)
    assert r.status_code == 201, r.text
    assert lion_till.c.put(f"/api/v1/admin/tables/{r.json()['id']}", headers=lion_till.h,
                           json={"seats": 9}).status_code == 403
    mine = {t["code"]: t for t in lion_till.get("/api/v1/tables").json()}
    assert (mine["T9"]["seats"], mine["T9"]["map_row"], mine["T9"]["map_col"]) == (4, 1, 1)
    assert "T9" not in {t["code"] for t in peng_till.get("/api/v1/tables").json()}
