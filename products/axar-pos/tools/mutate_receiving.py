"""Mutation check for PRODUCT CORE S1 receiving names (deterministic matching + learning). Every
mutant must make the receiving tests fail. Run from products/axar-pos:
python tools/mutate_receiving.py  (set AXAR_TEST_PG for PG).
Never run it in a worktree where another test suite is running: it rewrites source files."""
import os
import pathlib
import signal
import subprocess
import sys

REC, INV, API = pathlib.Path("axar_pos/receiving.py"), pathlib.Path("axar_pos/inventory.py"), pathlib.Path("axar_pos/api.py")
TESTS = ["tests/test_receiving_match.py"]
MUTANTS = {
    "R01 two known answers: the first one wins": (REC, "        elif len(known) > 1:", "        elif False:"),
    "R02 a suggestion is auto-matched": (REC, '            if res["candidates"]:\n                res["status"] = "suggested"',
                                         '            if res["candidates"]:\n                res.update(status="matched", item_id=res["candidates"][0]["item_id"])'),
    "R03 a learned name of any supplier counts": (REC, "        SupplierItemName.tenant_id == tenant_id, SupplierItemName.supplier_id == supplier_id,\n        SupplierItemName.name_key.in_(keys)",
                                                  "        SupplierItemName.tenant_id == tenant_id,\n        SupplierItemName.name_key.in_(keys)"),
    "R04 a supplier code of any supplier counts": (REC, "ItemPack.tenant_id == tenant_id, ItemPack.supplier_id == supplier_id, ItemPack.active.is_(True),",
                                                   "ItemPack.tenant_id == tenant_id, ItemPack.active.is_(True),"),
    "R05 a retired target is still matched": (REC, "            if why is None:\n                known.setdefault((n.item_id, n.pack_id)",
                                              "            if True:\n                known.setdefault((n.item_id, n.pack_id)"),
    "R06 quantity differences are ignored": (REC, "            if differs:\n                score -= DIFFERS_PENALTY", "            if False:\n                score -= DIFFERS_PENALTY"),
    "R07 differs is not reported": (REC, '        relation = "differs" if differs else', '        relation = "similar" if differs else'),
    "R08 an ambiguous separator vanishes (L11)": (REC, '    t = re.sub(r"(?<=\\d)[.,](?=[^\\d\\s])", " sep ", t)', '    t = re.sub(r"(?<=\\d)[.,](?=[^\\d\\s])", " ", t)'),
    "R09 decimal comma kept as a separator": (REC, '    t = re.sub(r"(?<=\\d),(?=\\d)", ".", t)', '    t = re.sub(r"(?<=\\d),(?=\\d)", " ", t)'),
    "R10 case is not folded": (REC, '    t = unicodedata.normalize("NFKC", text or "").casefold()', '    t = unicodedata.normalize("NFKC", text or "")'),
    "R11 learning without the tick": (INV, "    for ln in lines:\n        if ln.remember_name:\n            change", "    for ln in lines:\n        if True and ln.supplier_name:\n            change"),
    "R12 a repeat is audited again": (REC, "    if (row.item_id, row.pack_id) == (item_id, pack_id):\n        return None", "    if False:\n        return None"),
    "R13 re-pointing is ignored": (REC, "    row.item_id, row.pack_id, row.changed_by, row.changed_at = item_id, pack_id, actor, now", "    row.changed_by, row.changed_at = actor, now"),
    "R14 one name taught two things on one document": (INV, "            if taught.setdefault(k, (ln.item_id, ln.pack_id)) != (ln.item_id, ln.pack_id):", "            if False:"),
    "R15 learned names are not audited": (INV, "            if change is not None and on_learned is not None:", "            if False:"),
    "R16 the supplier text is not stored": (INV, '                                      supplier_name=(ln.supplier_name or "").strip() or None,', '                                      supplier_name=None,'),
    "R17 a stale index is reused": (REC, "    if hit is not None and hit[0] == sig and now - hit[1] < CACHE_SECONDS:", "    if hit is not None:"),
    "R18 remembering an empty name is accepted": (INV, '        if ln.remember_name and not receiving.name_key(ln.supplier_name):', '        if False:'),
}

BACKUP = {f: f.with_suffix(f.suffix + ".mutbak") for f in (REC, INV, API)}
if any(b.exists() for b in BACKUP.values()):  # an earlier run was killed mid-mutant: put the originals back first
    for f, b in BACKUP.items():
        if b.exists():
            f.write_text(b.read_text())
            b.unlink()
    sys.exit("restored the sources from an interrupted run; check `git diff`, then run again")
srcs = {f: f.read_text() for f in (REC, INV, API)}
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
