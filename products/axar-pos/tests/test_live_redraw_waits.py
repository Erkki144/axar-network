"""F69: the live stock screens wait for a press to end before they touch the page.
The behaviour itself is proved in tests_e2e/test_live_redraw_press_ui.py."""

import re
from pathlib import Path

SOURCE = (Path(__file__).resolve().parents[1] / "axar_pos/static/office/inventory.mjs").read_text(encoding="utf-8")


def body_of(name: str) -> str:
    m = re.search(rf"\n  async function {name}\(.*?\n  }}\n", SOURCE, re.S)
    assert m, f"{name} is gone: point this test at the function that draws now"
    return m.group(0)


def test_every_live_stock_redraw_waits_for_the_press_to_end():
    drawn_live = set(re.findall(r"\b(render\w+)\(body\)", body_of("refresh")))
    assert drawn_live == {"renderCard", "renderStock", "renderOrder"}
    assert "if (st.order === 'levels') return;" in body_of("refresh")          # a form is never redrawn under the person
    for name in drawn_live:
        code = body_of(name)
        wait = code.index("await pressOver();\n    if (gen !== stockGen) return;")   # then: still the newest?
        assert "await" not in code[wait + len("await"):], f"{name} waits for something else after the press"
        first_change = min(code.index(x) for x in ("replaceChildren(", ".remove()", ".append(") if x in code)
        assert wait < first_change, f"{name} changes the page before the press is over"


TILL = (Path(__file__).resolve().parents[1] / "axar_pos/static/one/app.mjs").read_text(encoding="utf-8")


def test_the_till_draws_its_lists_only_when_nothing_is_pressed():
    """F75, tests_e2e/test_till_press_ui.py. A list is drawn directly only where its view is being built
    (or by the button that filters it); everything that answers a server or an event goes through the wait."""
    allowed = {"renderBasket": 2, "renderTableGrid": 1, "renderTicketGrid": 2}
    wrapped = {"renderBasket": "drawBasket", "renderTableGrid": "drawTables", "renderTicketGrid": "drawTickets"}
    for name, wrap in wrapped.items():
        assert f"const {wrap} = () => whenReleased({name});" in TILL
        direct = len(re.findall(rf"(?<!function )\b{name}\(\)", TILL))
        assert direct == allowed[name], f"{name}() is called directly {direct} times: use {wrap}()"
        assert f"{wrap}" in TILL.replace(f"const {wrap} =", ""), f"{wrap} is not used"
    assert "whenReleased(redrawMenu)" in TILL and "redrawMenu();" not in TILL


def test_a_late_stocktake_answer_is_dropped_before_the_page_changes():
    """F85, tests_e2e/test_stocktake_pending_ui.py."""
    code = body_of("renderCount")
    check = code.index("if (gen !== countGen || st.count !== opened) return;")
    assert code.index("await api(") < check < code.index("body.replaceChildren(")
    assert code[:check].count("await") == 1


def test_every_live_channel_rereads_the_screen_when_it_opens():
    """F91: a screen is read first and its live channel opens after it. What is booked in between comes to
    neither, so each program with a live channel must answer its „hello“ with a new read."""
    static = Path(__file__).resolve().parents[1] / "axar_pos" / "static"
    programs = [p for p in static.rglob("*.mjs") if "/events/stream" in p.read_text(encoding="utf-8")]
    assert sorted(p.parent.name for p in programs) == ["office", "one"]
    for p in programs:
        text = p.read_text(encoding="utf-8")
        assert re.search(r"type === 'hello'[^\n]*(?:refresh\(\)|\{\n(?:[^\n}]*\n){1,3}[^\n]*pending\.add\('snapshot'\))", text), p
