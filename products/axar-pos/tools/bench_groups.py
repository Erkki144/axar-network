"""Load check for the stock item register (PRODUCT CORE G1). Not part of the test suite.

    python tools/bench_groups.py [--items 100000] [--runs 30] [--db sqlite|<postgres url>]

Seeds one tenant with N synthetic items in a 3-level tree (10 x 10 x 3 = 300 groups) and times the
register's own queries: the tree with counts, a top-level subtree listing (~10 % of items), a leaf
listing, a name search and a 500-item move preview + move. Prints p50 / p95 / p99 in ms and the row
counts (so a "fast" query that returned nothing is visible). Synthetic data only.
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, insert, select  # noqa: E402

from axar_pos import item_groups  # noqa: E402
from axar_pos.db import init_db, make_engine  # noqa: E402
from axar_pos.models import Item, ItemGroup, Tenant  # noqa: E402

WORDS = ["kartul", "porgand", "sibul", "piim", "koor", "juust", "jahu", "suhkur", "sool", "kana", "riis", "tomat"]


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))]


def seed(sf, n: int, rnd: random.Random) -> tuple[list[int], list[int]]:
    with sf() as s:
        s.add(Tenant(id="bench", name="Bench"))
        s.flush()
        rows, gid, tops, leaves = [], 0, [], []
        for a in range(10):
            gid += 1
            top = gid
            tops.append(top)
            rows.append({"id": top, "tenant_id": "bench", "parent_id": None, "name": f"R{a}", "sort": 0, "active": True})
            for b in range(10):
                gid += 1
                mid = gid
                rows.append({"id": mid, "tenant_id": "bench", "parent_id": top, "name": f"R{a}.{b}", "sort": 0,
                             "active": True})
                for c in range(3):
                    gid += 1
                    leaves.append(gid)
                    rows.append({"id": gid, "tenant_id": "bench", "parent_id": mid, "name": f"R{a}.{b}.{c}",
                                 "sort": 0, "active": True})
        s.execute(insert(ItemGroup), rows)
        s.execute(insert(Item), [{"id": i + 1, "tenant_id": "bench", "sku": f"I{i}",
                                  "name": f"{rnd.choice(WORDS)} {i}", "kind": "ingredient", "uom": "kg",
                                  "active": True, "group_id": rnd.choice(leaves) if rnd.random() < 0.95 else None}
                                 for i in range(n)])
        s.commit()
    return tops, leaves


def items_in(s, ids):
    return s.scalar(select(func.count(Item.id)).where(Item.tenant_id == "bench", Item.group_id.in_(ids)))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--items", type=int, default=100_000)
    ap.add_argument("--runs", type=int, default=30)
    ap.add_argument("--db", default="sqlite")
    a = ap.parse_args()
    url = "sqlite+pysqlite:///:memory:" if a.db == "sqlite" else a.db
    sf = init_db(make_engine(url))
    rnd = random.Random(18_12)
    tops, leaves = seed(sf, a.items, rnd)
    cases = {
        "tree with counts": lambda s: len(item_groups.list_groups(s, "bench")),
        "top-level subtree list": lambda s: items_in(s, item_groups.subtree(s, "bench", rnd.choice(tops))),
        "leaf list": lambda s: items_in(s, [rnd.choice(leaves)]),
        "name search": lambda s: s.scalar(select(func.count(Item.id)).where(
            Item.tenant_id == "bench", func.lower(Item.name).like(f"%{rnd.choice(WORDS)} 1%"))),
        "move preview 500": lambda s: len(item_groups.move_items(
            s, "bench", rnd.sample(range(1, a.items + 1), 500), rnd.choice(leaves), preview=True)),
    }
    print(f"items={a.items} groups={10 + 100 + 300} db={'sqlite' if a.db == 'sqlite' else 'postgresql'}")
    for name, fn in cases.items():
        times, rows = [], 0
        for _ in range(a.runs):
            with sf() as s:
                t0 = time.perf_counter()
                rows = fn(s)
                times.append((time.perf_counter() - t0) * 1000)
                s.rollback()
        print(f"{name:24s} p50 {pct(times, 50):7.1f} ms  p95 {pct(times, 95):7.1f} ms  p99 {pct(times, 99):7.1f} ms"
              f"  rows {rows}")


if __name__ == "__main__":
    main()
