"""Sales by the VAT rate for the accountant (inventory T6). Every cent is written out: 24 % coffee 2,50 and a 9 % book 10,90.

The rates change in the middle of a period and at midnight of a month; a refund keeps the rate of its receipt."""

from datetime import datetime, timezone

from axar_pos import services
from test_discount_report import a, ok, pay, report  # noqa: F401 - fixture and helpers


def rates(c, first, last=None):
    return {r["name"]: (r["untaxed_cents"], r["net_vat_cents"], r["net_cents"], r["refunds_cents"]) for r in report(c, first, last).json()["by_vat"]}


def set_tax(app, sku, category):
    from sqlalchemy import select

    from axar_pos.models import Product
    with app.state.session_factory.begin() as s:
        s.scalar(select(Product).where(Product.tenant_id == "t-a", Product.sku == sku)).tax_category = category


def test_two_rates_and_no_tax_at_all(a, app):  # noqa: F811
    a.open_drawer()
    set_tax(app, "SAI", "reduced")
    sale = pay(a, [("KOHV", 2, {}), ("SAI", 1, {})])                             # 5,00 with 0,97; 1,99 with 0,16
    assert rates(a, "2026-03-10") == {"24 %": (403, 97, 500, 0), "9 %": (183, 16, 199, 0)}
    set_tax(app, "SAI", "zero")
    pay(a, [("SAI", 1, {})])
    assert rates(a, "2026-03-10") == {"24 %": (403, 97, 500, 0), "9 %": (183, 16, 199, 0), "0 %": (199, 0, 199, 0)}
    boss = a.as_role("manager", cashier="juhataja")
    assert boss.refund(sale["id"], [(2, 1)]).status_code == 201                  # the bun of the first receipt was sold with 9 %
    assert rates(a, "2026-03-10") == {"24 %": (403, 97, 500, 0), "9 %": (0, 0, 0, 199), "0 %": (199, 0, 199, 0)}


def test_the_end_of_the_month_is_the_end_of_the_business_day(a, app, clock):  # noqa: F811
    app.state.settings.business_day_cutoff_hour = 4
    clock.at = datetime(2026, 3, 31, 10, tzinfo=timezone.utc)
    a.open_drawer()
    clock.at = datetime(2026, 3, 31, 23, tzinfo=timezone.utc)                    # 02:00 on the first of April in Tallinn
    pay(a, [("KOHV", 1, {})])
    assert services.business_date_for(clock.at, app.state.settings).isoformat() == "2026-03-31"
    assert rates(a, "2026-03-01", "2026-03-31") == {"24 %": (202, 48, 250, 0)} and rates(a, "2026-04-01", "2026-04-30") == {}
    assert report(a, "2026-04-01").json()["day_starts_hour"] == 4


def test_the_old_and_the_new_rate_stand_apart(a, clock):  # noqa: F811
    clock.at = datetime(2025, 6, 30, 10, tzinfo=timezone.utc)
    a.open_drawer()
    pay(a, [("KOHV", 1, {})])                                                    # 22 %: 0,45
    clock.at = datetime(2025, 7, 1, 10, tzinfo=timezone.utc)
    pay(a, [("KOHV", 1, {})])                                                    # 24 %: 0,48
    assert rates(a, "2025-06-30", "2025-07-01") == {"24 %": (202, 48, 250, 0), "22 %": (205, 45, 250, 0)}
    text = report(a, "2025-06-30", "2025-07-01", by="vat", format="csv").text.splitlines()
    assert text[1:] == ["24 %;2,02;0,48;2,50;0,00", "22 %;2,05;0,45;2,50;0,00", "KOKKU;4,07;0,93;5,00;0,00"]
