"""Synthetic #4 contract: committed write, lost response, restart, read only."""
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path
import json
import sqlite3

import pytest

from axar_pos.books_readback import Candidate, Journal, JournalLine, Readback, verify_readback


A = Journal("company-test", "A", "AXAR:test:A:1", date(2026, 12, 20), "EUR", (
    JournalLine("cash", 2000, 0, (("outlet", "A"), ("department", "food"))),
    JournalLine("revenue", 0, 2000, (("outlet", "A"),)),
))
B = replace(A, outlet="B", reference="AXAR:test:B:1", lines=(
    JournalLine("cash", 2000, 0, (("outlet", "B"), ("department", "food"))),
    JournalLine("revenue", 0, 2000, (("outlet", "B"),)),
))


class LocalProvider:
    """Deliberately permits duplicate writes; the recovery must never call write."""

    def __init__(self, path: Path):
        self.path = path
        with sqlite3.connect(path) as db:
            db.execute("create table if not exists records (id integer primary key, journal text)")

    def write(self, journal: Journal, *, lose_reply: bool = False) -> str:
        with sqlite3.connect(self.path) as db:
            cursor = db.execute("insert into records(journal) values (?)", (json.dumps(asdict(journal), default=date.isoformat),))
        if lose_reply:
            raise TimeoutError("committed, response lost")
        return f"test-receipt-{cursor.lastrowid}"

    def read(self) -> list[Candidate]:
        with sqlite3.connect(self.path) as db:
            rows = db.execute("select id, journal from records order by id").fetchall()
        candidates = []
        for row, data in rows:
            journal = json.loads(data)
            journal["business_date"] = date.fromisoformat(journal["business_date"])
            journal["lines"] = tuple(
                JournalLine(**{**line, "dimensions": tuple(map(tuple, line["dimensions"]))})
                for line in journal["lines"]
            )
            candidates.append(Candidate(f"test-receipt-{row}", Journal(**journal)))
        return candidates


def test_lost_reply_and_restart_do_not_make_duplicate_entry(tmp_path):
    path = tmp_path / "synthetic-provider.db"
    writer = LocalProvider(path)
    with pytest.raises(TimeoutError, match="committed"):
        writer.write(A, lose_reply=True)
    assert writer.write(B) == "test-receipt-2"
    del writer

    # Restart using the same persisted provider store. These are equal amounts
    # on the same day. B's record cannot acknowledge A.
    recovered = LocalProvider(path)
    a, b = recovered.read()
    assert verify_readback(A, [b], lookup_complete=True) == Readback("unknown")
    assert verify_readback(A, [a], lookup_complete=False) == Readback("unknown")
    for _ in range(3):
        rows = recovered.read()
        assert verify_readback(A, rows, lookup_complete=True) == Readback("verified", "test-receipt-1")
        assert verify_readback(B, rows, lookup_complete=True) == Readback("verified", "test-receipt-2")
    assert recovered.read() == [a, b]


@pytest.mark.parametrize("found", [
    Candidate(None, A),
    Candidate("   ", A),
    Candidate("a", replace(A, reference="")),
    Candidate("a", replace(A, company="other-company")),
    Candidate("a", replace(A, outlet="B")),
    Candidate("a", replace(A, business_date=date(2026, 12, 21))),
    Candidate("a", replace(A, currency="USD")),
    Candidate("a", replace(A, lines=(A.lines[0], replace(A.lines[1], account="other")))),
    Candidate("a", replace(A, lines=(A.lines[0], replace(A.lines[1], dimensions=(("outlet", "B"),))))),
    Candidate("a", replace(A, lines=(A.lines[0], A.lines[1], A.lines[1]))),
    Candidate("a", replace(A, lines=(replace(A.lines[0], debit_cents=2000.0), A.lines[1]))),
])
def test_unproven_record_remains_unknown(found):
    assert verify_readback(A, [found], lookup_complete=True) == Readback("unknown")


def test_duplicate_reference_or_receipt_is_not_proof():
    exact = Candidate("confirmed", A)
    wrong_outlet_same_reference = Candidate("other", replace(A, outlet="B"))
    for duplicate in (exact, wrong_outlet_same_reference, Candidate("confirmed", B)):
        assert verify_readback(A, [exact, duplicate], lookup_complete=True) == Readback("unknown")


def test_reordered_rows_and_dimension_keys_match():
    debit, credit = A.lines
    reported = replace(A, lines=(credit, replace(debit, dimensions=debit.dimensions[::-1])))
    assert verify_readback(A, [Candidate("a", reported)], lookup_complete=True) == Readback("verified", "a")
