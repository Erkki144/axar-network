"""The office in the window of a laptop: 1366×650, what a browser leaves of a 768 px screen (owner 29.12).

Every job of test_office_whole_job_ui.py is done there. When the last field is filled the button that saves stands in
the window, and when it is pressed the window says or shows what happened. Nobody has to look for either."""

from __future__ import annotations

import pytest
from playwright.sync_api import Error, expect

from test_office_whole_job_ui import JOBS, Work, auth_server  # noqa: F401  (fixture)

WINDOW = {"width": 1366, "height": 650}
PARTS = 4
INSIDE = """(e) => { const r = e.getBoundingClientRect(); const x = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  return { top: Math.round(r.top), bottom: Math.round(r.bottom), free: !!x && (e === x || e.contains(x)) }; }"""
# A form opened at the lower edge is brought up by the page itself, on the event after the press (static/office/app.mjs).
# The place of its button is asked after that event, not in the moment before it.
DRAWN = "() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(r, 0))))"
SEEN = """() => { const out = []; const w = document.createTreeWalker(document.querySelector('.office-main'), NodeFilter.SHOW_TEXT);
  while (w.nextNode()) { const t = w.currentNode.textContent.trim(); if (!t) continue; const g = document.createRange(); g.selectNode(w.currentNode);
    const r = g.getBoundingClientRect(); if (r.height && r.top >= 0 && r.bottom <= innerHeight && r.width > 1) out.push(t); }
  for (const e of document.querySelectorAll('.office-main input, .office-main select')) { const r = e.getBoundingClientRect(); if (r.height && r.top >= 0 && r.bottom <= innerHeight) out.push(`${e.id}=${e.value}`); }
  const said = document.querySelector('.office-said.shown'); if (said && getComputedStyle(said).opacity === '1') out.push(`said: ${said.textContent}`);
  return out; }"""


def test_the_menu_stays_when_the_page_is_scrolled(browser, auth_server):  # noqa: F811
    w = Work(browser, auth_server, "owner")
    w.p.set_viewport_size(WINDOW)
    w.visit()
    w.go("#office-tab-catalog")
    w.p.evaluate("scrollTo(0, 700)")
    w.p.wait_for_function("() => scrollY > 300")
    for one in (w.p.locator("#office-menu button:visible").first, w.p.locator("#office-menu button:visible").last):
        at = one.evaluate(INSIDE)
        assert at["top"] >= 0 and at["bottom"] <= WINDOW["height"] and at["free"], at
    w.p.evaluate("scrollTo(0, scrollY + document.querySelector('.grp-wrap').getBoundingClientRect().top + 80)")     # a little into the list
    w.p.wait_for_function("() => document.querySelector('.grp-wrap').getBoundingClientRect().top < -60")
    at = w.p.locator(".grp-tree .grp-node").first.evaluate(INSIDE)
    assert at["top"] >= 0 and at["bottom"] <= WINDOW["height"] and at["free"], at
    assert w.p.evaluate("document.documentElement.scrollWidth") <= WINDOW["width"]


@pytest.mark.parametrize("part", range(PARTS))
def test_every_change_is_saved_and_answered_inside_a_laptop_window(browser, auth_server, part):  # noqa: F811
    w, wrong = Work(browser, auth_server, "owner"), []
    w.p.set_viewport_size(WINDOW)
    w.p.set_default_timeout(8000)
    for job in JOBS[part::PARTS]:
        w.n += 1
        try:
            w.visit()
            w.hand = 0
            button = w._at(job(w))
            w.settle()
            expect(button).to_be_enabled()
            w.p.evaluate(DRAWN)
            at = button.evaluate(INSIDE)
            if w.hand and (at["top"] < 0 or at["bottom"] > WINDOW["height"] or not at["free"]):
                wrong.append(f"{job.__name__}: the button stands at {at['top']}–{at['bottom']}, covered: {not at['free']}")
            before = w.p.evaluate(SEEN)
            button.click()
            w.settle()
            new = [x for x in w.p.evaluate(SEEN) if x not in before]
            if not new:
                wrong.append(f"{job.__name__}: nothing in the window says that it was saved")
            print(job.__name__, at, new[:4])
        except (Error, AssertionError) as e:
            wrong.append(f"{job.__name__}: {str(e)[:200]}")
    assert not w.errors, w.errors
    assert not wrong, "\n".join(wrong)
