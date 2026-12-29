"""What one restaurant day must come to, worked out without the product (#410).

``DAY`` is the script: who sells, refunds, receives, counts and works what and when. The browser test acts it out;
``expected`` works out the result from the same script with whole cents and exact fractions. Nothing here imports
AXAR code, so a wrong rule in the product cannot make the expected number wrong in the same way.

On paper, place A (prices include 24 % VAT, half-up per line):
  #1 cash 2 soups 12,40 + 1 lemonade 2,50 = 14,90 · #2 cash 1 lemonade 2,50 · #3 card 3 soups 18,60 + 2 lemonades 5,00
  gross 41,00, VAT 2,40 + 0,48 + 0,48 + 3,60 + 0,97 = 7,93; refund 1 soup 6,20 (VAT 1,20)
  net 34,80, VAT 6,73, without VAT 28,07; drawer 50,00 + 14,90 + 2,50 - 6,20 = 61,20
  bought 40,00 + 19,20 = 59,20; sold goods 5 x 1,00 + 4 x 0,80 = 8,20 (the refunded soup is thrown away)
  one lemonade missing at the count 0,80; left 59,20 - 8,20 - 0,80 = 50,20
  cook 09-17 less the unpaid 30 min = 7,5 h x 10,00 x 1,338 = 100,35; waiter 10-16, 15 min pause paid = 6 h x 8,00 x 1,338 = 64,22
  result 28,07 - 8,20 - 0,80 - 164,57 - 31,00 - 5,00 = -181,50
"""

from __future__ import annotations

import copy
from fractions import Fraction

SOUP, LEMONADE = "Kartulisupp", "Limonaad"

DAY = {
    "vat_percent": 24,
    "prices": {SOUP: 620, LEMONADE: 250},
    # one portion takes this much of one stock item
    "uses": {SOUP: ("Supipõhi", Fraction(1, 4)), LEMONADE: ("Limonaadipudel", Fraction(1))},
    "A": {
        "float": 5000,
        "bought": {"Supipõhi": (10, 4000), "Limonaadipudel": (24, 1920)},          # quantity, cents
        "sales": [("cash", {SOUP: 2, LEMONADE: 1}), ("cash", {LEMONADE: 1}), ("card", {SOUP: 3, LEMONADE: 2})],
        "refund": (0, SOUP, 1, "waste"),                                          # sale, product, pieces, the goods
        "missing": {"Limonaadipudel": 1},
        "work": {                      # hour:minute; a pause is (from, to, paid)
            "Liis": {"from": "09:00", "to": "17:00", "pause": ("12:00", "12:30", False), "hour_cents": 1000},
            "Toomas": {"from": "10:00", "to": "16:00", "pause": ("13:00", "13:15", True), "hour_cents": 800},
        },
        "employer_cost_bp": 13380,
        "rent": 3100, "other": 500,
    },
    "B": {                              # the other place: another purchase price, nobody clocked in, no rent entered
        "float": 2000, "bought": {"Limonaadipudel": (10, 1000)}, "sales": [("cash", {LEMONADE: 4})],
        "refund": None, "missing": {}, "work": {}, "employer_cost_bp": None, "rent": None, "other": None,
    },
}


def half_up(x: Fraction) -> int:
    whole = (2 * abs(x).numerator + x.denominator) // (2 * x.denominator)
    return -whole if x < 0 else whole


def minutes(clock: str) -> int:
    hour, minute = clock.split(":")
    return 60 * int(hour) + int(minute)


def paid_minutes(shift: dict) -> int:
    start, end, paid = shift["pause"]
    return minutes(shift["to"]) - minutes(shift["from"]) - (0 if paid else minutes(end) - minutes(start))


def place(day: dict, key: str) -> dict:
    p, price, percent = day[key], day["prices"], day["vat_percent"]

    def line(product: str, pieces: int) -> tuple[int, int]:
        gross = price[product] * pieces
        return gross, half_up(Fraction(gross * percent, 100 + percent))

    totals = [sum(line(n, q)[0] for n, q in lines.items()) for _, lines in p["sales"]]
    gross = sum(totals)
    vat = sum(line(n, q)[1] for _, lines in p["sales"] for n, q in lines.items())
    refund = refund_vat = 0
    if p["refund"]:
        sale, product, pieces, _goods = p["refund"]
        sold = p["sales"][sale][1][product]
        refund = price[product] * pieces
        refund_vat = half_up(Fraction(line(product, sold)[1] * pieces, sold))     # its share of the line's own VAT
    paid_cash = sum(t for t, (how, _) in zip(totals, p["sales"]) if how == "cash")

    cost = {item: Fraction(cents, qty) for item, (qty, cents) in p["bought"].items()}
    used = dict.fromkeys(p["bought"], Fraction(0))
    for _, lines in p["sales"]:
        for name, pieces in lines.items():
            item, each = day["uses"][name]
            used[item] += each * pieces
    if p["refund"] and p["refund"][3] == "restock":
        item, each = day["uses"][p["refund"][1]]
        used[item] -= each * p["refund"][2]
    cogs = half_up(sum((used[i] * cost[i] for i in used), Fraction(0)))
    loss = half_up(sum((q * cost[i] for i, q in p["missing"].items()), Fraction(0)))
    purchases = sum(cents for _, cents in p["bought"].values())

    seconds = {who: 60 * paid_minutes(shift) for who, shift in p["work"].items()}
    labour = None
    if p["work"]:
        labour = sum(half_up(Fraction(sec * p["work"][who]["hour_cents"] * p["employer_cost_bp"], 3600 * 10_000))
                     for who, sec in seconds.items())
    net_sales = gross - refund - (vat - refund_vat)
    known = None not in (labour, p["rent"], p["other"])                 # what nobody entered is not zero
    return {
        "sale_count": len(p["sales"]), "gross": gross, "refund": refund, "net": gross - refund,
        "vat": vat - refund_vat, "net_without_vat": net_sales, "card": gross - paid_cash,
        "drawer": p["float"] + paid_cash - refund,
        "stock_qty": {i: q - used[i] - p["missing"].get(i, 0) for i, (q, _) in p["bought"].items()},
        "stock_value": purchases - cogs - loss, "cogs": cogs, "loss": loss,
        "paid_seconds": sum(seconds.values()) if seconds else None, "labour": labour,
        "result": net_sales - cogs - loss - labour - p["rent"] - p["other"] if known else None,
    }


def expected(day: dict = DAY) -> dict:
    return {key: place(day, key) for key in ("A", "B")}


def differences(want: dict, seen: dict) -> list[str]:
    return [f"{key}.{name}: expected {value}, the product says {seen[key].get(name)}"
            for key, row in want.items() for name, value in row.items() if seen[key].get(name) != value]


def wrong_days():
    """The same day with one mistake each. A test that cannot tell these from the real day proves nothing."""
    def but(change):
        day = copy.deepcopy(DAY)
        change(day["A"])
        return day
    yield "refund of another product", "refund", but(lambda a: a.update(refund=(0, LEMONADE, 1, "waste")))
    yield "refunded food back on the shelf", "cogs", but(lambda a: a.update(refund=(0, SOUP, 1, "restock")))
    yield "shortage forgotten", "loss", but(lambda a: a.update(missing={}))
    yield "unpaid pause counted as work", "paid_seconds", but(
        lambda a: a["work"]["Liis"].update(pause=("12:00", "12:30", True)))
    yield "paid pause taken off", "paid_seconds", but(
        lambda a: a["work"]["Toomas"].update(pause=("13:00", "13:15", False)))
    yield "one sale twice", "gross", but(lambda a: a["sales"].append(a["sales"][1]))
    yield "card money in the drawer", "drawer", but(
        lambda a: a["sales"].__setitem__(2, ("cash", a["sales"][2][1])))
