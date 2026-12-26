"""F116: a save repeated because its answer was lost is done once, and gets the first answer."""

from __future__ import annotations

import threading
import uuid
from pathlib import Path

import pytest
from sqlalchemy import func, select

from axar_pos import form_once, services
from axar_pos.models import FormAnswer, Warehouse
from test_inventory import inv  # noqa: F401  (fixture)


def key():
    return {"X-Form-Key": str(uuid.uuid4())}


def count(app, model=Warehouse, *where):
    with app.state.session_factory() as s:
        return s.scalar(select(func.count()).select_from(model).where(*where))


URL = "/api/v1/inventory/warehouses"


def place(inv):  # noqa: F811
    with inv["app"].state.session_factory() as s:
        return s.get(Warehouse, inv["wh"]).location_id


def add(inv, name, head):  # noqa: F811
    return inv["m"].post(URL, {"location_id": place(inv), "code": name, "name": name}, headers=head)


def test_the_same_key_does_it_once_and_answers_the_same(inv, app):  # noqa: F811
    before, k = count(app), key()
    first, again = add(inv, "KYLM", k), add(inv, "KYLM", k)
    assert (first.status_code, first.json()) == (again.status_code, again.json()) == (201, first.json())
    assert count(app) == before + 1
    assert add(inv, "KYLM", key()).status_code == 409                  # a new press is a new work


def test_a_key_never_answers_for_another_work_or_person(inv, app):  # noqa: F811
    k = key()
    assert add(inv, "KYLM", k).status_code == 201
    r = add(inv, "SOE", k)
    assert r.status_code == 409 and "another work" in r.json()["message"]
    r = inv["m"].post(URL, {"location_id": place(inv), "code": "KYLM", "name": "KYLM"},
                      headers={**k, "X-Cashier-ID": "keegi-teine"})
    assert r.status_code == 409 and "another work" in r.json()["message"]
    assert count(app, Warehouse, Warehouse.code == "SOE") == 0


def test_a_refused_save_leaves_the_key_free(inv, app):  # noqa: F811
    """Corrected on the server's side meanwhile (or simply busy): the same press must go through."""
    k = key()
    assert add(inv, "W1", k).status_code == 409                       # the code is taken; the service rolled back
    assert count(app, FormAnswer) == 0
    with app.state.session_factory.begin() as s:
        s.execute(Warehouse.__table__.update().where(Warehouse.code == "W1").values(code="MUU"))
    assert add(inv, "W1", k).status_code == 201


def test_two_presses_at_the_same_moment_do_it_once(inv, app):  # noqa: F811
    k, before, out = key(), count(app), []
    gate = threading.Barrier(2)

    def press():
        gate.wait()
        out.append(add(inv, "KORRAGA", k))

    both = [threading.Thread(target=press) for _ in range(2)]
    [t.start() for t in both]
    [t.join(30) for t in both]
    assert count(app) == before + 1
    assert 201 in {r.status_code for r in out} and {r.status_code for r in out} <= {201, 409}, [r.text for r in out]
    assert all(r.status_code == 201 or "already saved" in r.json()["message"] for r in out)


def test_the_answer_gone_with_the_server_is_said_plainly(inv, app, monkeypatch):  # noqa: F811
    """The work was committed and the process ended before it kept the answer: never a second time."""
    monkeypatch.setattr(form_once, "_keep", lambda *a: None)
    k, before = key(), count(app)
    assert add(inv, "KYLM", k).status_code == 201
    r = add(inv, "KYLM", k)
    assert r.status_code == 409 and r.json()["message"] == "this was already saved, open the page again"
    assert count(app) == before + 1
    office = Path(form_once.__file__).parent / "static/office/app.mjs"
    assert "/^this was already saved/" in office.read_text(encoding="utf-8")


def test_a_refusal_that_wrote_something_is_not_a_save(inv, app, monkeypatch):  # noqa: F811
    from axar_pos import inventory

    real = inventory.create_warehouse

    def noted(s, *a, **kw):
        s.commit()
        raise services.Conflict("not today")

    monkeypatch.setattr(inventory, "create_warehouse", noted)
    k = key()
    assert add(inv, "KYLM", k).json()["message"] == "not today"
    monkeypatch.setattr(inventory, "create_warehouse", real)
    assert add(inv, "KYLM", k).status_code == 201


def test_a_service_that_starts_over_keeps_the_key(inv, app, monkeypatch):  # noqa: F811
    """A lost race makes a service roll back and do its work again: the key goes with the work it commits."""
    from axar_pos import inventory

    real = inventory.create_warehouse

    def again(s, *a, **kw):
        s.rollback()
        return real(s, *a, **kw)

    monkeypatch.setattr(inventory, "create_warehouse", again)
    k, before = key(), count(app)
    first = add(inv, "KYLM", k)
    assert first.status_code == 201 and count(app, FormAnswer) == 1
    monkeypatch.setattr(inventory, "create_warehouse", real)
    r = add(inv, "KYLM", k)
    assert (r.status_code, r.json(), count(app)) == (201, first.json(), before + 1)


@pytest.mark.parametrize("bad", ["lühike", "x" * 65, "with space in it"])
def test_a_strange_key_is_refused(inv, bad):  # noqa: F811
    r = inv["m"].post(URL, {"location_id": place(inv), "code": "A", "name": "A"},
                      headers={"X-Form-Key": bad.encode()})
    assert r.status_code == 409
