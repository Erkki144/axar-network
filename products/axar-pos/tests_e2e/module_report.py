"""Browser test coverage of AXAR ONE by business module (counts tests from the source, no browser).

    python tests_e2e/module_report.py            # Markdown table
    python tests_e2e/module_report.py --json
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def report() -> dict:
    m = json.loads((HERE / "modules.json").read_text(encoding="utf-8"))
    out = {k: {"title": v, "files": [], "tests": 0} for k, v in m["modules"].items()}
    for f, mods in m["files"].items():
        src = (HERE / f).read_text(encoding="utf-8")
        n = len(re.findall(r"^def test_", src, re.M))
        for x in mods:
            out[x]["files"].append(f)
            out[x]["tests"] += n
    return out


if __name__ == "__main__":
    r = report()
    if "--json" in sys.argv:
        print(json.dumps(r, ensure_ascii=False, indent=1))
    else:
        print("| moodul | brauseriteste* | failid |\n|---|---|---|")
        for k, v in r.items():
            print(f"| {v['title'].split(':')[0]} (`{k}`) | {v['tests']} | {', '.join(f.removesuffix('.py') for f in v['files'])} |")
        print("\n*test_-funktsioone failides (parametriseeritud testid jooksevad mitu korda; üks fail võib katta mitu moodulit).")
