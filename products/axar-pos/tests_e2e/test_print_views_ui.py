"""Every view of the office and the stock on paper (owner 29.12)."""
from test_office_whole_job_ui import Work, auth_server  # noqa: F401
from test_print_ui import on_paper

SEEN = """() => { const on = (x) => x.checkVisibility();
  const doing = [...document.querySelectorAll('.primary-btn, .secondary-btn:not(.floor-chip), .category-btn, input[type=search], input[type=file]')].filter(on);
  const wide = [...document.querySelectorAll('.office-main table')].filter((t) => on(t) && t.getBoundingClientRect().right > document.documentElement.clientWidth + 2);
  return { head: document.querySelector('.print-head')?.innerText || '', buttons: doing.map((x) => x.id || x.textContent),
    names: [...document.querySelectorAll('.office-main tbody td:first-child, .office-main .inv-offer')].filter((x) => on(x)).map((x) => x.innerText.trim()).filter(Boolean),
    wide: wide.map((t) => t.className) }; }"""


def test_every_view_prints_as_a_sheet_that_says_what_it_is(browser, auth_server):  # noqa: F811
    w = Work(browser, auth_server, "owner")
    p = w.p
    p.set_viewport_size({"width": 1366, "height": 768})
    w.visit()
    bad, views = [], 0
    for _once in (1,):
        keys = p.evaluate("""[...document.querySelectorAll('#office-menu [id^=office-tab-], #office-menu [data-tab]')]
            .map((b) => [b.id ? '#' + b.id : `[data-tab="${b.dataset.tab}"]`, b.querySelector('strong').textContent])""")
        for key, name in keys:
            p.click(key)
            p.wait_for_timeout(500)
            shown = p.evaluate("[...document.querySelectorAll('.office-main .cat-open')].filter((x) => x.checkVisibility()).map((x) => x.innerText.trim())")
            out = on_paper(p, SEEN)
            views += 1
            if p.locator(".office-main .paper").count():                 # the view is a sheet itself: it prints alone, without a head
                if name != "Hinnasildid" or out["head"] or out["buttons"]:
                    bad.append((name, "not a sheet alone", out["head"], out["buttons"][:5]))
                continue
            if name not in out["head"] or "Prinditud" not in out["head"]:
                bad.append((name, "head", out["head"]))
            if out["buttons"] or out["wide"]:
                bad.append((name, out["buttons"][:5], out["wide"]))
            if any(not any(x in n for n in out["names"]) for x in shown):
                bad.append((name, "names are missing", shown[:3]))
    assert views > 25 and not bad, bad
    assert p.locator(".print-head").count() == 0 and p.locator(".print-skip").count() == 0
