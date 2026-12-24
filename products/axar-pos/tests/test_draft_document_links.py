"""AION review 24.12 of #274 / #275 (F58): a cancelled document loses nothing, an invoice is never left on
a cancelled delivery note, and a line check never lands beside a posting or a cancellation.

The orders of two people are forced on PostgreSQL by holding one transaction open: the second must
wait and then see what the first one did."""

import threading

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from axar_pos import inventory
from axar_pos.models import ReceivingCheck, SupplierDocument
from test_correct_draft_document import DOCS, body, draft, events, listed
from test_inventory import KG, inv, stock_of  # noqa: F401  (fixture)

LONG = "Õ" * 64


def note(inv, no="SL-1", **kw):  # noqa: F811
    return draft(inv, no=no, **{"doc_type": "delivery_note", **kw})


def draft_of(inv, **kw):  # noqa: F811
    return inv["m"].post(DOCS, {**body(inv), **kw})


def refused(r, code):
    assert (r.status_code, r.json()["error"]) == (409, code), r.text


def test_nothing_of_a_corrected_document_is_lost(inv):  # noqa: F811
    d = note(inv)
    assert inv["m"].post(f"{DOCS}/{d}/post").status_code == 200
    first = draft_of(inv, doc_no=LONG, matches_document_id=d).json()["id"]
    second = draft_of(inv, doc_no=LONG, matches_document_id=d, replaces_document_id=first).json()["id"]
    old = listed(inv, "cancelled")[first]
    assert (old["doc_no"], old["matches_document_id"], old["replaced_by_id"]) == (LONG, d, second)
    [e] = events(inv, "stock.document_corrected")                    # readable, not cut in the middle
    assert (e["document"], e["doc_no"], e["now"]) == (first, LONG, second)


def test_a_note_with_an_invoice_is_neither_cancelled_nor_corrected(inv):  # noqa: F811
    d = note(inv)
    i = draft_of(inv, matches_document_id=d).json()["id"]
    refused(inv["m"].post(f"{DOCS}/{d}/cancel"), "note_has_invoice")
    refused(draft_of(inv, doc_type="delivery_note", doc_no="SL-1", replaces_document_id=d), "note_has_invoice")
    assert {x: y["status"] for x, y in listed(inv).items()} == {d: "draft", i: "draft"}
    assert inv["m"].post(f"{DOCS}/{i}/cancel").status_code == 200     # invoice first, then the note
    assert inv["m"].post(f"{DOCS}/{d}/cancel").status_code == 200


def test_an_invoice_cannot_be_put_on_a_cancelled_note(inv):  # noqa: F811
    d = note(inv)
    assert inv["m"].post(f"{DOCS}/{d}/cancel").status_code == 200
    refused(draft_of(inv, matches_document_id=d), "not_a_draft")
    assert listed(inv) == {}


def test_the_reserved_number_of_a_cancelled_document_cannot_be_typed(inv):  # noqa: F811
    d = draft(inv)
    for no in (f"tühistatud:{d}", f"  tühistatud:{d}"):
        assert draft_of(inv, doc_no=no).status_code == 422
    assert inv["m"].post(f"{DOCS}/{d}/cancel").status_code == 200


def after(inv, first, second):  # noqa: F811
    """``first(session)`` runs and stays uncommitted while ``second()`` is sent; then it commits."""
    out = {}
    with Session(inv["app"].state.admin_engine) as s:
        first(s)
        t = threading.Thread(target=lambda: out.update(r=second()))
        t.start()
        t.join(1.0)
        waited = t.is_alive()
        s.commit()
        t.join(20)
    assert waited, "the second person did not wait for the first"
    return out["r"]


def tenant(inv):  # noqa: F811
    with inv["app"].state.admin_engine.connect() as c:
        return c.scalar(select(SupplierDocument.tenant_id).limit(1))


def check(s, inv, d, qty):  # noqa: F811
    inventory.check_line(s, tenant(inv), d, 1, status="short", received_qty_micro=qty, received_pack_count=None,
                         received_net_cents=None, note=None, actor="mari", now=inv["settings"].clock())


@pytest.fixture
def pg(inv):  # noqa: F811
    if inv["app"].state.admin_engine.dialect.name != "postgresql":
        pytest.skip("SQLite runs one write transaction at a time")


def test_posting_waits_for_a_check_and_books_it(inv, pg):  # noqa: F811
    d = draft(inv, review=True)
    assert inv["m"].post(f"{DOCS}/{d}/lines/1/check", {"status": "ok"}).status_code == 200
    r = after(inv, lambda s: check(s, inv, d, 5 * KG), lambda: inv["m"].post(f"{DOCS}/{d}/post"))
    assert r.status_code == 200, r.text
    assert stock_of(inv, inv["potato"])["qty_micro"] == 5 * KG


def test_a_check_waits_for_a_cancellation_and_is_refused(inv, pg):  # noqa: F811
    d = draft(inv, review=True)
    r = after(inv, lambda s: inventory.cancel_draft(s, tenant(inv), d),
              lambda: inv["m"].post(f"{DOCS}/{d}/lines/1/check", {"status": "ok"}))
    refused(r, "not_a_draft")
    with inv["app"].state.admin_engine.connect() as c:
        assert c.scalar(select(ReceivingCheck.id)) is None


def test_linking_waits_for_a_cancellation_and_is_refused(inv, pg):  # noqa: F811
    d = note(inv)
    refused(after(inv, lambda s: inventory.cancel_draft(s, tenant(inv), d),
                  lambda: draft_of(inv, matches_document_id=d)), "not_a_draft")


def test_cancelling_waits_for_a_link_and_is_refused(inv, pg):  # noqa: F811
    d = note(inv)

    def link(s):
        s.scalar(select(SupplierDocument).where(SupplierDocument.id == d).with_for_update())
        s.add(SupplierDocument(id="0" * 36, tenant_id=tenant(inv), supplier_id=inv["sup"], doc_type="invoice", doc_no="X",
                               doc_date=inv["settings"].clock().date(), warehouse_id=inv["wh"], status="draft",
                               created_by="mari", created_at=inv["settings"].clock(), matches_document_id=d))
        s.flush()
    refused(after(inv, link, lambda: inv["m"].post(f"{DOCS}/{d}/cancel")), "note_has_invoice")


def test_an_older_sqlite_file_gets_the_new_columns(tmp_path):
    """create_all adds no column to a table that exists; a document cancelled before 0049 stays readable."""
    from sqlalchemy import inspect

    from axar_pos import db
    engine = db.make_engine(f"sqlite:///{tmp_path}/old.db")
    db.migrate(engine)
    new = ("cancelled_doc_no", "cancelled_matches_id", "replaced_by_id")
    with engine.begin() as c:
        for name in new:
            c.exec_driver_sql(f"ALTER TABLE supplier_documents DROP COLUMN {name}")
    for _ in range(2):                                            # and a second start changes nothing
        db.migrate(engine)
        with engine.connect() as c:
            assert {x["name"] for x in inspect(c).get_columns("supplier_documents")} >= set(new)
