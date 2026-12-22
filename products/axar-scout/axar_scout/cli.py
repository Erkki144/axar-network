"""AXAR SCOUT command line — the same commands for every agent (Claude, Codex/AION, Gemini) and people.

    python -m axar_scout run --target targets/demo-app.json --base-url http://127.0.0.1:8000
    python -m axar_scout self-scan                 # starts AXAR ONE (demo) and maps till + office
    python -m axar_scout compare --target-run <dir> --axar-run <dir> [--axar-run <dir>]
    python -m axar_scout index                     # rebuild docs/discovery/scout/index.json

Exit code 1 when a flow failed, 2 when the target is refused. Nothing is merged, deployed or paid;
no model is called.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from importlib.metadata import version
from pathlib import Path

from . import compare as cmp
from . import store
from .explore import explore, launch, run_flows, sync_playwright
from .target import TargetError, load

HERE = Path(__file__).resolve().parents[1]
TARGETS = HERE / "targets"
POS = HERE.parent / "axar-pos"


def run_target(target_path: Path, base_url: str | None, store_dir: Path, crawl: bool = True,
               flows: bool = True, only: set[str] | None = None, keep: int | None = None) -> tuple[Path, dict]:
    t = load(target_path, base_url)
    rid = store.run_id()
    _, shots, aria = store.run_dirs(store_dir, t, rid)
    with sync_playwright() as p:
        b = launch(p)
        try:
            c = explore(b, t, shots, aria) if crawl else None
            fl = run_flows(b, t, shots, only) if flows else []
            versions = {"playwright": version("playwright"), "browser": b.version}
        finally:
            b.close()
    out = store.write_run(store_dir, t, rid, c, fl, versions)
    if keep:
        store.prune(store_dir, t.id, keep)
    return out, json.loads((out / "run.json").read_text(encoding="utf-8"))


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class PosDemo:
    """AXAR ONE on 127.0.0.1 with its own SQLite file and the demo seed (the e2e test setup)."""

    def __init__(self):
        import httpx
        self.tmp = tempfile.TemporaryDirectory(prefix="axar-scout-pos-")
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        env = {**os.environ, "AXAR_POS_DATABASE_URL": f"sqlite:///{Path(self.tmp.name) / 'scout.db'}",
               "AXAR_POS_DEMO_IDENTITY": "1", "AXAR_POS_SEED_DEMO": "1", "AXAR_POS_INPROCESS_WORKER": "1"}
        self.proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "axar_pos.main:app", "--host", "127.0.0.1",
                                      "--port", str(self.port), "--log-level", "warning"], cwd=POS, env=env)
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                if httpx.get(f"{self.base}/health", timeout=1).status_code == 200:
                    return
            except httpx.HTTPError:
                time.sleep(0.2)
        self.stop()
        raise RuntimeError("AXAR ONE did not start (pip install -r products/axar-pos/requirements.txt)")

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.tmp.cleanup()


def self_scan(store_dir: Path, keep: int | None) -> list[Path]:
    """Each target gets a fresh server, so flows start from the same demo state every time."""
    dirs = []
    for name in ("axar-one-till.json", "axar-one-office.json"):
        srv = PosDemo()
        try:
            d, run = run_target(TARGETS / name, srv.base, store_dir, keep=keep)
            dirs.append(d)
            print(_line(run))
        finally:
            srv.stop()
    return dirs


def _line(run: dict) -> str:
    t = run["totals"]
    return (f"{run['target']}: {t['screens']} screens, {t['menu_items']} menu items, {t['buttons']} buttons, "
            f"{t['fields']} fields; flows {t['flows_passed']}/{t['flows']} passed; "
            f"blocked {len(run['guards']['blocked'])} requests -> {run['run_id']}")


def write_comparison(store_dir: Path, target_run: Path, axar_runs: list[Path]) -> Path:
    c = cmp.compare(target_run, axar_runs)
    out = store_dir / "comparisons" / f"{c['target']['target']}--vs--axar-one"
    store.dump(out.with_suffix(".json"), c)
    out.with_suffix(".md").write_text(cmp.to_markdown(c), encoding="utf-8")
    store.rebuild_index(store_dir)
    return out.with_suffix(".md")


def latest(store_dir: Path, target_id: str) -> Path:
    runs = sorted(p for p in (store_dir / target_id).glob("*T*Z") if (p / "run.json").exists())
    if not runs:
        raise SystemExit(f"no SCOUT run for {target_id} in {store_dir}")
    return runs[-1]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="axar_scout", description=__doc__.splitlines()[0])
    ap.add_argument("--store", type=Path, default=store.DEFAULT_STORE)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="explore + flows for one target")
    r.add_argument("--target", type=Path, required=True)
    r.add_argument("--base-url")
    r.add_argument("--no-crawl", action="store_true")
    r.add_argument("--no-flows", action="store_true")
    r.add_argument("--flow", action="append")
    r.add_argument("--keep", type=int, help="keep only the newest N runs of this target")
    s = sub.add_parser("self-scan", help="map AXAR ONE (till + office) from a local demo server")
    s.add_argument("--keep", type=int, default=None)
    c = sub.add_parser("compare", help="gap and UX comparison with AXAR ONE")
    c.add_argument("--target-run", type=Path, help="run dir, or use --target-id for the latest run")
    c.add_argument("--target-id")
    c.add_argument("--axar-run", type=Path, action="append", help="default: latest axar-one-till and -office")
    sub.add_parser("index", help="rebuild index.json")
    a = ap.parse_args(argv)

    try:
        if a.cmd == "run":
            d, run = run_target(a.target, a.base_url, a.store, not a.no_crawl, not a.no_flows,
                                set(a.flow) if a.flow else None, a.keep)
            print(_line(run))
            print(d)
            return 1 if run["totals"]["flows_failed"] else 0
        if a.cmd == "self-scan":
            dirs = self_scan(a.store, a.keep)
            failed = sum(json.loads((d / "run.json").read_text(encoding="utf-8"))["totals"]["flows_failed"] for d in dirs)
            return 1 if failed else 0
        if a.cmd == "compare":
            tr = a.target_run or latest(a.store, a.target_id)
            ar = a.axar_run or [latest(a.store, "axar-one-till"), latest(a.store, "axar-one-office")]
            md = write_comparison(a.store, tr, ar)
            print(json.dumps(json.loads(md.with_suffix(".json").read_text(encoding="utf-8"))["summary"]))
            print(md)
            return 0
        if a.cmd == "index":
            print(len(store.rebuild_index(a.store)), "runs")
            return 0
    except TargetError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
