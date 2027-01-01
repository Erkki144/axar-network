"""F208: the log says what happened and where, never whose data it was about.

An error's own text can carry a whole row ("Failing row contains ..."), a typed name or a token, and
the web server writes every address with what was searched for. Set where a log record is made, so it
holds for every logger and for an operator's own handlers too.
"""

from __future__ import annotations

import logging
import sqlite3
import traceback

import psycopg

_CAUSE = "\nThe above exception was the direct cause of the following exception:\n\n"
_CONTEXT = "\nDuring handling of the above exception, another exception occurred:\n\n"


def reason(e: BaseException) -> str:
    """What may be said of an error besides its kind: words that never hold a value from a request or a row."""
    if isinstance(e, psycopg.Error):
        d = e.diag                                              # names from the schema only, not the message
        return " ".join(f"{k}={v}" for k, v in (("sqlstate", e.sqlstate), ("table", d.table_name),
                                                ("column", d.column_name), ("constraint", d.constraint_name)) if v)
    # SQLite names tables and columns, never values. SQLCipher's driver is another class with the same words.
    if isinstance(e, sqlite3.Error) or type(e).__module__.partition(".")[0] == "sqlcipher3":
        return str(e)
    if isinstance(e, OSError) and e.errno is not None:          # without the file's name
        return f"[Errno {e.errno}] {e.strerror}"
    return ""


def _name(e: BaseException) -> str:
    kind = type(e)
    return kind.__qualname__ if kind.__module__ == "builtins" else f"{kind.__module__}.{kind.__qualname__}"


def describe(e: BaseException, seen: set[int] | None = None) -> str:
    """The usual traceback, with its causes, without the errors' own texts."""
    seen = seen if seen is not None else set()
    seen.add(id(e))
    out = ""
    before, link = (e.__cause__, _CAUSE) if e.__cause__ is not None else \
        (None if e.__suppress_context__ else e.__context__, _CONTEXT)
    if before is not None and id(before) not in seen:
        out = describe(before, seen) + "\n" + link
    if e.__traceback__ is not None:
        out += "Traceback (most recent call last):\n" + "".join(traceback.format_tb(e.__traceback__))
    why = reason(e)
    out += _name(e) + (f": {why}" if why else "")
    if isinstance(e, BaseExceptionGroup):
        for part in e.exceptions:
            if id(part) not in seen:
                out += "\n\nOne of the group:\n" + describe(part, seen)
    return out


def _clean(record: logging.LogRecord) -> logging.LogRecord:
    if record.exc_info and record.exc_info[1] is not None:
        record.exc_text = describe(record.exc_info[1])          # formatters use this instead of writing their own
    if record.name == "uvicorn.access" and isinstance(record.args, tuple) and len(record.args) == 5:
        client, method, address, version, status = record.args
        record.args = (client, method, str(address).partition("?")[0], version, status)
    return record


def install() -> None:
    make = logging.getLogRecordFactory()
    if getattr(make, "axar_private", False):
        return

    def factory(*args, **kwargs) -> logging.LogRecord:
        return _clean(make(*args, **kwargs))

    factory.axar_private = True
    logging.setLogRecordFactory(factory)
