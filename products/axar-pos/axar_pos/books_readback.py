"""Pure matching for issue #4. No transport, queue writes or retry decisions.

The caller supplies the original, frozen journal and *all* lookup candidates
from the intended provider account (including all result pages). A missing or
unreadable result says nothing about whether an earlier write committed.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal


@dataclass(frozen=True)
class JournalLine:
    account: str
    debit_cents: int
    credit_cents: int
    # Each provider adapter maps dimensions to canonical keys before matching.
    dimensions: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Journal:
    company: str
    outlet: str
    reference: str
    business_date: date
    currency: str
    lines: tuple[JournalLine, ...]


@dataclass(frozen=True)
class Candidate:
    receipt_id: str | None
    journal: Journal


@dataclass(frozen=True)
class Readback:
    status: Literal["verified", "unknown"]
    receipt_id: str | None = None


def _normalized_lines(journal: Journal) -> Counter | None:
    result: Counter = Counter()
    debit = credit = 0
    for line in journal.lines:
        d, c = line.debit_cents, line.credit_cents
        if not line.account.strip() or type(d) is not int or type(c) is not int:
            return None
        if min(d, c) < 0 or bool(d) == bool(c):
            return None
        keys = {key for key, _ in line.dimensions}
        if len(keys) != len(line.dimensions) or any(
            not key.strip() or not value.strip() for key, value in line.dimensions
        ):
            return None
        debit += d
        credit += c
        result[(line.account, d, c, tuple(sorted(line.dimensions)))] += 1
    return result if debit > 0 and debit == credit else None


def verify_readback(
    expected: Journal, candidates: Sequence[Candidate], *, lookup_complete: bool,
) -> Readback:
    """Return a receipt only for one exact record; everything else stays unknown.

    Within a provider company, the immutable reference identifies the original
    export. Check count before comparing outlets or amounts: don't hide a
    duplicate under a wrong outlet by filtering it out.
    """
    unknown = Readback("unknown")
    if not lookup_complete or not all(
        value.strip() for value in (expected.company, expected.outlet, expected.reference, expected.currency)
    ):
        return unknown
    matched = [x for x in candidates
               if x.journal.company == expected.company and x.journal.reference == expected.reference]
    if len(matched) != 1:
        return unknown
    found = matched[0]
    receipt_id = found.receipt_id
    actual = found.journal
    if not receipt_id or not receipt_id.strip() or len(receipt_id) > 128:
        return unknown
    if sum(x.receipt_id == receipt_id for x in candidates if x.journal.company == expected.company) != 1:
        return unknown
    if (actual.outlet, actual.business_date, actual.currency) != (
        expected.outlet, expected.business_date, expected.currency,
    ):
        return unknown
    lines = _normalized_lines(expected)
    if lines is None or _normalized_lines(actual) != lines:
        return unknown
    return Readback("verified", receipt_id)
