"""24.12 audit: the receipt says how the customer paid. A card receipt said "Sularaha 0,00"."""

from test_payments import open_bill, pay


def receipt(a, r):
    assert r.status_code == 201, r.text
    text = a.get(f"/api/v1/sales/{r.json()['bill']['sale_id']}/receipt.txt").text
    return {k: ln.split()[-2] for ln in text.splitlines()
            for k in ("Sularaha", "Tagasi", "Kaart", "Ülekanne", "Tasuda") if ln.startswith(k)}


def test_a_card_receipt_shows_the_card_and_no_cash(a):
    a.open_drawer(5000)
    o = open_bill(a, [("KOHV", 2)])
    assert receipt(a, pay(a, o["id"], "card", 500, 500)) == {"Kaart": "5,00"}


def test_a_transfer_receipt_shows_the_unpaid_transfer(a):
    a.open_drawer(5000)
    o = open_bill(a, [("KOHV", 2)])
    assert receipt(a, pay(a, o["id"], "transfer", 500, 500, customer_name="OÜ Näide")) == {"Ülekanne": "5,00"}


def test_a_mixed_receipt_shows_every_part_and_a_declined_card_never(a):
    a.open_drawer(5000)
    o = open_bill(a, [("KOHV", 4)])                                   # 10.00
    pay(a, o["id"], "card", 300, 1000, simulate="declined")
    pay(a, o["id"], "card", 300, 1000)
    pay(a, o["id"], "card", 200, 1000)
    pay(a, o["id"], "transfer", 100, 1000, customer_name="OÜ Näide")
    got = receipt(a, pay(a, o["id"], "cash", 400, 1000, tendered_cents=1000))
    assert got == {"Kaart": "5,00", "Ülekanne": "1,00", "Sularaha": "10,00", "Tagasi": "6,00"}


def test_a_cash_receipt_is_as_before(a):
    a.open_drawer(5000)
    sale = a.sell([("KOHV", 2)], 1000).json()
    text = a.get(f"/api/v1/sales/{sale['id']}/receipt.txt").text.splitlines()
    assert [" ".join(ln.split()) for ln in text if ln.startswith(("Sularaha", "Tagasi", "Kaart"))] == \
        ["Sularaha 10,00 €", "Tagasi 5,00 €"]
