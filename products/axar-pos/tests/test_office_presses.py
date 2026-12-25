"""F86: every office listener that sends something goes through ``press`` (office/once.mjs), new ones too."""

import re
from pathlib import Path

import axar_pos

OFFICE = Path(axar_pos.__file__).parent / "static" / "office"
LISTENER = re.compile(r"addEventListener\('(?:click|submit)',\s*(.*)")
WRITES = re.compile(r"^async\b|\bawait\b|\b(?:put|send|api|call)\(")


def test_no_listener_that_writes_is_attached_without_the_guard():
    files = {p.name: p.read_text(encoding="utf-8") for p in OFFICE.glob("*.mjs")}
    assert len(files) > 10
    bad = [f"{name}: {m[0][:90]}" for name, text in files.items() if name != "once.mjs"
           for m in LISTENER.finditer(text) if WRITES.search(m[1])]
    assert not bad, f"use press(node, type, work) from once.mjs: {bad}"
    helper = files["office.mjs"].split("function button(", 1)[1].split("\n  }", 1)[0]
    assert "press(b, 'click', onClick)" in helper and "addEventListener" not in helper
