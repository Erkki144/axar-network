"""One look (owner 28.12: "viimistle ühtseks"): every colour and letter size on the till, in the office and on the
setup page comes from one short list. Before this there were 259 colours, most of them not tellable apart."""

from __future__ import annotations

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "axar_pos" / "static"
SHEETS = ["one/styles.css", "one/integration.css", "office/office.css"]
SIZES = {12, 13, 14, 16, 18, 22, 26, 30, 38, 50}      # px; 12 is the smallest anyone has to read at a till


def _css(name: str) -> str:
    return re.sub(r"/\*.*?\*/", "", (STATIC / name).read_text(encoding="utf-8"), flags=re.S)


def _palette() -> dict[str, str]:
    roots = [m for m in re.findall(r":root\{([^}]*)\}", _css(SHEETS[0])) if m.startswith("--")]
    assert len(roots) == 1
    return dict(re.findall(r"--([a-z-]+):(#[0-9a-f]{6})", roots[0]))


def test_every_colour_is_a_named_one_from_the_palette():
    named = _palette()
    assert len(named) <= 40 and len(set(named.values())) == len(named)
    for sheet in SHEETS:
        css = re.sub(r":root\{--[^}]*\}", "", _css(sheet))
        loose = re.findall(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})(?![0-9a-zA-Z_-])", css)      # 4 or 8 digits: a shadow
        assert not loose, (sheet, loose)
        unknown = {v for v in re.findall(r"var\(--([a-z-]+)\)", css)} - named.keys()
        assert not unknown, (sheet, unknown)


def test_every_letter_size_is_one_of_the_steps():
    for sheet in SHEETS:
        sizes = {float(v) for v in re.findall(r"font-size:\s*([\d.]+)px", _css(sheet))}
        assert sizes <= SIZES, (sheet, sizes - SIZES)
        assert not re.findall(r"font-size:\s*[\d.]+rem", _css(sheet)), sheet


def test_corners_are_rounded_in_a_few_ways_only():
    for sheet in SHEETS:
        radii = {int(v) for v in re.findall(r"border-radius:\s*(\d+)px\s*[;}]", _css(sheet))}
        assert radii <= {6, 8, 12, 16, 999}, (sheet, radii)      # small tag, small field, button and card, panel, pill


def test_the_faint_colour_is_never_used_for_words_people_read():
    """2,7:1 on white. „laoga sidumata“ in the recipes was written in it, where no contrast test looked."""
    for sheet in SHEETS:
        used = [sel.strip() for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", _css(sheet))
                if re.search(r"(?<![-\w])color:\s*var\(--faint\)", body)]
        assert [s for s in used if s != ".brand-name span"] == [], sheet          # the logo's second line, on dark


def test_nothing_moves_when_a_field_gets_the_cursor():
    """30.12: a bar that changed its place on focus slid away under the finger, and the press was lost."""
    for sheet in SHEETS:
        for rule, body in re.findall(r"([^{}]*:focus[^{}]*)\{([^{}]*)\}", _css(sheet)):
            moved = re.findall(r"(?:^|;)\s*(position|display|float|order|margin[\w-]*|padding[\w-]*|width|height|font-size)\s*:", body)
            assert not moved, (sheet, rule.strip(), moved)


def test_nothing_there_yet_is_not_shown_as_a_success():
    """Green means done or in order. „Ühtegi kassat pole“ is neither."""
    for f in sorted((STATIC / "office").glob("*.mjs")):
        src = f.read_text(encoding="utf-8")
        green = re.findall(r"stateBox\('ok', ['`]([^'`]*(?:veel (?:seotud|lisatud|imporditud)|pole veel|on vaja)[^'`]*)", src)
        assert not green, (f.name, green)
