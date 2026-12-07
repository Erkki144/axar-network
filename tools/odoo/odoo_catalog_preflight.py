"""Offline catalog matching preflight. It makes no network or data writes."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path


def _text(value):
    if value is False or value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("SKU and barcode values must be text (preserve leading zeros)")
    return value.strip()


def _variants(rows):
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("Expected a JSON array of records")
    if any(type(r.get("id")) is not int or r["id"] <= 0 for r in rows):
        raise ValueError("Record IDs must be positive integers")
    if len({r["id"] for r in rows}) != len(rows):
        raise ValueError("Record IDs must be unique within each snapshot")
    if any(type(r.get("active")) is not bool for r in rows):
        raise ValueError("Every record needs a boolean active field")
    return sorted(rows, key=lambda row: row["id"])


def compare(odoo, axar):
    """Return review suggestions; never creates a mapping or imports products."""
    items, variants = _variants(axar), _variants(odoo)
    skus, bars = defaultdict(set), defaultdict(set)
    target = {}
    for a in items:
        sku, barcodes = _text(a.get("sku")), a.get("barcodes")
        if not sku or not isinstance(barcodes, list):
            raise ValueError("AXAR records require a SKU and a barcodes array")
        codes = {_text(b) for b in barcodes} - {""}
        target[a["id"]] = (sku, codes, a["active"])
        skus[sku].add(a["id"])
        for barcode in codes:
            bars[barcode].add(a["id"])
    results = []
    claims = defaultdict(set)
    for o in variants:
        oid = o["id"]
        sku, code = _text(o.get("default_code")), _text(o.get("barcode"))
        sku_hits, bar_hits = skus.get(sku, set()), bars.get(code, set())
        hits = sku_hits | bar_hits
        row = dict(odoo_id=oid, axar_candidates=sorted(hits))
        results.append(row)
        if not o["active"]:
            row.update(status="inactive_odoo")
            continue
        for aid in hits:
            claims[aid].add(oid)
        if not hits:
            row.update(status="unmatched" if sku or code else "missing_identifiers")
            continue
        if len(hits) != 1:
            row.update(status="conflict", reason="identifiers point to multiple AXAR products")
            continue
        aid = next(iter(hits))
        target_sku, target_codes, active = target[aid]
        if (sku and sku != target_sku) or (code and target_codes and code not in target_codes):
            row.update(status="conflict", reason="SKU or barcode disagrees with the candidate")
        elif not active:
            row.update(status="inactive_axar")
        else:
            evidence = [name for name, found in (("sku", sku_hits), ("barcode", bar_hits)) if found]
            row.update(status="review_candidate", evidence=evidence)

    for row in results:
        if row["status"] == "review_candidate" and len(claims[row["axar_candidates"][0]]) > 1:
            row.pop("evidence")
            row.update(status="conflict", reason="multiple active Odoo variants claim the AXAR product")
    return {"results": results, "counts": dict(sorted(Counter(r["status"] for r in results).items()))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("odoo", type=Path, help="Local JSON array of Odoo product.product records")
    parser.add_argument("axar", type=Path, help="Local JSON array of AXAR product details")
    args = parser.parse_args()
    try:
        odoo, axar = (json.loads(p.read_text(encoding="utf-8")) for p in (args.odoo, args.axar))
        result = compare(odoo, axar)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
