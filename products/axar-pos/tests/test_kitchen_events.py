"""The cook sees confirmed catering: the dishes and portions, never the client's phone, a price or an unconfirmed event."""
import json
from datetime import timedelta

from test_catering_drafts import P, request
from test_catering_offers import ask, event, goods, said, saved  # noqa: F401  (goods: a fixture)
from test_inventory import inv  # noqa: F401


def test_only_a_confirmed_event_reaches_the_cook(goods, a, clock):  # noqa: F811
    cook, url = a, "/api/v1/kitchen/events"
    one, two = event(goods, 1), event(goods, 2, title="Rikkalikum")
    out = saved(goods, one, two)
    marks = P + f"/offers/{out['offer_id']}/marks"
    assert goods["m"].post(marks, said("sent")).status_code == 201 and cook.get(url).json() == []
    yes = said("accepted", key="offer-mark-2", draft_id=two["draft_id"], person="Mari Näidis")
    assert goods["m"].post(marks, yes).status_code == 201
    [e] = cook.get(url).json()
    assert (e["title"], e["event_date"], e["guests"]) == ("Rikkalikum", "2026-03-20", 96)
    assert [(x["product_id"], x["name"], x["quantity"]) for x in e["sections"][0]["lines"]] == [(goods["supp"], "Kartulisupp", 96)]
    assert not [w for w in ("cents", "Mari", "Näidis OÜ", "phone", "client", "contact") if w in json.dumps(e, ensure_ascii=False)]
    assert e["changing"] is False
    # The office writes a new version: what was confirmed stays in the kitchen, with a word of warning.
    more = event(goods, 3, guests=50, title="Väiksem")
    r = goods["m"].post(P + "/offers", ask(more, key="offer-request-2", offer_id=out["offer_id"], expected_revision=1, change_reason="vähem külalisi"))
    assert r.status_code in (200, 201), r.text
    assert [(x["title"], x["guests"], x["changing"]) for x in cook.get(url).json()] == [("Rikkalikum", 96, True)]
    yes = said("accepted", 2, "offer-mark-3", draft_id=more["draft_id"], person="Mari Näidis")
    assert goods["m"].post(marks, yes).status_code == 201
    assert [(x["title"], x["guests"], x["changing"]) for x in cook.get(url).json()] == [("Väiksem", 50, False)]
    clock.at += timedelta(days=10)
    assert len(cook.get(url).json()) == 1                             # the day itself
    clock.at += timedelta(days=1)
    assert cook.get(url).json() == []
    # The office moves its own menu to a later day; until the client confirms that, the past event does not come back.
    later = request(goods, key="offer-draft-004", title="Uus päev", revision=1, ident=more["draft_id"], guests=50, event_date="2026-04-20")
    r = goods["m"].post(P + "/drafts", later)
    assert r.status_code in (200, 201), r.text
    assert cook.get(url).json() == []


def test_whoever_changes_an_event_sees_what_the_client_has_said_about_it(goods, a):  # noqa: F811
    d = event(goods, 1)
    assert d["offer"] is None
    out = saved(goods, d)
    url = P + f"/drafts/{d['draft_id']}"
    assert goods["m"].get(url).json()["offer"]["state"] == "draft"
    yes = said("accepted", draft_id=d["draft_id"], person="Mari Näidis")
    assert goods["m"].post(P + f"/offers/{out['offer_id']}/marks", yes).status_code == 201
    change = request(goods, key="offer-draft-009", title="Uus", revision=1, ident=d["draft_id"], guests=50, event_date="2026-03-20")
    newer = goods["m"].post(P + "/drafts", change)
    assert newer.status_code == 201, newer.text
    for r in (newer, goods["m"].get(url), goods["m"].post(P + "/drafts", change)):          # the save, the read and the save sent again
        o = r.json()["offer"]
        assert (r.json()["revision"], o["event_revision"], o["state"], o["client"]) == (2, 1, "accepted", "Näidis OÜ")
