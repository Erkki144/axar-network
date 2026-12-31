"""F208: the server's log says what happened and where, never whose data it was about."""
import logging
import sqlite3
import subprocess
import sys

import httpx
import pytest
from pydantic import BaseModel, ValidationError
from sqlalchemy import insert
from sqlalchemy.exc import DBAPIError
from test_log_visible import ROOT, requests, serve

from axar_pos import private_log
from axar_pos.models import Staff

NAME = "Mari Maasikas"      # from here only: a traceback shows the source line too
OWNER = {"X-Tenant-ID": "demo", "X-Cashier-ID": "omanik", "X-Role": "owner"}


def test_what_was_searched_for_is_not_in_the_servers_log(tmp_path):
    def look(base):
        assert httpx.get(f"{base}/admin/search", params={"q": "Maasikas"}, headers=OWNER, timeout=5).status_code == 200
        httpx.get(base.replace("/api/v1", "/pos/"), params={"kassa": "ENROL-CODE-1"}, timeout=5)

    text = serve(tmp_path, also=look)
    assert "Maasikas" not in text and "ENROL-CODE-1" not in text, text
    assert '"GET /api/v1/admin/search HTTP/1.1" 200' in text, text            # the web server's own line is still there
    assert requests(text)[-2]["route"] == "/api/v1/admin/search"


def test_a_failed_write_tells_the_place_and_the_reason_but_not_the_row(tmp_path):
    def fail(base):
        with sqlite3.connect(tmp_path / "pos.db") as c:
            c.execute("CREATE TRIGGER broken BEFORE INSERT ON staff BEGIN INSERT INTO gone VALUES (1); END")
        r = httpx.post(f"{base}/admin/staff", headers=OWNER, timeout=5,
                       json={"display_name": NAME, "roles": [{"role": "owner", "location_id": None}]})
        assert r.status_code == 500, r.text

    text = serve(tmp_path, also=fail)
    assert "Maasikas" not in text, text
    assert "OperationalError" in text and "no such table: main.gone" in text, text
    assert "auth.py" in text and "Exception in ASGI application" in text, text


def written(error: BaseException) -> str:
    """The line a handler nobody has prepared writes about this error."""
    out = []
    handler = logging.Handler()
    handler.emit = lambda record: out.append(handler.format(record))
    log = logging.getLogger("somebody.else")
    log.addHandler(handler)
    try:
        private_log.install()
        try:
            raise error
        except type(error):
            log.exception("round failed")
    finally:
        log.removeHandler(handler)
    return out[0]


def test_a_refused_row_is_not_repeated_by_the_database(app):
    """PostgreSQL answers a refused row with the whole row ("Failing row contains ...")."""
    with app.state.session_factory() as s, pytest.raises(DBAPIError) as e:
        s.execute(insert(Staff).values(id="x1", tenant_id="t-a", display_name=NAME, active=None))
    text = written(e.value)
    assert "Maasikas" not in text, text
    assert "IntegrityError" in text and "active" in text and "round failed" in text, text


class Guest(BaseModel):
    guests: int


def test_other_errors_keep_their_kind_place_and_cause():
    with pytest.raises(ValidationError) as e:
        Guest(guests=NAME)
    outer = RuntimeError(f"could not book {NAME}")
    outer.__cause__ = e.value
    text = written(outer)
    assert "Maasikas" not in text, text
    assert text.index("ValidationError") < text.index("direct cause") < text.index("RuntimeError")
    assert "test_log_private.py" in text
    assert "No space left on device" in written(OSError(28, "No space left on device", NAME))
    assert "Maasikas" not in written(OSError(28, "No space left on device", NAME))
    group = written(ExceptionGroup(NAME, [KeyError(NAME), TimeoutError()]))
    assert "KeyError" in group and "TimeoutError" in group and "Maasikas" not in group


def test_an_error_that_leads_back_to_itself_ends():
    a, b = ValueError("a"), KeyError("b")
    a.__cause__, b.__cause__ = b, a
    assert written(a).count("ValueError") == 1


def test_the_separate_worker_is_as_quiet(tmp_path):
    code = ("import logging, os\nfrom axar_pos import worker\n"
            "def broken(*a):\n"
            "    try: raise ValueError(os.environ['WHO'])\n"
            "    except ValueError: logging.getLogger('axar.worker').exception('round')\n"
            "worker.run_once = broken\nworker.main(['--once'])\n")
    p = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120,
                       env={"PATH": "", "AXAR_POS_DATABASE_URL": f"sqlite:///{tmp_path}/w.db", "WHO": NAME})
    assert p.returncode == 0, p.stderr
    assert "ValueError" in p.stderr and "Maasikas" not in p.stderr, p.stderr
