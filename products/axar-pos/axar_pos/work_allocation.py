"""What the working time was for: an event, a place that sells, production (#415 W1).

The approved attendance stays the only source of time and of its cost. An allocation divides the paid seconds of a shift;
it makes no new time, no pay and no posting. What nobody named is unallocated, never nothing and never guessed.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction

from . import people_costing as calc

KINDS = ("event", "sales_place", "production", "transport", "administration")


@dataclass(frozen=True, order=True)
class Carrier:
    """What bears the cost. Not the place where the person stood: a cook at the café may work for a wedding."""
    kind: str
    ref: str

    def __post_init__(self):
        if self.kind not in KINDS or not self.ref.strip():
            raise ValueError("a cost carrier needs a known kind and an identity")


UNALLOCATED = None


@dataclass(frozen=True)
class Share:
    carrier: Carrier | None
    seconds: int
    activity: str = ""


def _by_name(carrier: Carrier | None) -> tuple[str, str]:
    return (carrier.kind, carrier.ref) if carrier else ("", "")


def paid_seconds(segment: calc.WorkSegment) -> int:
    return calc.paid_in_window(segment, segment.start, segment.end, segment.end)


def check_shares(segment: calc.WorkSegment, shares: Sequence[Share]) -> None:
    if segment.end is None:
        raise ValueError("a shift that still goes on cannot be divided")
    seen = set()
    for share in shares:
        if share.carrier is UNALLOCATED:
            raise ValueError("unallocated is what is left, not a place for work")
        if type(share.seconds) is not int or share.seconds <= 0:
            raise ValueError("a share is whole seconds above zero")
        if (share.carrier, share.activity) in seen:
            raise ValueError("the same work is written twice")
        seen.add((share.carrier, share.activity))
    if sum(share.seconds for share in shares) > paid_seconds(segment):
        raise ValueError("the shares are more than the paid time")


def _weights(segment: calc.WorkSegment, shares: Sequence[Share]) -> tuple[dict[Carrier | None, Fraction], bool]:
    """The parts of one shift, together exactly one, and whether a person has to look at them again."""
    whole = {UNALLOCATED: Fraction(1)}
    if not shares or segment.end is None:
        return whole, bool(shares)
    try:
        check_shares(segment, shares)
    except ValueError:                                                  # the shift was corrected after it was divided
        return whole, True
    paid, parts = paid_seconds(segment), {}
    for share in shares:
        parts[share.carrier] = parts.get(share.carrier, Fraction()) + Fraction(share.seconds, paid)
    if left := 1 - sum(parts.values()):
        parts[UNALLOCATED] = left
    return parts, False


def _within(total: int, exact: Mapping[Carrier | None, Fraction]) -> dict[Carrier | None, int]:
    """Whole units of an already rounded total; the odd ones go to the largest remainder, then by name."""
    rows = {key: value.numerator // value.denominator for key, value in exact.items()}
    order = sorted(exact, key=lambda key: (rows[key] - exact[key], _by_name(key)))
    for key in order[:total - sum(rows.values())]:
        rows[key] += 1
    return rows


def labour_by_carrier(segments: list[calc.WorkSegment], shares: Mapping[str, Sequence[Share]],
                      start: datetime, end: datetime, as_of: datetime) -> dict[tuple[str, Carrier | None], dict]:
    """The day's labour by place and carrier. A place's rows add up to its row in ``calc.daily_labour``, to the second and cent."""
    calc.check_segments(segments)
    rows: dict[tuple[str, Carrier | None], dict] = {}
    people: dict[str, list] = {}
    for segment in segments:
        people.setdefault(segment.staff_id, []).append(segment)
    for theirs in people.values():
        # Each person is rounded by the day's own rule; the carriers share what it gave to the place.
        for place, total in calc.daily_labour(theirs, start, end, as_of).items():
            exact = {name: {} for name in ("paid_seconds", "known_gross_cents", "known_employer_cost_cents")}
            for segment in theirs:
                paid = calc.paid_in_window(segment, start, end, as_of) if segment.location_id == place else 0
                if not paid:
                    continue
                parts, again = _weights(segment, shares.get(segment.segment_id, ()))
                rate = segment.rate
                gross = rate.gross(paid) if rate else None
                cost = gross * rate.employer_cost_bp / 10000 if rate and rate.employer_cost_bp is not None else None
                for carrier, part in parts.items():
                    row = rows.setdefault((place, carrier), {"paid_seconds": 0, "known_gross_cents": 0, "known_employer_cost_cents": 0,
                        "missing_rate_segments": 0, "missing_burden_segments": 0, "estimated_segments": 0, "to_review": []})
                    for name, value in (("paid_seconds", Fraction(paid)), ("known_gross_cents", gross), ("known_employer_cost_cents", cost)):
                        exact[name][carrier] = exact[name].get(carrier, Fraction()) + (value or 0) * part
                    row["missing_rate_segments"] += gross is None
                    row["missing_burden_segments"] += gross is not None and cost is None
                    row["estimated_segments"] += segment.end is None or not segment.approved or (rate is not None and rate.kind == "monthly")
                    if again:
                        row["to_review"].append(segment.segment_id)
            for name, parts in exact.items():
                for carrier, amount in _within(total[name], parts).items():
                    rows[place, carrier][name] += amount
    for row in rows.values():
        row["gross_cents"] = None if row["missing_rate_segments"] else row["known_gross_cents"]
        row["employer_cost_cents"] = (None if row["missing_rate_segments"] or row["missing_burden_segments"]
                                      else row["known_employer_cost_cents"])
        row["status"] = ("missing" if row["employer_cost_cents"] is None
                         else "estimate" if row["estimated_segments"] or row["to_review"] else "confirmed_input")
    return rows


def divide_fund(total_cents: int, seconds: Mapping[Carrier | None, int]) -> dict[Carrier | None, int]:
    """One paid sum (a month's pay) by the time worked. With no known work the whole sum stays unallocated."""
    if not any(seconds.values()):
        return {UNALLOCATED: total_cents}
    names = {_by_name(carrier): carrier for carrier in seconds}
    keys = {f"{kind}\x00{ref}": names[kind, ref] for kind, ref in names}
    given = calc.allocate_cents(total_cents, {key: seconds[carrier] for key, carrier in keys.items()})
    return {keys[key]: cents for key, cents in given.items()}


def difference(before: Mapping[Carrier | None, int], after: Mapping[Carrier | None, int]) -> dict[Carrier | None, int]:
    """What is posted beside the earlier sums, so that those stay as they were and nothing is counted twice."""
    change = {key: after.get(key, 0) - before.get(key, 0) for key in {**before, **after}}
    return {key: cents for key, cents in change.items() if cents}
