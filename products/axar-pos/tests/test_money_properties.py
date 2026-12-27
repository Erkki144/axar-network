"""Property tests for axar_pos.money against an independent exact oracle.

Every money rule here is checked against plain rational arithmetic
(``fractions.Fraction``), not against itself. Inputs come from a seeded
generator (stdlib only, reproducible) plus every edge value we know of:
0, 1 cent, the half-cent boundary, negative amounts for refunds and very
large totals. A failure prints the seed and the input.

Failure catalogue: docs/blueprint/FAILURE_CATALOG.md (F01-F04).
"""

import random
from fractions import Fraction
from decimal import Decimal

import pytest

from axar_pos.money import allocate_half_up, format_eur, round_cash, vat_from_gross

SEED = 20261222
N = 20_000
RATES = [0, 500, 900, 1300, 2000, 2200, 2400, 2500, 2700]  # basis points incl. EU edge rates
EDGES = [0, 1, 2, 3, 4, 5, 6, 7, 12, 13, 62, 124, 125, 99_999, 10**9, 10**12]


def half_up(x: Fraction) -> int:
    """Exact commercial rounding: half away from zero."""
    sign = -1 if x < 0 else 1
    a = abs(x)
    whole = a.numerator // a.denominator
    if a - whole >= Fraction(1, 2):
        whole += 1
    return sign * whole


def amounts(rng: random.Random, n: int = N):
    yield from EDGES
    yield from (-e for e in EDGES)
    for _ in range(n):
        yield rng.choice([rng.randint(-5_000, 5_000), rng.randint(-10**7, 10**7), rng.randint(0, 10**11)])


@pytest.fixture
def rng():
    return random.Random(SEED)


# --------------------------------------------------------------------- VAT (F01)

def test_vat_equals_exact_rational_vat_rounded_half_up(rng):
    for gross in amounts(rng):
        for rate in RATES:
            exact = Fraction(gross * rate, 10_000 + rate)
            got = vat_from_gross(gross, rate)
            assert got == half_up(exact), (SEED, gross, rate, got, exact)


def test_vat_never_exceeds_gross_and_net_never_negative(rng):
    for gross in amounts(rng):
        if gross < 0:
            continue
        for rate in RATES:
            vat = vat_from_gross(gross, rate)
            assert 0 <= vat <= gross, (gross, rate, vat)
            assert gross - vat >= 0


def test_vat_is_sign_symmetric_so_a_refund_mirrors_the_sale(rng):
    for gross in amounts(rng):
        for rate in RATES:
            assert vat_from_gross(-gross, rate) == -vat_from_gross(gross, rate), (gross, rate)


def test_vat_is_monotonic_in_gross():
    for rate in RATES:
        prev = vat_from_gross(0, rate)
        for gross in range(1, 50_000):
            cur = vat_from_gross(gross, rate)
            assert 0 <= cur - prev <= 1, (rate, gross, prev, cur)
            prev = cur


# --------------------------------------------------------- refund shares (F02)

def test_cumulative_shares_never_drift_and_end_exactly_at_total(rng):
    """Any order of partial refunds: Σ increments == total, each increment >= 0."""
    for _ in range(5_000):
        whole = rng.randint(1, 200)
        total = rng.choice([rng.randint(0, 50), rng.randint(0, 10**6)])
        done, given = 0, 0
        while done < whole:
            step = rng.randint(1, whole - done)
            share = allocate_half_up(total, done + step, whole)
            inc = share - given
            assert inc >= 0, (total, whole, done, step)
            assert inc <= half_up(Fraction(total * step, whole)) + 1  # never more than its fair share + 1 cent
            given, done = share, done + step
        assert given == total, (total, whole)


def test_allocation_matches_exact_pro_rata(rng):
    for _ in range(N):
        whole = rng.randint(1, 1_000)
        part = rng.randint(0, whole)
        total = rng.randint(0, 10**9)
        assert allocate_half_up(total, part, whole) == half_up(Fraction(total * part, whole))


@pytest.mark.parametrize("total,part,whole", [(-1, 1, 2), (10, 3, 2), (10, -1, 2), (10, 0, 0)])
def test_allocation_rejects_impossible_input(total, part, whole):
    with pytest.raises(ValueError):
        allocate_half_up(total, part, whole)


# ----------------------------------------------------------- cash rounding (F03)

def test_cash_rounding_is_nearest_multiple_and_bounded(rng):
    for amount in amounts(rng):
        for step in (1, 5, 10, 50):
            r = round_cash(amount, step)
            assert r % step == 0, (amount, step, r)
            assert abs(r - amount) * 2 <= step, (amount, step, r)
            assert r == half_up(Fraction(amount, step)) * step
            assert round_cash(r, step) == r  # idempotent: a rounded amount never moves again


def test_cash_rounding_one_cent_step_is_identity(rng):
    for amount in amounts(rng):
        assert round_cash(amount, 1) == amount


def test_cash_rounding_is_sign_symmetric_so_cash_back_mirrors_cash_in(rng):
    for amount in amounts(rng):
        assert round_cash(-amount, 5) == -round_cash(amount, 5)


# ------------------------------------------------------- no float on money (F04)

@pytest.mark.parametrize("fn,args", [
    pytest.param(vat_from_gross, (1.0, 2400), id="vat-gross-float"),
    pytest.param(vat_from_gross, (1, 2400.0), id="vat-rate-float"),
    pytest.param(round_cash, (103.0, 5), id="cash-amount-float"),
    pytest.param(round_cash, (103, 5.0), id="cash-step-float"),
    pytest.param(allocate_half_up, (10.0, 1, 2), id="allocation-total-float"),
    pytest.param(allocate_half_up, (10, 1.0, 2), id="allocation-part-float"),
    pytest.param(allocate_half_up, (10, 1, 2.0), id="allocation-whole-float"),
    pytest.param(format_eur, (1.0,), id="format-float"),
])
def test_float_amounts_are_not_silently_accepted(fn, args):
    """Reject, do not round or coerce, even when a float is numerically integral."""
    with pytest.raises(TypeError, match="integer cents"):
        fn(*args)


@pytest.mark.parametrize("invalid", [True, False, Decimal("1"), Fraction(1, 1), "1", None])
def test_all_money_arguments_require_actual_integer_type(invalid):
    for fn, valid in ((vat_from_gross, (124, 2400)), (round_cash, (103, 5)),
                      (allocate_half_up, (10, 1, 2)), (format_eur, (124,))):
        for i in range(len(valid)):
            args = list(valid)
            args[i] = invalid
            with pytest.raises(TypeError, match="integer cents"):
                fn(*args)
