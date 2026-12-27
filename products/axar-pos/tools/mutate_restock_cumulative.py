"""Mutation check for the cumulative restock value (#48, PRIME 18.12). Each mutant must make
tests/test_restock_cumulative.py fail. Run from products/axar-pos: python tools/mutate_restock_cumulative.py"""
import os
import pathlib
import subprocess
import sys

F = pathlib.Path("axar_pos/inventory.py")
FIX = "cost = muldiv(out.cogs_cents, int(prev_q) + qty, -out.qty_micro) - int(prev_v)"
MUTANTS = {
    "R1 per-refund rounding (the old bug)": (FIX, "cost = muldiv(out.cogs_cents, qty, -out.qty_micro)"),
    "R2 forget what earlier restocks put back": (FIX, "cost = muldiv(out.cogs_cents, int(prev_q) + qty, -out.qty_micro)"),
    "R3 forget earlier restocked quantity": (FIX, "cost = muldiv(out.cogs_cents, qty, -out.qty_micro) - int(prev_v)"),
    "R4 restocks of any sale line count": ("RefundLine.sale_line_id == sl.id)).one()", "True)).one()"),
    "R5 truncate instead of rounding": (FIX, "cost = out.cogs_cents * (int(prev_q) + qty) // -out.qty_micro - int(prev_v)"),
}

src = F.read_text()
assert FIX in src
killed = 0
env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
try:
    for name, (old, new) in MUTANTS.items():
        assert src.count(old) == 1, name
        F.write_text(src.replace(old, new))
        r = subprocess.run([sys.executable, "-B", "-m", "pytest", "tests/test_restock_cumulative.py", "-q", "-x",
                            "-p", "no:cacheprovider", "-o", "addopts="], capture_output=True, text=True, env=env)
        dead = r.returncode != 0
        killed += dead
        print(f"{'KILLED ' if dead else 'SURVIVED'} {name}")
finally:
    F.write_text(src)
print(f"{killed}/{len(MUTANTS)} killed")
sys.exit(0 if killed == len(MUTANTS) else 1)
