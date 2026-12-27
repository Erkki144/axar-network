"""Mutation check for P1 item packs (#60 product chain). Every mutant must make the pack tests
fail. Run from products/axar-pos: python tools/mutate_item_packs.py  (set AXAR_TEST_PG for PG).
Never run it in a worktree where another test suite is running: it rewrites source files."""
import os
import pathlib
import signal
import subprocess
import sys

INV, API = pathlib.Path("axar_pos/inventory.py"), pathlib.Path("axar_pos/api.py")
TESTS = ["tests/test_item_packs.py", "tests/test_item_packs_auth.py"]
MUTANTS = {
    "P01 a pack of another item is accepted": (INV, "    if p.item_id != ln.item_id:", "    if False:"),
    "P02 a retired pack is accepted": (INV, "    if not p.active:\n        raise InvalidInventory(\"this pack is no",
                                       "    if False:\n        raise InvalidInventory(\"this pack is no"),
    "P03 another supplier's pack is accepted": (
        INV, "    if p.supplier_id is not None and p.supplier_id != supplier_id:", "    if False:"),
    "P04 a typed quantity overrides the pack": (INV, "    if ln.qty_micro is not None and ln.qty_micro != qty:",
                                                "    if False:"),
    "P05 the pack count is ignored": (INV, "    qty = p.qty_micro * ln.pack_count", "    qty = p.qty_micro"),
    "P06 no ceiling on a derived quantity": (INV, "    if qty > MAX_LINE_QTY_MICRO:", "    if False:"),
    "P07 a pack without its count is accepted": (
        INV, "    if ln.pack_id is None or ln.pack_count is None or ln.pack_count <= 0:",
        "    if ln.pack_id is None:"),
    "P08 the typed quantity is stored, not the derived one": (
        INV, "line_no=i, item_id=ln.item_id, qty_micro=qty,", "line_no=i, item_id=ln.item_id, qty_micro=ln.qty_micro or qty + 1,"),
    "P09 non-digit barcodes accepted": (
        INV, "    if barcode is not None and not (barcode.isdigit() and barcode.isascii() and len(barcode) <= 32):",
        "    if False:"),
    "P10 full-width digits accepted": (INV, "barcode.isdigit() and barcode.isascii()", "barcode.isdigit()"),
    "P11 a blank name accepted": (INV, '    name = (name or "").strip()\n    barcode', '    name = name or ""\n    barcode'),
    "P12 a scan finds a retired pack": (
        INV, "    q = select(ItemPack).where(ItemPack.tenant_id == tenant_id, ItemPack.active.is_(True))\n    if barcode:",
        "    q = select(ItemPack).where(ItemPack.tenant_id == tenant_id)\n    if barcode:"),
    "P13 the list shows retired packs": (INV, "    if not include_inactive:\n        q = q.where(ItemPack.active",
                                         "    if False:\n        q = q.where(ItemPack.active"),
    "P14 a rename is dropped": (INV, "        p.name = name\n", "        pass\n"),
    "P15 an unchanged pack is audited": (API, "        if now != was:\n            changed_by(s, who, \"stock.pack_changed\"",
                                         "        if True:\n            changed_by(s, who, \"stock.pack_changed\""),
    "P16 a lookup by supplier code ignores the supplier": (
        INV, "q = q.where(ItemPack.supplier_id == supplier_id, ItemPack.supplier_sku",
        "q = q.where(ItemPack.supplier_sku"),
    "P17 the pack is not checked for the tenant": (
        INV, "    p = s.scalar(select(ItemPack).where(ItemPack.id == ln.pack_id, ItemPack.tenant_id == tenant_id))",
        "    p = s.scalar(select(ItemPack).where(ItemPack.id == ln.pack_id))"),
}

BACKUP = {f: f.with_suffix(f.suffix + ".mutbak") for f in (INV, API)}
if any(b.exists() for b in BACKUP.values()):  # an earlier run was killed mid-mutant: put the originals back first
    for f, b in BACKUP.items():
        if b.exists():
            f.write_text(b.read_text())
            b.unlink()
    sys.exit("restored the sources from an interrupted run; check `git diff`, then run again")
srcs = {f: f.read_text() for f in (INV, API)}
for f, b in BACKUP.items():
    b.write_text(srcs[f])
signal.signal(signal.SIGTERM, lambda *_: sys.exit(2))  # a timeout still restores the sources (finally)
env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
killed = 0
try:
    for name, (f, old, new) in MUTANTS.items():
        assert srcs[f].count(old) == 1, f"{name}: pattern found {srcs[f].count(old)} times"
        f.write_text(srcs[f].replace(old, new))
        r = subprocess.run([sys.executable, "-B", "-m", "pytest", *TESTS, "-q", "-x", "-p", "no:cacheprovider",
                            "-o", "addopts="], capture_output=True, text=True, env=env)
        f.write_text(srcs[f])
        dead = r.returncode != 0
        killed += dead
        print(f"{'KILLED ' if dead else 'SURVIVED'} {name}", flush=True)
finally:
    for f, s in srcs.items():
        f.write_text(s)
        BACKUP[f].unlink(missing_ok=True)
print(f"{killed}/{len(MUTANTS)} killed")
sys.exit(0 if killed == len(MUTANTS) else 1)
