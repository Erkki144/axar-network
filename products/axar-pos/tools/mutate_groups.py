"""Mutation check for PRODUCT CORE G1 stock item groups (master data rules). Every mutant must make
the group tests fail. Run from products/axar-pos: python tools/mutate_groups.py (AXAR_TEST_PG for PG).
Never run it in a worktree where another test suite is running: it rewrites source files."""
import os
import pathlib
import signal
import subprocess
import sys

INV, API = pathlib.Path("axar_pos/item_groups.py"), pathlib.Path("axar_pos/api.py")
TESTS = ["tests/test_item_groups.py"]
MUTANTS = {
    "G01 a group under its own subtree": (INV, "        if g is not None and any(x.id == g.id for x in chain):", "        if False:"),
    "G02 no depth limit": (INV, "        if len(chain) + 1 + depth_below > MAX_DEPTH:", "        if False:"),
    "G03 a moved subtree's depth is ignored": (INV, "        depth_below = 0\n        if g is not None:", "        depth_below = 0\n        if False:"),
    "G04 sibling names case-sensitive": (INV, "other.name.casefold() == key", "other.name == name"),
    "G05 archive with active items": (INV, "            if n:\n                raise Conflict(f\"the group still has {n} active items", "            if False:\n                raise Conflict(f\"the group still has {n} active items"),
    "G06 archive with active subgroups": (INV, "            if any(x.parent_id == g.id and x.active for x in groups.values()):", "            if False:"),
    "G07 active under an archived parent": (INV, "        if active and not groups[parent_id].active:", "        if False:"),
    "G08 a preview writes": (INV, "    if not preview:\n        for it in items:", "    if True:\n        for it in items:"),
    "G09 move into an archived group": (INV, "    if group_id is not None and not _group(s, tenant_id, group_id).active:\n        raise InvalidInventory(\"the target group is archived\")",
                                        "    if group_id is not None:\n        _group(s, tenant_id, group_id)"),
    "G10 unchanged items reported as changes": (INV, "for it in sorted(items, key=lambda x: x.id) if it.group_id != group_id]", "for it in sorted(items, key=lambda x: x.id)]"),
    "G11 another tenant's items can be moved": (INV, "    items = list(s.scalars(select(Item).where(Item.tenant_id == tenant_id, Item.id.in_(ids)).with_for_update()))",
                                                "    items = list(s.scalars(select(Item).where(Item.id.in_(ids)).with_for_update()))"),
    "G12 the subtree listing is only the group": (INV, "            todo.extend(kids.get(gid, []))", "            pass"),
    "G13 a group change is not audited with what it was": (API, '        changed_by(s, who, "stock.item_group_saved", {"group": g.id, "was": was,', '        changed_by(s, who, "stock.item_group_saved", {"group": g.id, "was": None,'),
    "G14 a preview is audited": (API, "        if body.preview:\n            s.rollback()\n        elif changes:", "        if body.preview:\n            s.rollback()\n        if changes:"),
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
