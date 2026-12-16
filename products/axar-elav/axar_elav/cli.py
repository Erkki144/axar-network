"""AXAR ELAV command line. Only free brains are wired in here (the mock model); paid models need the owner's
approval and a budget (root AGENTS.md)."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .being import open_being
from .budget import Budget
from .models import MockModel, Router

DEMO_GOAL = "kirjuta tervitus ja loe see üle"
DEMO_SCRIPT = {
    DEMO_GOAL: [
        {"kind": "act", "capability": "fs.write", "args": {"path": "tervitus.txt", "content": "Tere, omanik!"},
         "explanation": "kirjutan tervituse faili"},
        {"kind": "act", "capability": "fs.read", "args": {"path": "tervitus.txt"},
         "explanation": "loen üle, et sisu on õige"},
    ]
}


def _home(arg: str | None) -> Path:
    return Path(arg or os.environ.get("AXAR_ELAV_HOME") or Path.home() / ".axar-elav")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="axar_elav", description="AXAR ELAV: püsiv AI-olend arvutis")
    ap.add_argument("--home", help="olendi kodu (vaikimisi ~/.axar-elav või AXAR_ELAV_HOME)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("demo", help="näidis: mõtleb korra, teine kord kordab töövoogu ilma mudelita")
    sub.add_parser("status", help="kavatsused, ootel toimingud, töövood")
    sub.add_parser("log", help="mida olend tegi ja miks (inimkeeles)")
    sub.add_parser("stop", help="peatamislüliti sisse")
    sub.add_parser("resume", help="peatamislüliti välja")
    rw = sub.add_parser("rewind", help="võta viimased toimingud tagasi")
    rw.add_argument("n", nargs="?", type=int, default=1)
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")   # Estonian output is the same bytes on Windows and Linux

    home = _home(a.home)
    model = MockModel(DEMO_SCRIPT)
    being = open_being(home, Router([model], Budget(limit_cents=0)))
    try:
        if a.cmd == "demo":
            for round_ in (1, 2):
                out = being.run(being.want(DEMO_GOAL))
                print(f"kord {round_}: {out.status} — {out.note} (mudelikutseid: {out.model_calls}, "
                      f"töövoog: {'jah' if out.replayed else 'ei'})")
            return 0
        if a.cmd == "status":
            m = being.memory
            print(f"peatatud: {'jah' if being.conscience.stopped else 'ei'}")
            for r in m.intents():
                print(f"kavatsus {r['id']}: {r['status']} — {r['goal']} {r['note']}".rstrip())
            for p in m.pending():
                print(f"ootel {p['id']}: {p['capability']} {p['args']} — {p['reason']}")
            for w in m.workflows():
                print(f"töövoog: {w['goal']} (kasutatud {w['uses']} korda)")
            return 0
        if a.cmd == "log":
            print("\n".join(being.explain()))
            return 0
        if a.cmd == "stop":
            being.conscience.stop()
            print("peatatud")
            return 0
        if a.cmd == "resume":
            being.conscience.resume()
            print("jätkab")
            return 0
        if a.cmd == "rewind":
            print(f"tagasi võetud: {being.rewind(a.n)}")
            return 0
    finally:
        being.memory.close()
    return 2


if __name__ == "__main__":
    sys.exit(main())
