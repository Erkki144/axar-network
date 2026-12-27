"""24.12 audit (F56): the server's half of recovery. A sale with a kitchen note sent again with the
same key is the same sale and the same kitchen order; without the note it is another request."""

import uuid



def test_a_sale_with_a_note_sent_twice_is_one_sale(a):
    a.open_drawer(5000)
    key = str(uuid.uuid4())
    body = a.sale_body([("SAI", 1)], 1000)
    plain = {**body, "lines": [dict(x) for x in body["lines"]]}
    body["lines"][0]["note"] = "ilma sibulata"

    def send(b):
        return a.post("/api/v1/sales/cash", b, headers={"Idempotency-Key": key})

    first, again = send(body), send(body)
    assert first.status_code == 201 and again.json()["id"] == first.json()["id"]
    assert a.drawer()["expected_cents"] == 5000 + first.json()["cash_due_cents"]
    assert send(plain).status_code in (409, 422)
