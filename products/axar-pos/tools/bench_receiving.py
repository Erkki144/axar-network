"""Load check for receiving matching (PRODUCT CORE slice 1). Not part of the test suite.

    python tools/bench_receiving.py [--items 100000] [--runs 30] [--db sqlite|<postgres url>]

Seeds one tenant with N synthetic stock items (words x sizes x fat %), packs with supplier codes
and 1 000 confirmed supplier names, then times ``match_lines`` for documents of 10 / 100 / 1000
lines that mix exact codes, learned names, typos, other word order and unknown text.
Prints p50 / p95 / p99 per document size and per line, plus the outcome mix (so a "fast" run
that matched nothing is visible). Synthetic data only - no customer data.
"""

from __future__ import annotations

import argparse
import random
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import insert  # noqa: E402

from axar_pos import receiving  # noqa: E402
from axar_pos.db import init_db, make_engine  # noqa: E402
from axar_pos.models import Item, ItemPack, Supplier, SupplierItemName, Tenant  # noqa: E402

WORDS = ["kartul", "porgand", "sibul", "piim", "koor", "juust", "või", "jahu", "suhkur", "sool", "kana", "sealiha",
         "veis", "lõhe", "riis", "pasta", "tomat", "kurk", "õun", "pirn", "mahl", "vesi", "kohv", "tee", "muna",
         "hapukoor", "kodujuust", "jogurt", "leib", "sai", "kaneel", "pipar", "küüslauk", "seened", "oliiviõli"]
FORMS = ["", "pestud", "riivitud", "viilutatud", "külmutatud", "kuubik", "mahe", "lahtine", "suitsu", "värske"]
SIZES = ["1 kg", "2,5 kg", "5 kg", "10 kg", "25 kg", "500 g", "1 l", "0,5 l", "33 cl", "6x1 l", "12 tk"]
FATS = ["", "", "", "2,5%", "3,5%", "1,5%", "20%", "35%"]


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))]


def typo(s: str, rnd: random.Random) -> str:
    if len(s) < 4:
        return s
    i = rnd.randrange(1, len(s) - 2)
    return s[:i] + s[i + 1] + s[i] + s[i + 2:]


def seed(sf, n: int, rnd: random.Random):
    now = datetime(2026, 12, 18, tzinfo=timezone.utc)
    names = []
    seen = set()
    while len(names) < n:
        nm = " ".join(x for x in (rnd.choice(WORDS), rnd.choice(FORMS), rnd.choice(FATS), rnd.choice(SIZES),
                                  f"#{rnd.randrange(100000)}" if rnd.random() < 0.6 else "") if x)
        if nm not in seen:
            seen.add(nm)
            names.append(nm)
    with sf() as s:
        s.add(Tenant(id="bench", name="Bench"))
        s.flush()
        s.add(Supplier(id=1, tenant_id="bench", code="S1", name="Tarnija"))
        s.flush()
        s.execute(insert(Item), [{"id": i + 1, "tenant_id": "bench", "sku": f"I{i}", "name": nm, "kind": "ingredient",
                                  "uom": "kg", "active": True} for i, nm in enumerate(names)])
        s.execute(insert(ItemPack), [{"id": i + 1, "tenant_id": "bench", "item_id": i + 1, "name": "Kast",
                                      "qty_micro": 1_000_000, "barcode": None, "supplier_id": 1,
                                      "supplier_sku": f"C{i}", "active": True, "created_by": "bench",
                                      "created_at": now} for i in range(0, n, 10)])
        s.execute(insert(SupplierItemName), [{"tenant_id": "bench", "supplier_id": 1,
                                              "name_key": receiving.name_key(names[i].upper()),
                                              "name": names[i].upper(), "item_id": i + 1, "pack_id": None,
                                              "confirmed_by": "bench", "confirmed_at": now}
                                             for i in range(5, min(n, 10_005), 10)])
        s.commit()
    return names


def make_doc(names, size, rnd):
    lines = []
    for _ in range(size):
        r = rnd.random()
        i = rnd.randrange(len(names))
        if r < 0.25:
            i -= i % 10
            lines.append({"code": f"C{i}", "name": names[i], "_want": i + 1})     # known code
        elif r < 0.45:
            i = min(5 + (i // 10) * 10, 10_000) if i < 10_000 else 5
            lines.append({"name": names[i].upper(), "_want": i + 1})                # learned name
        elif r < 0.75:
            lines.append({"name": typo(names[i], rnd), "_want": i + 1, "_kind": "typo"})
        elif r < 0.9:
            lines.append({"name": " ".join(reversed(names[i].split())), "_want": i + 1, "_kind": "order"})
        else:
            lines.append({"name": f"tundmatu kaup {rnd.randrange(10**6)}"})        # unknown
    return lines


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--items", type=int, default=100_000)
    ap.add_argument("--runs", type=int, default=30)
    ap.add_argument("--db", default="sqlite")
    a = ap.parse_args()
    import tempfile
    url = f"sqlite+pysqlite:///{tempfile.mkdtemp()}/bench.db" if a.db == "sqlite" else a.db
    sf = init_db(make_engine(url))
    rnd = random.Random(20261218)
    t0 = time.perf_counter()
    names = seed(sf, a.items, rnd)
    print(f"seeded {a.items} items in {time.perf_counter() - t0:.1f} s")
    for size in (10, 100, 1000):
        runs = a.runs if size < 1000 else max(5, a.runs // 3)
        times, mix, wrong = [], {}, 0
        fuzzy = {"typo": [0, 0, 0], "order": [0, 0, 0]}  # [lines, true item first, true item in top 3]
        for _ in range(runs):
            lines = make_doc(names, size, rnd)
            with sf() as s:
                t = time.perf_counter()
                out = receiving.match_lines(s, "bench", 1, [{k: v for k, v in x.items() if not k.startswith("_")}
                                                            for x in lines])
                times.append(time.perf_counter() - t)
            for x, r in zip(lines, out):
                mix[r["status"]] = mix.get(r["status"], 0) + 1
                if r["status"] == "matched" and r["item_id"] != x.get("_want"):
                    if x.get("_kind"):  # the typo spelled another item's CONFIRMED name exactly ("veis"->"vesi")
                        mix["typo_is_another_known_name"] = mix.get("typo_is_another_known_name", 0) + 1
                    else:
                        wrong += 1      # a known code/name pointing at the wrong item: must be 0
                if x.get("_kind"):
                    ids = [c["item_id"] for c in r["candidates"]]
                    f = fuzzy[x["_kind"]]
                    f[0] += 1
                    f[1] += bool(ids) and ids[0] == x["_want"]
                    f[2] += x["_want"] in ids
        per_line = [t / size * 1000 for t in times]
        print(f"{size:>5} lines x {runs:>2}: doc p50 {pct(times, 50):.3f} s  p95 {pct(times, 95):.3f} s  "
              f"p99 {pct(times, 99):.3f} s | per line p50 {statistics.median(per_line):.2f} ms | "
              f"mix {dict(sorted(mix.items()))} | wrong matched {wrong} | "
              + " ".join(f"{k}: top1 {v[1]}/{v[0]} top3 {v[2]}/{v[0]}" for k, v in fuzzy.items()))


if __name__ == "__main__":
    main()
