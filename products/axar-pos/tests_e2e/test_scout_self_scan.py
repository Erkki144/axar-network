"""AXAR SCOUT on AXAR ONE itself, as part of the browser suite.

SCOUT presses every menu and tab of the till and the office on a fresh demo server, inventories each
screen and runs the measured user journeys from products/axar-scout/targets/axar-one-*.json. A new
screen that throws, answers HTTP >= 400 or drops a module from the menus fails here. The committed
functionality map in docs/discovery/scout/ is produced by the same targets
(``python -m axar_scout self-scan``).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCOUT = Path(__file__).resolve().parents[2] / "axar-scout"
sys.path.insert(0, str(SCOUT))

from axar_scout import store  # noqa: E402
from axar_scout.explore import explore, run_flows  # noqa: E402
from axar_scout.target import load  # noqa: E402
from conftest import Server  # noqa: E402

TILL_MENU = ["Kiirmüük", "Lauad", "Köök", "Väljastus", "Tehingud ja vahetus"]
OFFICE_TABS = ["Ülevaade", "AI-assistent", "Müügiaruanded", "Müügiarved", "Avatud arved", "Ülekandearved ja laekumised", "Kassavahetused", "Raamatupidaja kuu", "Müügikaod",
               "Sündmused ja kalkulatsioonid", "Tooted ja hinnad", "Komplektid", "Soodustused", "Toorainekulu ja müügikate", "Kassamenüü", "Hinnasildid", "Töötajad",
               "Meeskond ja graafikud", "Tööaeg ja töötasu", "Müügikohad ja kassad", "Saaliplaan ja lauad", "Köögid", "Seadmed",
               "Kassaseaded", "Registrite kontroll", "Sünkroonimise erandid"]
STOCK_TABS = ["Retseptid", "Allergeenid", "Laoseis", "Inventuur", "Ostuarved", "Tootmine", "Liikumised", "Mahakandmine", "Kaubad", "Laod"]
# What stands in the menu before anything is opened: two views, six groups that open, and the catering.
MENU = ["Ülevaade", "AI-assistent", "Müük ja finantsid", "Catering", "Tooted ja retseptid", "Ladu", "Personal", "Müügikohad ja seadmed",
        "Süsteem ja seadistused"]


@pytest.fixture
def demo(tmp_path):
    srv = Server(tmp_path, {"AXAR_POS_INPROCESS_WORKER": "1"})
    yield srv
    srv.stop()


@pytest.fixture(scope="module")
def scanned(browser, tmp_path_factory):
    """One exploration per target for the whole module: exploring writes nothing (asserted below), so the
    two tests that read a scan share it. Exploring the office twice cost 3-4 min of a CI job capped at 25."""
    tmp = tmp_path_factory.mktemp("scout")
    srv = Server(tmp, {"AXAR_POS_INPROCESS_WORKER": "1"})
    done: dict[str, dict] = {}

    def get(name):
        if name not in done:
            t = load(SCOUT / "targets" / f"{name}.json", srv.base)
            done[name] = explore(browser, t, tmp / name, None)
        return done[name]

    yield get
    srv.stop()


def test_till_every_menu_screen_opens_without_errors(scanned):
    m = scanned("axar-one-till")
    first = m["states"][0]
    assert [n["name"] for n in first["nav"]] == TILL_MENU
    assert {s["clicks"][-1] for s in m["states"] if s["clicks"]} == set(TILL_MENU[1:])
    assert m["page_errors"] == [], m["page_errors"]
    assert m["blocked_requests"] == []          # exploring the till writes nothing
    assert any(b["name"].startswith("Lisa ostukorvi: Kohv") for b in first["buttons"])


def test_office_every_area_and_tab_opens_without_errors(scanned):
    m = scanned("axar-one-office")
    assert [n["name"] for n in m["states"][0]["nav"] if n["tag"] == "button"] == MENU
    # Every view is found by opening its group and pressing its name, as a person does.
    reached = {" > ".join(s["clicks"]) for s in m["states"]}
    last = {s["clicks"][-1] for s in m["states"] if s["clicks"]}
    named = {"Sündmused ja kalkulatsioonid": "Catering"}
    assert {named.get(v, v) for v in OFFICE_TABS[1:] + STOCK_TABS} <= last, sorted(last)
    assert {"Ladu > Laoseis", "Tooted ja retseptid > Retseptid", "Müük ja finantsid > Müügiaruanded"} <= reached
    assert not m["truncated"] and not m["stopped_by_time"], m["seconds"]
    assert m["root_navigation_revisits_pruned"] > 0
    # PEOPLE: one question per view, and each view is reached with one press
    assert {f"Personal > Tööaeg ja töötasu > {v}" for v in ("Tööaeg", "Palk ja lepingud", "Päevatulemus", "Kulud", "Seadistused")} <= reached, \
        sorted(r for r in reached if r.startswith("Personal"))
    assert m["page_errors"] == [], m["page_errors"]
    assert m["blocked_requests"] == []


@pytest.mark.parametrize("name", ["axar-one-till", "axar-one-office"])
def test_measured_user_journeys_pass(browser, demo, tmp_path, name):
    t = load(SCOUT / "targets" / f"{name}.json", demo.base)
    flows = run_flows(browser, t, tmp_path)
    assert [f["id"] for f in flows if not f["ok"]] == [], [s for f in flows for s in f["steps"] if not s["ok"]]
    assert all(f["interactions"] >= 1 for f in flows)


@pytest.mark.parametrize("name", ["axar-one-till", "axar-one-office"])
def test_scout_names_every_screen_from_the_existing_ui(scanned, name):
    """SCOUT adapts to AXAR ONE, not the other way round (owner 08.12): every screen is identified by what the
    UI already exposes (selected menu item / tab via aria-current or aria-selected) — no heading or button is
    added for testing, and two different screens never get the same name."""
    m = scanned(name)
    assert m["blocked_requests"] == []          # nothing was written, so sharing the scan is sound
    names = [store.screen_title(s) for s in m["states"]]
    assert all(names) and len(set(names)) == len(names), names
    for s in m["states"]:
        if s["clicks"]:
            assert s["clicks"][-1] in store.screen_title(s), (s["clicks"], store.screen_title(s))
