"""Mutation check for S1 write-off and stocktake (#60 S1). Every mutant must make the S1 tests
fail. Run from products/axar-pos: python tools/mutate_stocktake.py  (set AXAR_TEST_PG for PG;
the two race mutants of the original agent run are not here: SQLite serialises writers)."""
import os
import pathlib
import subprocess
import sys

F = pathlib.Path("axar_pos/inventory.py")
TESTS = ["tests/test_stocktake.py", "tests/test_stocktake_auth.py"]
MUTANTS = {
    "S01 any write-off reason accepted": ("    if reason not in WRITE_OFF_REASONS:", "    if False:"),
    "S02 'other' without a note": ('    if reason == "other" and note is None:', "    if False:"),
    "S03 write-off value goes to COGS": ("ref_line=ref_line, bdate=bdate, now=now, to_cogs=False)",
                                         "ref_line=ref_line, bdate=bdate, now=now, to_cogs=True)"),
    "S04 same key, other body replays": ("        if w.request_hash != digest:", "        if False:"),
    "S05 recipe write-off ignores the portion count": ("rl.qty_micro * ln.quantity) for j, rl", "rl.qty_micro) for j, rl"),
    "S06 count in the future": ("    if as_of > now:", "    if False:"),
    "S07 count before the last posted one": ("    if last is not None and as_of <= last:", "    if False:"),
    "S08 post while sales are still pending": ("    if pending:", "    if False:"),
    "S09 book quantity at posting time, not as_of": (
        "book = _book_at(s, tenant_id, c.warehouse_id, c.as_of,", "book = _book_at(s, tenant_id, c.warehouse_id, now,"),
    "S10 gain at balance value / qty (wrong once stock is empty)": (
        "value = muldiv(bal.last_unit_cost_micro, adj, QTY_SCALE * QTY_SCALE)",
        "value = muldiv(bal.value_cents, adj, max(bal.qty_micro, 1))"),
    "S11 zero without confirmation": ("    if zero:", "    if False:"),
    "S12 negative counted quantity": ("        if counted is not None and counted < 0:", "        if False:"),
    "S13 posted count can be cancelled": ('    if c.status != "draft":\n        raise CountNotDraft("a posted count',
                                          '    if False:\n        raise CountNotDraft("a posted count'),
    "S14 R10 ignores a write-off that differs from its movements": (
        "        if -v != w.value_cents or n == 0:", "        if False:"),
    "S15 R10 ignores a posted count that differs from its movements": (
        '        elif c.status == "posted" and v != c.gain_cents - c.loss_cents:', "        elif False:"),
}

src = F.read_text()
env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
killed = 0
try:
    for name, (old, new) in MUTANTS.items():
        assert src.count(old) == 1, f"{name}: pattern found {src.count(old)} times"
        F.write_text(src.replace(old, new))
        r = subprocess.run([sys.executable, "-B", "-m", "pytest", *TESTS, "-q", "-x", "-p", "no:cacheprovider",
                            "-o", "addopts="], capture_output=True, text=True, env=env)
        dead = r.returncode != 0
        killed += dead
        print(f"{'KILLED ' if dead else 'SURVIVED'} {name}", flush=True)
finally:
    F.write_text(src)
print(f"{killed}/{len(MUTANTS)} killed")
sys.exit(0 if killed == len(MUTANTS) else 1)
