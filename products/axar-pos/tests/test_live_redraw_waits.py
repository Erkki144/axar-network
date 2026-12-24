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
    assert drawn_live == {"renderCard", "renderStock"}
    for name in drawn_live:
        code = body_of(name)
        wait = code.index("await pressOver();\n    if (gen !== stockGen) return;")   # then: still the newest?
        assert "await" not in code[wait + len("await"):], f"{name} waits for something else after the press"
        first_change = min(code.index(x) for x in ("replaceChildren(", ".remove()", ".append(") if x in code)
        assert wait < first_change, f"{name} changes the page before the press is over"
