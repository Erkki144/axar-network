"""Sale-time reporting classifications, independent of display trees and money.

NULL = no reliable path recorded (legacy, malformed or unresolvable claim).
[] = explicitly ungrouped. IDs and names form the exact root-to-leaf historical
path, not a pointer to a mutable current category. A device claim is labeled
as such, not independently reconstructed from today's central catalogue.
"""
from __future__ import annotations

import json
from sqlalchemy import and_, literal, select

from .models import Product, ProductGroup

MAX_DEPTH = 64
MAX_ID = 2**31 - 1


def normalized(path):
    if not isinstance(path, list) or len(path) > MAX_DEPTH:
        return None
    ids = set()
    for part in path:
        if not isinstance(part, list) or len(part) != 2:
            return None
        gid, name = part
        if (type(gid) is not int or not 1 <= gid <= MAX_ID or gid in ids
                or not isinstance(name, str) or not name.strip() or len(name) > 100
                or any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in name)):
            return None
        ids.add(gid)
    return json.dumps(path, ensure_ascii=False, separators=(",", ":"))


def capture(s, tenant_id, product_ids):
    """One statement for product membership and ancestry, at one DB snapshot.
    Bound recursion handles corrupt legacy cycles without blocking checkout.
    Don't infer an ancestor from its name or cross a tenant boundary.
    """
    g = ProductGroup
    paths = (select(Product.id.label("pid"), Product.group_id.label("gid"),
                    g.name.label("name"), g.parent_id.label("parent"), literal(1).label("depth"))
             .outerjoin(g, and_(g.id == Product.group_id, g.tenant_id == tenant_id))
             .where(Product.tenant_id == tenant_id, Product.id.in_(set(product_ids)))
             .cte("report_paths", recursive=True))
    paths = paths.union_all(select(paths.c.pid, g.id, g.name, g.parent_id, paths.c.depth + 1)
                            .join(g, and_(g.id == paths.c.parent, g.tenant_id == tenant_id))
                            .where(paths.c.depth < MAX_DEPTH))
    grouped = {}
    for pid, gid, name, parent, _depth in s.execute(select(paths).order_by(paths.c.pid, paths.c.depth)):
        grouped.setdefault(pid, []).append((gid, name, parent))
    out = {}
    for pid, rows in grouped.items():
        if rows[0][0] is None:
            out[pid] = "[]"
        elif rows[-1][2] is None and all(name is not None for _, name, _ in rows):
            out[pid] = normalized([[gid, name] for gid, name, _ in reversed(rows)])
        else:
            out[pid] = None
    return out


def attach(s, tenant_id, lines, recorded=None):
    """Before any immutable sale row is flushed. None means local receipt;
    an explicit list (including all None) means device replay, never recapture.
    """
    if recorded is None:
        known = capture(s, tenant_id, [ln.product_id for ln in lines])
        paths = [known.get(ln.product_id) for ln in lines]
        source = "receipt"
    else:
        paths = recorded
        source = "device"
    if len(paths) != len(lines):
        raise ValueError("classification length differs from sale lines")
    for line, path in zip(lines, paths):
        line.reporting_group_path = path
        line.reporting_group_source = source if path is not None else None


def wire(lines):
    # Repeated classifications share a dictionary entry, so a long receipt
    # with many items from the same group does not inflate the offline payload.
    paths, index, refs = [], {}, []
    for line in lines:
        raw = line.reporting_group_path
        if raw is None:
            refs.append(None)
            continue
        if raw not in index:
            index[raw] = len(paths)
            paths.append(json.loads(raw))
        refs.append(index[raw])
    return {"paths": paths, "lines": refs}


def received(s, tenant_id, raw, count):
    """Validate device-reported metadata. Absence or invalid metadata is
    explicitly unknown; do not reject real money solely for a missing group.
    The original raw payload remains in the device inbox. IDs must belong to
    this tenant; names/ancestry may have changed, so never compare today's path.
    """
    if (not isinstance(raw, dict) or set(raw) != {"paths", "lines"}
            or not isinstance(raw["paths"], list) or len(raw["paths"]) > count
            or not isinstance(raw["lines"], list) or len(raw["lines"]) != count):
        return [None] * count
    parsed = [normalized(path) for path in raw["paths"]]
    ids = {gid for path in parsed if path is not None for gid, _ in json.loads(path)}
    known = set(s.scalars(select(ProductGroup.id).where(ProductGroup.tenant_id == tenant_id, ProductGroup.id.in_(ids))))
    valid = [path if path is not None and all(gid in known for gid, _ in json.loads(path)) else None for path in parsed]
    return [valid[i] if type(i) is int and 0 <= i < len(valid) else None for i in raw["lines"]]
