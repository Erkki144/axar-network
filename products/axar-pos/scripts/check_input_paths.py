"""Every write path of the server was exercised with success by at least one test of the whole suite.

``tests/conftest.py`` checks it on a full run. CI runs the suite in parts, and one part cannot know what the others
called, so each part writes what it saw (``AXAR_INPUT_COVERAGE_REPORT``) and this adds them up."""

import json
import sys
from pathlib import Path


def never(reports) -> list[tuple[str, str]]:
    writes, called = (set().union(*({tuple(x) for x in r[k]} for r in reports)) for k in ("writes", "called"))
    if not reports or any(not r["writes"] or not r["called"] for r in reports):
        raise SystemExit("a part saw no write path at all: its report proves nothing")
    return sorted(writes - called)


if __name__ == "__main__":
    missing = never([json.loads(Path(p).read_text(encoding="utf-8")) for p in sys.argv[1:]])
    if missing:
        raise SystemExit(f"INPUT PATHS NEVER EXERCISED WITH SUCCESS ({len(missing)}): " + ", ".join(" ".join(x) for x in missing))
    print("Every write path was exercised with success")
