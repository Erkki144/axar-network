"""The cook sees confirmed catering: the dishes and portions, never the client's phone, a price or an unconfirmed event."""
import json
from datetime import timedelta

from test_catering_drafts import P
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
    # An offer for a later day, not confirmed yet, does not bring the past event back.
    late = event(goods, 4, title="Uus päev", event_date="2026-04-20")
    r = goods["m"].post(P + "/offers", ask(late, key="offer-request-3", offer_id=out["offer_id"], expected_revision=2, change_reason="uus päev",
                                           valid_until="2026-04-01", advance_until="2026-04-01"))
    assert r.status_code in (200, 201), r.text
    assert cook.get(url).json() == []
