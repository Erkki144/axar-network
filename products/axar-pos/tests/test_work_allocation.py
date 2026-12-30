"""Working time and its cost by what it was done for (#415 W1). The sums are the owner's own examples, not a forecast or a legal rate."""
import random
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from axar_pos import people_costing as calc
from axar_pos import work_allocation as wa

T = ZoneInfo("Europe/Tallinn")
DAY = (datetime(2026, 3, 10, 4, tzinfo=T), datetime(2026, 3, 11, 4, tzinfo=T))
H = 3600
HOURLY = calc.PaySnapshot("t1", "hourly", 1000, 12500)                      # 10,00 €/h, 12,50 €/h for the employer
WEDDING, FAIR, CAFE = wa.Carrier("event", "wedding"), wa.Carrier("event", "fair"), wa.Carrier("sales_place", "1")


def shift(ident="w1", staff="mari", place="1", start=datetime(2026, 3, 10, 9, tzinfo=T), hours=8, breaks=(), rate=HOURLY, approved=True):
    return calc.WorkSegment(ident, staff, place, "Kokk", start, start.astimezone(timezone.utc) + timedelta(hours=hours) if hours else None,
                            tuple(breaks), rate, approved)


def day(segments, shares, window=DAY):
    return wa.labour_by_carrier(segments, shares, *window, window[1])


def cents(rows, field="employer_cost_cents"):
    return {k: r[field] for (_place, k), r in rows.items()}


def test_eight_hours_for_the_event_and_the_cafe():
    parts = [wa.Share(WEDDING, 3 * H, "cooking"), wa.Share(CAFE, 2 * H), wa.Share(WEDDING, 3 * H, "serving")]
    rows = day([shift()], {"w1": parts})
    assert cents(rows, "gross_cents") == {WEDDING: 6000, CAFE: 2000}
    assert cents(rows) == {WEDDING: 7500, CAFE: 2500}
    assert {k: r["paid_seconds"] for (_p, k), r in rows.items()} == {WEDDING: 6 * H, CAFE: 2 * H}
    assert day([shift()], {"w1": list(reversed(parts))}) == rows                       # the order it was written in changes nothing


def test_the_unpaid_half_hour_belongs_to_nobody():
    noon = datetime(2026, 3, 10, 12, tzinfo=T)
    seg = shift(hours=8.5, breaks=[(noon, noon + timedelta(minutes=30))])
    assert cents(day([seg], {"w1": [wa.Share(WEDDING, 6 * H), wa.Share(CAFE, 2 * H)]})) == {WEDDING: 7500, CAFE: 2500}
    with pytest.raises(ValueError, match="more than the paid time"):
        wa.check_shares(seg, [wa.Share(WEDDING, 8 * H), wa.Share(CAFE, 1800)])


def test_what_nobody_named_is_said_to_be_unallocated():
    rows = day([shift()], {"w1": [wa.Share(WEDDING, 6 * H)]})
    assert cents(rows) == {WEDDING: 7500, wa.UNALLOCATED: 2500}
    assert cents(day([shift()], {})) == {wa.UNALLOCATED: 10000}


@pytest.mark.parametrize("parts, said", [
    ([wa.Share(WEDDING, 0)], "whole seconds above zero"), ([wa.Share(WEDDING, -5)], "whole seconds above zero"),
    ([wa.Share(WEDDING, 1.5)], "whole seconds above zero"), ([wa.Share(WEDDING, True)], "whole seconds above zero"),
    ([wa.Share(WEDDING, H, "cooking"), wa.Share(WEDDING, H, "cooking")], "written twice"),
    ([wa.Share(wa.UNALLOCATED, H)], "not a place for work")])
def test_what_cannot_be_written(parts, said):
    with pytest.raises(ValueError, match=said):
        wa.check_shares(shift(), parts)


def test_a_shift_that_still_goes_on_is_not_divided():
    with pytest.raises(ValueError, match="still goes on"):
        wa.check_shares(shift(hours=None, approved=False), [wa.Share(WEDDING, H)])


@pytest.mark.parametrize("kind, ref", [("party", "x"), ("event", ""), ("event", " ")])
def test_a_carrier_is_of_a_known_kind_and_has_an_identity(kind, ref):
    with pytest.raises(ValueError):
        wa.Carrier(kind, ref)


def test_one_person_is_not_at_two_events_at_once():
    late = shift("w2", start=datetime(2026, 3, 10, 16, tzinfo=T), hours=3)
    with pytest.raises(ValueError, match="overlapping"):
        day([shift(), late], {"w1": [wa.Share(WEDDING, H)], "w2": [wa.Share(FAIR, H)]})


def test_one_shift_does_not_stand_under_two_people():
    with pytest.raises(ValueError, match="duplicate"):
        day([shift(), shift(staff="jaan")], {"w1": [wa.Share(WEDDING, 8 * H)]})


def test_time_that_was_corrected_shorter_is_not_squeezed_to_fit():
    """Eight hours were divided, then the shift was corrected to seven: nobody knows whose hour went, so a person says it."""
    rows = day([shift(hours=7)], {"w1": [wa.Share(WEDDING, 6 * H), wa.Share(CAFE, 2 * H)]})
    assert cents(rows) == {wa.UNALLOCATED: 8750}
    assert rows["1", wa.UNALLOCATED]["to_review"] == ["w1"]


def test_an_unknown_rate_is_unknown_and_not_nothing():
    parts = {"w1": [wa.Share(WEDDING, 6 * H), wa.Share(CAFE, 2 * H)]}
    row = day([shift(rate=None)], parts)["1", WEDDING]
    assert (row["paid_seconds"], row["gross_cents"], row["employer_cost_cents"], row["status"]) == (6 * H, None, None, "missing")
    row = day([shift(rate=calc.PaySnapshot("t", "hourly", 1000, None))], parts)["1", WEDDING]
    assert (row["gross_cents"], row["employer_cost_cents"], row["status"]) == (6000, None, "missing")
    # another person's known pay stays known beside it, and the sum is still not called complete
    both = day([shift(rate=None), shift("w2", "jaan")], {**parts, "w2": [wa.Share(WEDDING, 8 * H)]})["1", WEDDING]
    assert (both["known_employer_cost_cents"], both["employer_cost_cents"]) == (10000, None)


def test_only_approved_hourly_time_is_more_than_an_estimate():
    parts = {"w1": [wa.Share(WEDDING, 8 * H)]}
    monthly = calc.PaySnapshot("m", "monthly", 160000, 13380, 9600)
    assert [day([s], parts)["1", WEDDING]["status"] for s in (shift(), shift(approved=False), shift(rate=monthly))] == [
        "confirmed_input", "estimate", "estimate"]


def test_night_work_is_counted_once_over_two_business_days():
    seg = shift(start=datetime(2026, 3, 10, 22, tzinfo=T))                              # 22.00–06.00, the business day turns at 4.00
    parts = {"w1": [wa.Share(WEDDING, 6 * H), wa.Share(CAFE, 2 * H)]}
    first, second = day([seg], parts), day([seg], parts, (DAY[1], DAY[1] + timedelta(days=1)))
    assert (cents(first), cents(second)) == ({WEDDING: 5625, CAFE: 1875}, {WEDDING: 1875, CAFE: 625})
    assert sum(r["paid_seconds"] for r in [*first.values(), *second.values()]) == 8 * H


@pytest.mark.parametrize("start, paid", [(datetime(2026, 3, 28, 22, tzinfo=T), 7), (datetime(2026, 10, 24, 22, tzinfo=T), 9)])
def test_the_night_the_clocks_change(start, paid):
    seg = calc.WorkSegment("w1", "mari", "1", "Kokk", start, (start + timedelta(hours=8)).replace(tzinfo=T), (), HOURLY, True)
    parts = [wa.Share(WEDDING, paid * H)]
    wa.check_shares(seg, parts)
    with pytest.raises(ValueError, match="more than the paid time"):
        wa.check_shares(seg, [wa.Share(WEDDING, paid * H + 1)])
    whole = (start - timedelta(hours=1), start + timedelta(hours=20))
    assert cents(day([seg], {"w1": parts}, whole)) == {WEDDING: paid * 1250}


def test_a_month_of_pay_is_one_sum_however_many_events_it_went_to():
    """1600 € worked 75 % for the event and 25 % for the café: 1200 and 400, together 1600 and never 3200."""
    assert wa.divide_fund(160000, {WEDDING: 120 * H, CAFE: 40 * H}) == {WEDDING: 120000, CAFE: 40000}
    assert wa.divide_fund(100, {WEDDING: 1, FAIR: 1, CAFE: 1}) == {FAIR: 34, WEDDING: 33, CAFE: 33}      # the odd cent: by name, always the same
    assert wa.divide_fund(160000, {}) == {wa.UNALLOCATED: 160000}                      # paid, and no work is known: not lost and not guessed


def test_the_real_pay_takes_the_place_of_the_estimate():
    estimate = {WEDDING: 118000, CAFE: 41000}
    actual = wa.divide_fund(160000, {WEDDING: 120 * H, FAIR: 10 * H, CAFE: 30 * H})
    change = wa.difference(estimate, actual)
    assert change == {WEDDING: 2000, FAIR: 10000, CAFE: -11000}
    assert sum(estimate.values()) + sum(change.values()) == 160000
    assert wa.difference(actual, actual) == {}
    assert wa.difference({WEDDING: 500, FAIR: 300}, {WEDDING: 800}) == {WEDDING: 300, FAIR: -300}      # work that was not for the fair is taken back


def test_every_second_and_cent_is_somewhere_and_only_once():
    """Whatever is written: the parts of a place add up to what the place's own day shows, to the cent."""
    rnd = random.Random(415)
    carriers = [WEDDING, FAIR, CAFE, wa.Carrier("production", "p"), wa.Carrier("transport", "t")]
    for _ in range(300):
        segments, shares = [], {}
        for person in range(rnd.randint(1, 4)):
            at = datetime(2026, 3, 10, rnd.randint(0, 6), rnd.randint(0, 59), tzinfo=timezone.utc)
            rate = rnd.choice([None, calc.PaySnapshot("a", "hourly", rnd.randint(1, 3333), rnd.choice([None, rnd.randint(10000, 17000)])),
                               calc.PaySnapshot("m", "monthly", rnd.randint(1, 333333), 13380, rnd.randint(1, 9999))])
            for n in range(rnd.randint(1, 3)):
                end = at + timedelta(seconds=rnd.randint(1, 9 * H))
                seg = calc.WorkSegment(f"{person}-{n}", f"p{person}", str(rnd.randint(1, 2)), "Kokk", at, end, (), rate, rnd.random() < .7)
                left, parts = calc.seconds(at, end), []
                for c in rnd.sample(carriers, rnd.randint(0, 4)):
                    if left:
                        parts.append(wa.Share(c, rnd.randint(1, left))); left -= parts[-1].seconds
                segments.append(seg); shares[seg.segment_id] = parts
                at = end + timedelta(seconds=rnd.randint(0, H))
        for window in (DAY, (DAY[1], DAY[1] + timedelta(days=1))):
            whole = calc.daily_labour(segments, *window, window[1])
            rows = day(segments, shares, window)
            for place, total in whole.items():
                mine = [r for (p, _k), r in rows.items() if p == place]
                for field in ("known_gross_cents", "known_employer_cost_cents"):
                    assert sum(r[field] for r in mine) == total[field]
                    assert all(r[field] >= 0 for r in mine)
                assert sum(r["paid_seconds"] for r in mine) == total["paid_seconds"]
            assert {p for p, _k in rows} == set(whole)
