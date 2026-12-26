"""The person types the total of the paper; the server compares it with the lines and the freight."""

import pytest

from test_correct_draft_document import DOCS, body, listed
from test_inventory import inv  # noqa: F401  (fixture)


def paper(inv, total, **kw):  # noqa: F811
    b = {**body(inv), "freight_cents": 350, **kw}
    goods = sum(x["net_cents"] for x in b["lines"])
    return goods, inv["m"].post(DOCS, {**b, "paper_net_cents": goods + 350 + total})


def test_a_paper_that_adds_up_is_saved(inv):  # noqa: F811
    goods, r = paper(inv, 0)
    assert r.status_code == 201, r.text
    [d] = listed(inv).values()
    assert (d["net_cents"], d["freight_cents"]) == (goods, 350)


@pytest.mark.parametrize("off", [-350, -1, 1, 100])
def test_one_cent_off_saves_nothing(inv, off):  # noqa: F811
    _goods, r = paper(inv, off)
    assert r.status_code in (400, 422) and "do not add up to the paper" in r.text
    assert listed(inv) == {}


def test_a_correction_that_does_not_add_up_leaves_the_old_draft(inv):  # noqa: F811
    first = paper(inv, 0)[1].json()["id"]
    assert paper(inv, 1, replaces_document_id=first)[1].status_code in (400, 422)
    assert {k: d["status"] for k, d in listed(inv).items()} == {first: "draft"}


@pytest.mark.parametrize("bad", [-1, 1.5, "100", True])
def test_the_paper_total_is_whole_cents(inv, bad):  # noqa: F811
    assert inv["m"].post(DOCS, {**body(inv), "paper_net_cents": bad}).status_code == 422
