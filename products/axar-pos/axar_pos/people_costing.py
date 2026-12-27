"""Management cost oracle for PEOPLE / location results.

No payroll payment or statutory calculation. Gross and configured total employer
cost are distinct; an unknown burden never becomes zero. Times are real elapsed
UTC seconds, while the caller supplies the business-day window. Monthly accruals
are estimates until the complete pay period is allocated and approved.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from fractions import Fraction
from typing import Literal, Mapping


def integer(value: int, name: str, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")
    return value


def utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None or value.microsecond:
        raise ValueError("use a timezone-aware whole-second timestamp")
    return value.astimezone(timezone.utc)


def seconds(start: datetime, end: datetime) -> int:
    delta = utc(end) - utc(start)
    return delta.days * 86400 + delta.seconds


def half_up(value: Fraction) -> int:
    sign = -1 if value < 0 else 1
    x = abs(value)
    return sign * ((2 * x.numerator + x.denominator) // (2 * x.denominator))


def allocate_cents(total_cents: int, weights: Mapping[str, int]) -> dict[str, int]:
    """Allocate a fixed period amount exactly, including negative corrections.

    Tie-break by stable key; callers must retain the original approved weights.
    No allocation is silently made when there is no evidence of work.
    """
    if type(total_cents) is not int:
        raise ValueError("total_cents must be an integer")
    for value in weights.values():
        integer(value, "weight")
    denominator = sum(weights.values())
    if not denominator:
        if total_cents:
            raise ValueError("nonzero amount has no allocation evidence")
        return {key: 0 for key in weights}
    sign = -1 if total_cents < 0 else 1
    exact = {key: Fraction(abs(total_cents) * weight, denominator) for key, weight in weights.items()}
    allocated = {key: n.numerator // n.denominator for key, n in exact.items()}
    remaining = abs(total_cents) - sum(allocated.values())
    order = sorted(exact, key=lambda key: (-(exact[key] - allocated[key]), key))
    for key in order[:remaining]:
        allocated[key] += 1
    return {key: sign * value for key, value in allocated.items()}


def _round_rows(exact: Mapping[str, Fraction]) -> dict[str, int]:
    """Round once for this group, then distribute remainder deterministically."""
    rounded = {key: value.numerator // value.denominator for key, value in exact.items()}
    remaining = half_up(sum(exact.values(), Fraction())) - sum(rounded.values())
    order = sorted(exact, key=lambda key: (-(exact[key] - rounded[key]), key))
    for key in order[:remaining]:
        rounded[key] += 1
    return rounded


@dataclass(frozen=True)
class PaySnapshot:
    version_id: str
    kind: Literal["hourly", "monthly"]
    gross_cents: int
    # Total employer cost in basis points of gross; e.g. 10000 = gross alone.
    # This is a confirmed finance input, never a hard-coded statutory rate.
    employer_cost_bp: int | None
    monthly_paid_minutes: int | None = None

    def __post_init__(self):
        if not self.version_id:
            raise ValueError("pay snapshot needs a version")
        integer(self.gross_cents, "gross_cents")
        if self.employer_cost_bp is not None:
            integer(self.employer_cost_bp, "employer_cost_bp", minimum=10000)
        if self.kind == "monthly":
            integer(self.monthly_paid_minutes, "monthly_paid_minutes", minimum=1)
        elif self.kind != "hourly" or self.monthly_paid_minutes is not None:
            raise ValueError("monthly denominator is only for monthly pay")

    def gross(self, paid_seconds: int) -> Fraction:
        integer(paid_seconds, "paid_seconds")
        divisor = 3600 if self.kind == "hourly" else self.monthly_paid_minutes * 60
        return Fraction(self.gross_cents * paid_seconds, divisor)


@dataclass(frozen=True)
class WorkSegment:
    segment_id: str
    staff_id: str
    location_id: str
    position: str
    start: datetime
    end: datetime | None
    # Unpaid breaks only. An open current break has end None.
    unpaid_breaks: tuple[tuple[datetime, datetime | None], ...]
    rate: PaySnapshot | None
    approved: bool = False

    def __post_init__(self):
        if not all((self.segment_id, self.staff_id, self.location_id, self.position)):
            raise ValueError("segment needs person, place and job")
        start = utc(self.start)
        end = utc(self.end) if self.end is not None else None
        if end is not None and end <= start:
            raise ValueError("shift end must follow start")
        if self.approved and end is None:
            raise ValueError("an open shift cannot be approved")
        last = start
        for a, b in self.unpaid_breaks:
            a = utc(a)
            if last is None or a < last or (end is not None and a >= end):
                raise ValueError("break outside shift or overlapping")
            if b is None:
                if end is not None:
                    raise ValueError("closed shift needs closed breaks")
                last = None
                continue
            b = utc(b)
            if b <= a or (end is not None and b > end):
                raise ValueError("break outside shift or empty")
            last = b


def check_segments(segments: list[WorkSegment]) -> None:
    seen: set[str] = set()
    previous: dict[str, datetime | None] = {}
    for segment in sorted(segments, key=lambda row: (row.staff_id, utc(row.start), row.segment_id)):
        if segment.segment_id in seen:
            raise ValueError("duplicate work segment")
        seen.add(segment.segment_id)
        if segment.staff_id in previous:
            last = previous[segment.staff_id]
            if last is None or utc(segment.start) < last:
                raise ValueError("one person cannot work overlapping locations/jobs")
        previous[segment.staff_id] = utc(segment.end) if segment.end else None


def _intersection(a: datetime, b: datetime, c: datetime, d: datetime) -> int:
    return max(0, seconds(max(a, c), min(b, d)))


def paid_in_window(segment: WorkSegment, start: datetime, end: datetime, as_of: datetime) -> int:
    """Clip attendance to one business day and the last confirmed observation."""
    start, end, as_of = utc(start), utc(end), utc(as_of)
    if end <= start:
        raise ValueError("empty business window")
    stop = min(end, as_of, utc(segment.end) if segment.end else as_of)
    beg = utc(segment.start)
    if stop <= max(start, beg):
        return 0
    paid = _intersection(beg, stop, start, end)
    for a, b in segment.unpaid_breaks:
        paid -= _intersection(utc(a), min(utc(b), stop) if b else stop, max(start, beg), stop)
    if paid < 0:
        raise ValueError("unpaid break exceeds attendance")
    return paid


def daily_labour(segments: list[WorkSegment], start: datetime, end: datetime,
                 as_of: datetime) -> dict[str, dict]:
    """Known gross, employer accrual and evidence by actual location.

    The same person's pay may come from different effective pay snapshots and
    jobs. Draft/open/monthly segments give estimates; missing terms or employer
    cost keep the location total unknown. Nothing is a payroll posting.
    """
    check_segments(segments)
    if utc(end) <= utc(start):
        raise ValueError("empty business window")
    result: dict[str, dict] = {}
    gross_by_staff: dict[str, dict[str, Fraction]] = {}
    cost_by_staff: dict[str, dict[str, Fraction]] = {}
    for seg in segments:
        paid = paid_in_window(seg, start, end, as_of)
        if not paid:
            continue
        row = result.setdefault(seg.location_id, {"paid_seconds": 0, "known_gross_cents": 0,
            "known_employer_cost_cents": 0, "missing_rate_segments": 0, "missing_burden_segments": 0,
            "estimated_segments": 0, "staff_ids": set()})
        row["paid_seconds"] += paid
        row["staff_ids"].add(seg.staff_id)
        if seg.rate is None:
            row["missing_rate_segments"] += 1
            continue
        gross = seg.rate.gross(paid)
        by_place = gross_by_staff.setdefault(seg.staff_id, {})
        by_place[seg.location_id] = by_place.get(seg.location_id, Fraction()) + gross
        if seg.rate.employer_cost_bp is None:
            row["missing_burden_segments"] += 1
        else:
            cost = gross * seg.rate.employer_cost_bp / 10000
            by_place = cost_by_staff.setdefault(seg.staff_id, {})
            by_place[seg.location_id] = by_place.get(seg.location_id, Fraction()) + cost
        if seg.end is None or not seg.approved or seg.rate.kind == "monthly":
            row["estimated_segments"] += 1
    for table, field in ((gross_by_staff, "known_gross_cents"), (cost_by_staff, "known_employer_cost_cents")):
        for exact in table.values():
            for place, amount in _round_rows(exact).items():
                result[place][field] += amount
    for row in result.values():
        row["staff_count"] = len(row.pop("staff_ids"))
        row["gross_cents"] = None if row["missing_rate_segments"] else row["known_gross_cents"]
        row["employer_cost_cents"] = (
            None if row["missing_rate_segments"] or row["missing_burden_segments"] else row["known_employer_cost_cents"])
        row["status"] = ("missing" if row["employer_cost_cents"] is None
                         else "estimate" if row["estimated_segments"] else "confirmed_input")
    return result


@dataclass(frozen=True)
class CostEvidence:
    cents: int | None
    status: Literal["missing", "estimated", "confirmed"]

    def __post_init__(self):
        if self.status not in ("missing", "estimated", "confirmed"):
            raise ValueError("invalid evidence status")
        if self.status == "missing":
            if self.cents is not None:
                raise ValueError("missing cost is unknown, not zero")
        elif type(self.cents) is not int:
            raise ValueError("known evidence must be integer cents")


def operating_result(*, revenue_net_vat: CostEvidence, cogs: CostEvidence,
                     labour: CostEvidence, rent: CostEvidence, other: CostEvidence,
                     confirmed_day: bool) -> dict:
    """All major categories must be known to show result; explicit zero is valid.
    COGS/refund reversals, rent adjustments and other costs may be negative.
    Confirmed means all inputs and day closure are confirmed, not annual profit.
    """
    values = {"revenue": revenue_net_vat, "cogs": cogs, "labour": labour, "rent": rent, "other": other}
    missing = [key for key, value in values.items() if value.status == "missing"]
    margin = None if revenue_net_vat.cents is None or cogs.cents is None else revenue_net_vat.cents - cogs.cents
    result = None if missing else revenue_net_vat.cents - sum(v.cents for k, v in values.items() if k != "revenue")
    return {"gross_margin_cents": margin, "operating_result_cents": result, "missing": missing,
            "status": "incomplete" if missing else (
                "confirmed" if confirmed_day and all(v.status == "confirmed" for v in values.values()) else "estimated")}


def monthly_daily_amount(monthly_cents: int, day) -> int:
    """Calendar-day accrual, using one cumulative rounding boundary per day.

    Sum across all calendar days is exactly the monthly amount. When a contract
    starts/ends midmonth, only its effective days are accrued; actual invoice
    evidence may replace the estimate instead of double-counting it.
    """
    from calendar import monthrange
    integer(monthly_cents, "monthly_cents")
    count = monthrange(day.year,day.month)[1]
    return half_up(Fraction(monthly_cents*day.day,count)) - half_up(Fraction(monthly_cents*(day.day-1),count))
