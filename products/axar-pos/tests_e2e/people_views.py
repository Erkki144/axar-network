"""The owner's PEOPLE page as a person uses it: choose the view, open the form, fill it."""
from playwright.sync_api import expect

HOME = {"portal": "pay", "contracts": "pay", "close": "result", "shared": "cost", "clock": "work"}


def go(page, section):
    """Open the view of a section; a section inside a view also has its own button there."""
    view = HOME.get(section, section)
    page.click("#people-nav-" + view)
    expect(page.locator("#people-nav-" + view)).to_have_attribute("aria-current", "page")
    expect(page.locator("#people-section-" + view)).to_be_visible()
    if section != view and section != "clock":
        page.click("#people-nav-" + section)


def form(page, name):
    """Open a form that waits closed: term, terms, exp, rec, shared."""
    summary = page.locator("#people-open-" + name)
    expect(summary).to_be_visible()
    if not summary.evaluate("s => s.parentElement.open"):
        summary.click()


def on_day(page, day):
    page.fill("#people-date", day)
    page.locator("#people-date").dispatch_event("change")
    expect(page.locator("#people-date")).to_have_value(day)


def add_time(page, *, staff=None, place, job, day=None, start, end, approve=True):
    """The actual working time typed by hand, in the time view."""
    page.click("#people-time-add")
    if staff:
        page.select_option("#people-work-staff", staff)
    page.select_option("#people-work-place", str(place))
    page.fill("#people-work-job", job)
    if page.locator("#people-work-job-create").is_visible():
        page.click("#people-work-job-create")
        expect(page.locator("#people-work-job-create")).to_be_hidden()
    if day:
        page.fill("#people-work-date", day)
    page.fill("#people-work-start", start)
    page.fill("#people-work-end", end)
    page.click("#people-work-publish" if approve else "#people-work-save")
    expect(page.locator("#people-panel")).to_have_count(0)
