"""Mutation check for #69 part 2 (V03 consumption plan). Each mutant must make
tests/test_sale_consumption_plan.py or tests/test_receipt_lock_window.py fail. Run from products/axar-pos:
    PYTHONDONTWRITEBYTECODE=1 python -B tools/mutate_consumption_plan.py"""
import atexit
import os
import subprocess
import sys

MUTANTS = [
    ("P1 cash sale does not plan", "axar_pos/services.py",
     "    store_consumption_plan(s, tenant_id, sale, consumption, now)  # #69 part 2: writes only\n    s.add(sale)\n    s.add_all(sale_lines)",
     "    s.add(sale)\n    s.add_all(sale_lines)"),
    ("P2 bill sale does not plan", "axar_pos/payments.py",
     "    store_consumption_plan(s, tenant_id, sale, consumption, now)  # #69 part 2: writes only\n    s.add(sale)\n    s.add_all(lines)",
     "    s.add(sale)\n    s.add_all(lines)"),
    ("P3 consumer ignores the plan", "axar_pos/inventory.py",
     "    if sale is not None and sale.consumption_planned:", "    if sale is not None and sale.consumption_planned and False:"),
    ("P4 unresolvable sale is blocked", "axar_pos/inventory.py",
     "    except InvalidInventory:\n        return None", "    except InvalidInventory:\n        raise"),
    ("P5 plan warehouse not checked against the sale", "axar_pos/inventory.py",
     "wh is None or wh.id != sale.stock_warehouse_id or", "wh is None or"),
    ("P6 recipe version not stored", "axar_pos/inventory.py",
     "r.version if r else None) for ref, item, q, r in plan]", "None) for ref, item, q, r in plan]"),
    ("P7 R9 not strict for planned sales", "axar_pos/reconcile.py",
     "        if sale_id in planned:", "        if sale_id in planned and False:"),
    ("P8 R9 compares the wrong sign", "axar_pos/reconcile.py",
     "exact[ref_id].add((int(ref_line), int(item_id), -int(qty)))", "exact[ref_id].add((int(ref_line), int(item_id), int(qty)))"),
    ("P9 plan not append-only", "axar_pos/models.py",
     "OrderLineMove, SaleConsumptionPlan)", "OrderLineMove)"),
    ("P10 planner marks the sale but stores no rows", "axar_pos/inventory.py",
     "              for ref, item, q, rid, rver in plan if q > 0)", "              for ref, item, q, rid, rver in plan if q < 0)"),
    ("P11 plan resolved inside the receipt lock window", "axar_pos/services.py",
     '    receipt_no = next_number(s, tenant_id, "receipt", Sale, Sale.receipt_no)\n',
     '    receipt_no = next_number(s, tenant_id, "receipt", Sale, Sale.receipt_no)\n'
     '    consumption = resolve_consumption_plan(s, tenant_id, warehouse_id=stock_wh, business_date=bdate,'
     ' register_id=register_id, lines=[(ln.sku, ln.quantity) for ln in sale_lines], sold_at=now)\n'),
]
orig = {}


def restore():
    for p, t in orig.items():
        open(p, "w").write(t)


atexit.register(restore)
env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
killed = 0
for name, path, old, new in MUTANTS:
    text = orig.setdefault(path, open(path).read())
    assert text.count(old) == 1, (name, "anchor not unique")
    open(path, "w").write(text.replace(old, new))
    r = subprocess.run([sys.executable, "-B", "-m", "pytest", "tests/test_sale_consumption_plan.py", "tests/test_receipt_lock_window.py", "-q", "-x",
                        "-p", "no:cacheprovider", "-o", "addopts="], capture_output=True, text=True, env=env)
    open(path, "w").write(text)
    ok = r.returncode != 0
    killed += ok
    print(f"{'KILLED ' if ok else 'SURVIVED'} {name}")
print(f"{killed}/{len(MUTANTS)} killed")
sys.exit(0 if killed == len(MUTANTS) else 1)
