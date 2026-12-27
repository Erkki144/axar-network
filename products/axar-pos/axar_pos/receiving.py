"""Receiving intelligence, deterministic part (PRODUCT CORE slice 1).

A supplier line ("KARTUL PESTUD 25KG", code "K-25", barcode ...) is matched to our item/pack in
three strictly separated ways:

1. **Known** - the barcode of an active pack, the supplier's own code of an active pack, or a
   name a PERSON confirmed earlier for this supplier (``supplier_item_names``). One known target
   = ``matched`` (prefilled, still shown for the person to tick). Two different known targets =
   ``conflict``: nothing is prefilled.
2. **Suggested** - similar names. Never auto-confirmed, never stored as learned. A suggestion
   whose quantities differ ("Piim 2,5%" vs "Piim 3,5%") says so in ``differs`` and is marked
   ``relation = "differs"``: similar is not identical.
3. **Unknown** - nothing close enough.

Learning happens only through :func:`remember_name`, called when a person saves a document line
with "remember" ticked. It never changes a document that already exists.
No AI and no network: the same input always gives the same answer.
"""

from __future__ import annotations

import re
import time
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from difflib import SequenceMatcher
from fractions import Fraction

from sqlalchemy import BigInteger, case, cast, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import Item, ItemPack, Supplier, SupplierItemName
from .services import DomainError, NotFound

MAX_NAME = 200
MIN_SCORE = 550          # per mille; below this a candidate is noise
MAX_SUGGESTIONS = 3
DIFFERS_PENALTY = 150    # a quantity mismatch pushes a candidate down, never hides it
_SHORTLIST = 60          # candidates scored per line after the index pre-filter
_COMMON = 5000           # a token in more entries than this is too common to shortlist on alone

# unit -> (dimension, factor to the dimension's base)
UNITS: dict[str, tuple[str, Fraction]] = {
    "kg": ("mass", Fraction(1)), "g": ("mass", Fraction(1, 1000)), "gr": ("mass", Fraction(1, 1000)),
    "l": ("vol", Fraction(1)), "ltr": ("vol", Fraction(1)), "dl": ("vol", Fraction(1, 10)),
    "cl": ("vol", Fraction(1, 100)), "ml": ("vol", Fraction(1, 1000)),
    "tk": ("count", Fraction(1)), "pcs": ("count", Fraction(1)), "kpl": ("count", Fraction(1)),
    "%": ("pct", Fraction(1)),
}


class InvalidReceiving(DomainError):
    status_code = 422
    code = "invalid_receiving"


# ------------------------------------------------------------------ normalising


def name_key(text: str | None) -> str:
    """The comparable form of a name: Unicode-normalised, case-folded, decimal comma -> point,
    numbers split from units ("25KG" -> "25 kg", "6x1L" -> "6 x 1 l"), punctuation -> space."""
    t = unicodedata.normalize("NFKC", text or "").casefold()
    t = re.sub(r"(?<=\d),(?=\d)", ".", t)
    # L11: a separator glued to a number but not followed by a digit ("35,%" - was it 3,5 % or
    # 35 %?) must not vanish, or the line would equal "35%" exactly. It stays visible as "sep".
    t = re.sub(r"(?<=\d)[.,](?=[^\d\s])", " sep ", t)
    t = re.sub(r"(?<=\d)\s*[x×*]\s*(?=\d)", " x ", t)
    t = re.sub(r"(?<=\d)(?=[^\d\s.])", " ", t)
    t = re.sub(r"(?<=[^\d\s.])(?=\d)", " ", t)
    t = re.sub(r"[^\w.%]+", " ", t)
    t = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", t)
    t = t.replace("_", " ")
    return " ".join(t.split())[:MAX_NAME]


def quantities(key: str) -> list[tuple[str, Fraction]]:
    """Measured amounts in a key, in base units, sorted: "0.5 l 2.5 %" -> [(pct, 5/2), (vol, 1/2)].
    A bare number is ("n", value). Exact fractions: no float ever decides "same" or "different"."""
    toks = key.split()
    out = []
    for i, tok in enumerate(toks):
        if not re.fullmatch(r"\d+(\.\d+)?", tok):
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if nxt == "x":
            out.append(("count", Fraction(tok)))
        elif nxt in UNITS:
            dim, f = UNITS[nxt]
            out.append((dim, Fraction(tok) * f))
        else:
            out.append(("n", Fraction(tok)))
    return sorted(out)


def _show(q: tuple[str, Fraction]) -> str:
    dim, v = q
    unit = {"mass": " kg", "vol": " l", "count": " tk", "pct": "%", "n": ""}[dim]
    num = str(v.numerator) if v.denominator == 1 else format(float(v), "g")
    return f"{num}{unit}"


def _index_keys(key: str) -> list[str]:
    """What the pre-filter looks up: every word and its first three letters, and every number
    (a number is often the only thing that tells two items apart: "#40211", "2.5")."""
    out = []
    for t in key.split():
        if t in UNITS or t == "x":
            continue
        if re.fullmatch(r"[\d.]+", t):
            out.append("#" + t)
        else:
            out.extend((t, "^" + t[:3]) if len(t) >= 3 else (t,))
    return list(dict.fromkeys(out))


def _score(a: str, b: str) -> int:
    """Per mille: the better of the plain and the word-order-free comparison."""
    plain = SequenceMatcher(None, a, b, autojunk=False).ratio()
    sa, sb = " ".join(sorted(a.split())), " ".join(sorted(b.split()))
    ordered = SequenceMatcher(None, sa, sb, autojunk=False).ratio()
    return int(round(max(plain, ordered) * 1000))


# ------------------------------------------------------------------ the index


@dataclass
class _Entry:
    key: str
    item_id: int
    pack_id: int | None
    label: str
    source: str               # item | pack | learned


@dataclass
class _Index:
    entries: list[_Entry] = field(default_factory=list)
    by_token: dict[str, list[int]] = field(default_factory=lambda: defaultdict(list))

    def add(self, e: _Entry) -> None:
        i = len(self.entries)
        self.entries.append(e)
        for k in _index_keys(e.key):
            self.by_token[k].append(i)

    def shortlist(self, key: str) -> list[int]:
        """Entries sharing the RAREST keys first (a shared rare key says more than a shared
        common one); ties by entry order, so the answer never depends on chance."""
        keys = _index_keys(key)
        usable = [k for k in keys if 0 < len(self.by_token.get(k, ())) <= _COMMON]
        if not usable:  # only very common words: use the least common one anyway
            usable = sorted((k for k in keys if self.by_token.get(k)), key=lambda k: len(self.by_token[k]))[:1]
        weight: dict[int, Fraction] = defaultdict(Fraction)
        for k in usable:
            w = Fraction(1, len(self.by_token[k]))
            for i in self.by_token[k]:
                weight[i] += w
        return sorted(weight, key=lambda i: (-weight[i], i))[:_SHORTLIST]


_CACHE: dict[str, tuple[tuple, float, _Index]] = {}
CACHE_SECONDS = 60.0


def _signature(s: Session, tenant_id: str) -> tuple:
    """Cheap fingerprint of what the index is built from: any new, retired, renamed or re-pointed row
    changes it. The names themselves are in it, not their length: "Kartul" corrected to "Karpul" (F100)."""
    def agg(model, *extra):
        return tuple(s.execute(select(func.count(), func.max(model.id), *extra).where(model.tenant_id == tenant_id)).one())

    def names(model):
        if s.get_bind().dialect.name == "postgresql":      # the database adds up; no name travels
            return s.scalar(select(func.sum(func.hashtextextended(model.name, cast(model.id, BigInteger))))
                            .where(model.tenant_id == tenant_id))
        return hash(tuple(s.scalars(select(model.name).where(model.tenant_id == tenant_id).order_by(model.id))))
    return (str(s.get_bind().url),
            agg(Item, func.sum(case((Item.active.is_(True), Item.id), else_=0))), names(Item),
            agg(ItemPack, func.sum(case((ItemPack.active.is_(True), 1), else_=0))), names(ItemPack),
            agg(SupplierItemName, func.max(SupplierItemName.changed_at)))


def _index_for(s: Session, tenant_id: str) -> _Index:
    sig = _signature(s, tenant_id)
    hit = _CACHE.get(tenant_id)
    now = time.monotonic()
    if hit is not None and hit[0] == sig and now - hit[1] < CACHE_SECONDS:
        return hit[2]
    ix = _build_index(s, tenant_id)
    _CACHE[tenant_id] = (sig, now, ix)
    return ix


def _build_index(s: Session, tenant_id: str) -> _Index:
    ix = _Index()
    items = {it.id: it for it in s.scalars(select(Item).where(Item.tenant_id == tenant_id,
                                                              Item.active.is_(True)).order_by(Item.id))}
    for it in items.values():
        ix.add(_Entry(name_key(it.name), it.id, None, it.name, "item"))
    for p in s.scalars(select(ItemPack).where(ItemPack.tenant_id == tenant_id, ItemPack.active.is_(True))
                       .order_by(ItemPack.id)):
        it = items.get(p.item_id)
        if it is not None:
            ix.add(_Entry(name_key(f"{it.name} {p.name}"), it.id, p.id, f"{it.name} – {p.name}", "pack"))
    for n in s.scalars(select(SupplierItemName).where(SupplierItemName.tenant_id == tenant_id)
                       .order_by(SupplierItemName.id)):
        if n.item_id in items:
            ix.add(_Entry(n.name_key, n.item_id, n.pack_id, n.name, "learned"))
    return ix


# ------------------------------------------------------------------ matching


def _target_ok(s: Session, tenant_id: str, supplier_id: int, item_id: int, pack_id: int | None) -> str | None:
    """Why a known target cannot be used as-is, or None."""
    it = s.get(Item, item_id)
    if it is None or it.tenant_id != tenant_id or not it.active:
        return "item_inactive"
    if pack_id is not None:
        p = s.get(ItemPack, pack_id)
        if p is None or p.tenant_id != tenant_id or not p.active:
            return "pack_inactive"
        if p.supplier_id is not None and p.supplier_id != supplier_id:
            return "pack_of_other_supplier"
    return None


def match_lines(s: Session, tenant_id: str, supplier_id: int, lines: list[dict]) -> list[dict]:
    """One result per line, in order. Each line: ``name``, ``code``, ``barcode`` (any may be absent)."""
    if s.scalar(select(Supplier.id).where(Supplier.id == supplier_id, Supplier.tenant_id == tenant_id)) is None:
        raise NotFound("supplier not found")
    codes = {(x.get("code") or "").strip() for x in lines} - {""}
    barcodes = {(x.get("barcode") or "").strip() for x in lines} - {""}
    keys = {name_key(x.get("name")) for x in lines} - {""}
    by_code = {p.supplier_sku: p for p in s.scalars(select(ItemPack).where(
        ItemPack.tenant_id == tenant_id, ItemPack.supplier_id == supplier_id, ItemPack.active.is_(True),
        ItemPack.supplier_sku.in_(codes)))} if codes else {}
    by_barcode = {p.barcode: p for p in s.scalars(select(ItemPack).where(
        ItemPack.tenant_id == tenant_id, ItemPack.active.is_(True), ItemPack.barcode.in_(barcodes)))} if barcodes else {}
    learned = {n.name_key: n for n in s.scalars(select(SupplierItemName).where(
        SupplierItemName.tenant_id == tenant_id, SupplierItemName.supplier_id == supplier_id,
        SupplierItemName.name_key.in_(keys)))} if keys else {}
    ix: _Index | None = None
    out = []
    for x in lines:
        key = name_key(x.get("name"))
        known: dict[tuple[int, int | None], list[str]] = {}
        notes = []
        p = by_barcode.get((x.get("barcode") or "").strip())
        if p is not None:
            why = _target_ok(s, tenant_id, supplier_id, p.item_id, p.id)
            if why is None:
                known.setdefault((p.item_id, p.id), []).append("barcode")
            else:
                notes.append(f"barcode:{why}")
        p = by_code.get((x.get("code") or "").strip())
        if p is not None:
            why = _target_ok(s, tenant_id, supplier_id, p.item_id, p.id)
            if why is None:
                known.setdefault((p.item_id, p.id), []).append("supplier_code")
            else:
                notes.append(f"supplier_code:{why}")
        n = learned.get(key) if key else None
        if n is not None:
            why = _target_ok(s, tenant_id, supplier_id, n.item_id, n.pack_id)
            if why is None:
                known.setdefault((n.item_id, n.pack_id), []).append("learned_name")
            else:
                notes.append(f"learned_name:{why}")
        res = {"key": key, "status": "unknown", "by": [], "item_id": None, "pack_id": None, "candidates": [],
               "notes": notes}
        if len(known) == 1:
            (item_id, pack_id), by = next(iter(known.items()))
            res.update(status="matched", by=by, item_id=item_id, pack_id=pack_id)
        elif len(known) > 1:
            res.update(status="conflict", candidates=[
                {"item_id": i, "pack_id": pk, "by": by, "score": 1000, "relation": "known", "differs": []}
                for (i, pk), by in sorted(known.items(), key=lambda kv: (kv[0][0], kv[0][1] or 0))])
        elif key:
            if ix is None:
                ix = _index_for(s, tenant_id)
            res["candidates"] = _suggest(ix, key)
            if res["candidates"]:
                res["status"] = "suggested"
        out.append(res)
    return out


def _suggest(ix: _Index, key: str) -> list[dict]:
    mine = quantities(key)
    best: dict[tuple[int, int | None], dict] = {}
    for i in ix.shortlist(key):
        e = ix.entries[i]
        score = _score(key, e.key)
        theirs = quantities(e.key)
        differs = []
        if mine and theirs and mine != theirs:
            a, b = set(mine), set(theirs)
            dims = {d for d, _ in a ^ b}
            for d in sorted(dims):
                ours_d = [q for q in theirs if q[0] == d]
                mine_d = [q for q in mine if q[0] == d]
                if ours_d and mine_d:  # a quantity both sides state, with different values
                    differs.append({"line": ", ".join(map(_show, mine_d)), "ours": ", ".join(map(_show, ours_d))})
            if differs:
                score -= DIFFERS_PENALTY
        if score < MIN_SCORE:
            continue
        relation = "differs" if differs else ("same_name" if e.key == key else "similar")
        cand = {"item_id": e.item_id, "pack_id": e.pack_id, "label": e.label, "source": e.source,
                "score": score, "relation": relation, "differs": differs}
        k = (e.item_id, e.pack_id)
        if k not in best or (score, -i) > (best[k]["score"], -best[k]["_i"]):
            cand["_i"] = i
            best[k] = cand
    ranked = sorted(best.values(), key=lambda c: (-c["score"], c["item_id"], c["pack_id"] or 0))[:MAX_SUGGESTIONS]
    for c in ranked:
        c.pop("_i", None)
    return ranked


# ------------------------------------------------------------------ learning


def remember_name(s: Session, tenant_id: str, *, supplier_id: int, name: str, item_id: int, pack_id: int | None,
                  actor: str, now: datetime) -> dict | None:
    """A person confirmed: this supplier's ``name`` is our item (and pack). Returns what changed
    (for the audit row), or None when it was already known exactly so."""
    key = name_key(name)
    if not key:
        raise InvalidReceiving("a remembered name cannot be empty")
    if pack_id is not None:
        p = s.get(ItemPack, pack_id)
        if p is None or p.tenant_id != tenant_id or p.item_id != item_id:
            raise InvalidReceiving("this pack belongs to another item")
    row = s.scalar(select(SupplierItemName).where(SupplierItemName.tenant_id == tenant_id,
                                                  SupplierItemName.supplier_id == supplier_id,
                                                  SupplierItemName.name_key == key))
    if row is None:
        row = SupplierItemName(tenant_id=tenant_id, supplier_id=supplier_id, name_key=key, name=name.strip()[:MAX_NAME],
                               item_id=item_id, pack_id=pack_id, confirmed_by=actor, confirmed_at=now)
        try:
            with s.begin_nested():
                s.add(row)
        except IntegrityError:  # someone confirmed the same name a moment ago: treat as existing
            row = s.scalar(select(SupplierItemName).where(SupplierItemName.tenant_id == tenant_id,
                                                          SupplierItemName.supplier_id == supplier_id,
                                                          SupplierItemName.name_key == key))
        else:
            return {"supplier": supplier_id, "name": row.name, "key": key, "item": item_id, "pack": pack_id,
                    "was": None}
    if (row.item_id, row.pack_id) == (item_id, pack_id):
        return None
    was = {"item": row.item_id, "pack": row.pack_id}
    row.item_id, row.pack_id, row.changed_by, row.changed_at = item_id, pack_id, actor, now
    s.flush()
    return {"supplier": supplier_id, "name": row.name, "key": key, "item": item_id, "pack": pack_id, "was": was}


def list_names(s: Session, tenant_id: str, supplier_id: int) -> list[dict]:
    if s.scalar(select(Supplier.id).where(Supplier.id == supplier_id, Supplier.tenant_id == tenant_id)) is None:
        raise NotFound("supplier not found")
    rows = s.scalars(select(SupplierItemName).where(SupplierItemName.tenant_id == tenant_id,
                                                    SupplierItemName.supplier_id == supplier_id)
                     .order_by(SupplierItemName.name_key))
    return [{"id": r.id, "name": r.name, "key": r.name_key, "item_id": r.item_id, "pack_id": r.pack_id,
             "confirmed_by": r.confirmed_by, "confirmed_at": r.confirmed_at.isoformat(),
             "changed_at": r.changed_at.isoformat() if r.changed_at else None} for r in rows]
