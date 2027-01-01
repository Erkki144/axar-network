"""Literal case-insensitive search for Product Core registries.

SQLite installs a unicode-aware lower() in db.make_engine. PostgreSQL's
lower() otherwise depends on the database collation (including plain C).
Translate only relevant Estonian letters explicitly before lower() on PostgreSQL;
LIKE's percent and underscore are user text, never wildcards.
"""
from sqlalchemy import func

_UPPER = "IÕÄÖÜŠŽ"
_LOWER = _UPPER.lower()


def folded(session, column, value: str):
    """The column in lower case, as far as ``value`` (lower case already) needs it."""
    # Only characters present in the search needle need explicit folding.
    # Keep ordinary SKU searches on the cheap lower() path. I also needs
    # explicit folding for locales with a different uppercase I mapping.
    if session.get_bind().dialect.name == "postgresql":
        upper = "".join(c for c, lower in zip(_UPPER, _LOWER) if lower in value)
        if upper:
            column = func.translate(column, upper, upper.lower())
    return func.lower(column)


def literal_contains(session, column, query: str):
    value = query.strip().lower()
    return folded(session, column, value).contains(value, autoescape=True)
