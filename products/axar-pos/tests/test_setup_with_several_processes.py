"""F81: a server may run as several processes, and any of them may answer the next request.

The code one of them prints must open the setup at all of them, and once the company exists
none of them may still send people to the setup page."""

import re

from fastapi.testclient import TestClient
from test_auth import TEST_KEY
from test_first_run_setup import BODY

from axar_pos.api import create_app
from axar_pos.config import Settings

OTHER_KEY = "BwcHBwcHBwcHBwcHBwcHBwcHBwcHBwcHBwcHBwcHBwc="


def _process(clock, urls, capsys, **kw):
    app = create_app(Settings(database_url=urls[0], admin_database_url=urls[1], clock=clock,
                              **{"secret_key": TEST_KEY, **kw}))
    m = re.search(r"setup code (\S+)", capsys.readouterr().out)
    return TestClient(app), m and m[1]


def test_the_printed_code_opens_the_setup_at_every_process(clock, database_urls, capsys):
    a, code_a = _process(clock, database_urls, capsys)
    b, code_b = _process(clock, database_urls, capsys)
    assert code_a == code_b and re.fullmatch(r"[0-9A-F]{8}", code_a)
    assert b.post("/api/v1/setup", json={**BODY, "setup_code": code_a}).status_code == 201
    late = a.post("/api/v1/setup", json={**BODY, "setup_code": code_a, "company_name": "Teine"})
    assert (late.status_code, late.json()["error"]) == (409, "setup_closed")


def test_after_the_setup_every_process_opens_the_till(clock, database_urls, capsys):
    a, code = _process(clock, database_urls, capsys)
    b, _ = _process(clock, database_urls, capsys)
    assert a.get("/", follow_redirects=False).headers["location"] == "/setup/"
    assert b.post("/api/v1/setup", json={**BODY, "setup_code": code}).status_code == 201
    for c in (a, b):
        assert c.get("/", follow_redirects=False).headers["location"] == "/one/"
        assert c.get("/api/v1/setup").json()["needed"] is False


def test_another_installation_has_another_code_and_a_chosen_code_wins(clock, database_urls, capsys):
    _, mine = _process(clock, database_urls, capsys)
    _, other = _process(clock, database_urls, capsys, secret_key=OTHER_KEY)
    _, chosen = _process(clock, database_urls, capsys, setup_code="VALITUD-1")
    assert mine != other and chosen == "VALITUD-1"
    assert mine.lower() not in TEST_KEY.lower()
