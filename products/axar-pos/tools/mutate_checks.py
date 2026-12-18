"""Mutation check for PRODUCT CORE S2 receiving checks (what arrived per line decides stock).
Every mutant must make the receiving-check tests fail. Run from products/axar-pos:
python tools/mutate_checks.py  (set AXAR_TEST_PG for PG).
Never run it in a worktree where another test suite is running: it rewrites source files."""
import os
import pathlib
import signal
import subprocess
import sys

INV, API = pathlib.Path("axar_pos/inventory.py"), pathlib.Path("axar_pos/api.py")
REC = INV
TESTS = ["tests/test_receiving_checks.py"]
MUTANTS = {
    "C01 the oldest check wins": (INV, "                       .order_by(ReceivingCheck.id)):", "                       .order_by(ReceivingCheck.id.desc())):"),
    "C02 stock takes the paper, not the check": (INV, "        qty, net = (c.received_qty_micro, c.received_net_cents) if c is not None else (ln.qty_micro, ln.net_cents)",
                                                 "        qty, net = (ln.qty_micro, ln.net_cents)"),
    "C03 post without every line checked": (INV, "        if len(checked) != len(doc.lines):", "        if False:"),
    "C04 a posted document can be re-checked": (INV, '    if doc.status != "draft":\n        raise InvalidInventory("a posted document cannot be checked again")',
                                                '    if False:\n        raise InvalidInventory("a posted document cannot be checked again")'),
    "C05 a plain document can be checked": (INV, "    if not doc.review:\n        raise InvalidInventory(\"this document", "    if False:\n        raise InvalidInventory(\"this document"),
    "C06 short may equal the paper": (INV, '        if status in ("short", "damaged") and qty >= ln.qty_micro:', '        if status in ("short", "damaged") and qty > ln.qty_micro:'),
    "C07 extra may equal the paper": (INV, '        if status == "extra" and qty <= ln.qty_micro:', '        if status == "extra" and qty < ln.qty_micro:'),
    "C08 damaged without a note": (INV, '        if status == "damaged" and note is None:', '        if False:'),
    "C09 default value at the full paper price": (INV, "        net = muldiv(ln.net_cents, qty, ln.qty_micro) if received_net_cents is None else received_net_cents",
                                                  "        net = ln.net_cents if received_net_cents is None else received_net_cents"),
    "C10 value booked for nothing": (INV, "        if qty == 0 and net != 0:", "        if False:"),
    "C11 OK with other figures": (INV, "        if received_qty_micro not in (None, ln.qty_micro) or received_net_cents not in (None, ln.net_cents):", "        if False:"),
    "C12 packs and quantity together": (INV, "        if received_qty_micro is not None:\n            raise InvalidInventory(\"give the received", "        if False:\n            raise InvalidInventory(\"give the received"),
    "C13 packs on a non-pack line": (INV, "        if ln.pack_id is None:\n            raise InvalidInventory(\"this line was not bought in packs\")", "        if False:\n            raise InvalidInventory(\"this line was not bought in packs\")"),
    "C14 freight with nothing arriving": (INV, "        if doc.freight_cents and not any(ln.net_cents for ln in lines):", "        if False:"),
    "C15 a zero line is moved": (INV, "            if ln.qty_micro == 0:  # checked: nothing of this line arrived\n                continue", "            if False:\n                continue"),
    "C16 return limited by the paper": (INV, "    received = sum(ln.qty_micro for ln in received_lines(s, doc) if ln.item_id == item_id)",
                                        "    received = sum(ln.qty_micro for ln in doc.lines if ln.item_id == item_id)"),
    "C17 invoice price diff on the paper note": (INV, "    note_lines = received_lines(s, note)", "    note_lines = [Received(x.line_no, x.item_id, x.qty_micro, x.net_cents, x.vat_rate_bp, x.vat_recoverable) for x in note.lines]"),
    "C18 review on a matching invoice": (INV, "    if review and matches_document_id is not None:", "    if False:"),
    "C20 a never-arrived item must still be billed": (INV, "    received = {k: v for k, v in received.items() if v[0]}\n", ""),
    "C19 checks are not audited": (API, '        changed_by(s, who, "stock.line_checked",', '        (lambda *a: None)(s, who, "stock.line_checked",'),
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
