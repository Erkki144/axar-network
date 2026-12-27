"""MS1g: reconstruct an oversized classification proof from immutable evidence.

The proof is supplemental analytical evidence, not a financial transaction.
The original journal precommitted the paths before the payload was trimmed.
No current category, device assertion alone or receipt number guess may
retroactively classify a central receipt.

Verification is read-only. Application appends separate evidence after
verification in the same transaction.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from sqlalchemy import case, or_, select

from . import journal, reporting_groups, services
from .models import Device, DeviceInbox, DeviceJournalEntry, Sale, SaleGroupProof, SaleGroupReceiptProof, SyncOutbox

MAX_LINES = 200
# Max 200 x 64 names x 100 Unicode codepoints (4 UTF-8 bytes), plus
# bounded IDs, JSON punctuation and escaping. Compact dictionary on the wire.
MAX_PROOF_BYTES = 6_000_000
_WIRE_FIELDS = {"id", "stream", "seq", "type", "entity", "summary", "at", "prev_hash", "hash"}
_HEX = re.compile(r"[0-9a-f]{64}")
_ULID = re.compile(r"[0-9A-HJKMNP-TV-Z]{26}")
_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


class InvalidProof(services.DomainError):
    status_code = 422
    code = "invalid_group_proof"


def _invalid():
    # Do not expose receipt content or other tenants' existence.
    raise InvalidProof("classification cannot be proved from the original receipt")


def _timestamp_valid(value):
    try:
        dt = datetime.fromisoformat(value)
        return dt.tzinfo is not None and dt.isoformat() == value
    except (ValueError, TypeError):
        return False


def _wire_valid(w):
    return (isinstance(w, dict) and set(w) == _WIRE_FIELDS
            and all(isinstance(w[k], str) for k in _WIRE_FIELDS - {"seq"})
            and type(w["seq"]) is int and 1 <= w["seq"] <= 2**31 - 1
            and _ULID.fullmatch(w["id"]) and _UUID.fullmatch(w["entity"])
            and w["type"] == "sale" and len(w["at"]) <= 64 and _timestamp_valid(w["at"])
            and len(w["stream"]) <= 64
            and all(_HEX.fullmatch(w[k]) for k in ("summary", "prev_hash", "hash")))


def _paths(s, tenant_id, raw, count):
    if (not isinstance(raw, dict) or set(raw) != {"paths", "lines"}
            or not isinstance(raw["paths"], list) or not 1 <= len(raw["paths"]) <= count
            or not isinstance(raw["lines"], list) or len(raw["lines"]) != count):
        _invalid()
    parsed = [reporting_groups.normalized(p) for p in raw["paths"]]
    if any(p is None for p in parsed) or len(set(parsed)) != len(parsed):
        _invalid()
    refs = raw["lines"]
    if any(i is not None and (type(i) is not int or not 0 <= i < len(parsed)) for i in refs):
        _invalid()
    if {i for i in refs if i is not None} != set(range(len(parsed))):
        _invalid()
    # Existing validator additionally checks tenant membership, including archived
    # groups. It intentionally does not compare the mutable label or ancestry.
    paths = reporting_groups.received(s, tenant_id, raw, count)
    if paths != [parsed[i] if i is not None else None for i in refs]:
        _invalid()
    return paths


def prepare(s, tenant_id, device_id, entry_id):
    """Build proof only for a local, acknowledged sale whose metadata was omitted."""
    row = s.scalar(select(SyncOutbox).where(
        SyncOutbox.tenant_id == tenant_id, SyncOutbox.device_id == device_id,
        SyncOutbox.entry_id == entry_id, SyncOutbox.entry_type == "sale",
        SyncOutbox.status.in_(("acked", "quarantined"))))
    if row is None or "reporting_group_paths" in json.loads(row.payload):
        return None
    e = s.scalar(select(DeviceJournalEntry).where(
        DeviceJournalEntry.tenant_id == tenant_id, DeviceJournalEntry.id == entry_id,
        DeviceJournalEntry.stream_id == f"device:{device_id}", DeviceJournalEntry.entry_type == "sale"))
    if e is None or e.seq != row.seq or journal._sha(row.payload) != row.payload_hash:
        return None
    sale = s.scalar(select(Sale).where(Sale.tenant_id == tenant_id, Sale.id == e.entity_id))
    if sale is None or not 1 <= len(sale.lines) <= MAX_LINES:
        return None
    if not any(ln.reporting_group_path is not None for ln in sale.lines):
        return None
    if any(ln.reporting_group_source != ("receipt" if ln.reporting_group_path is not None else None)
           for ln in sale.lines):
        return None
    summary = journal.sale_summary(sale, sale.lines)
    if journal._sha(journal._canonical(summary)) != e.summary_hash:
        return None
    wire = journal.entry_wire(e)
    if not journal.wire_hash_ok(wire):
        return None
    return {"entry": wire, "receipt_no": sale.receipt_no,
            "groups": reporting_groups.wire(sale.lines)}


def verify(s, tenant_id, device_id, proof):
    """Return (original inbox, original sale, [(immutable line id, path)]).

    Reconstruct the *whole* precommitted summary, including every immutable
    amount and line, using central records rather than trusting supplied
    values. Only the local receipt id/number (not a central foreign key)
    and the omitted path dictionary are provided by the original device.
    No database writes; caller must use an authenticated enrolled device.
    """
    if (not isinstance(proof, dict) or set(proof) != {"entry", "receipt_no", "groups"}
            or not _wire_valid(proof["entry"]) or type(proof["receipt_no"]) is not int
            or not 1 <= proof["receipt_no"] <= 2**31 - 1):
        _invalid()
    w = proof["entry"]
    if w["stream"] != f"device:{device_id}" or not journal.wire_hash_ok(w):
        _invalid()
    inbox = s.scalar(select(DeviceInbox).where(
        DeviceInbox.tenant_id == tenant_id, DeviceInbox.device_id == device_id,
        DeviceInbox.seq == w["seq"], DeviceInbox.entry_id == w["id"],
        DeviceInbox.entry_type == "sale", DeviceInbox.entry_hash == w["hash"],
        DeviceInbox.status.in_(("accepted", "resolved"))).order_by(DeviceInbox.id).with_for_update())
    if inbox is None or not inbox.sale_id or journal._sha(inbox.payload) != inbox.payload_hash:
        _invalid()
    d = s.scalar(select(Device).where(Device.tenant_id == tenant_id, Device.id == device_id)
                 .with_for_update().execution_options(populate_existing=True))
    if d is None or d.revoked_at is not None or d.register_id is None:
        _invalid()
    payload = json.loads(inbox.payload)
    if "reporting_group_paths" in payload:
        _invalid()
    sale = s.scalar(select(Sale).where(Sale.tenant_id == tenant_id, Sale.id == inbox.sale_id,
                                      Sale.register_id == d.register_id,
                                      Sale.idempotency_key == f"edge:{w['id']}"))
    if (sale is None or sale.device_id != device_id or sale.register.location_id != d.location_id
            or sale.register.code != payload.get("register_code") or not 1 <= len(sale.lines) <= MAX_LINES):
        _invalid()
    lines = sorted(sale.lines, key=lambda ln: ln.line_no)
    if any(ln.tenant_id != tenant_id or ln.reporting_group_path is not None
           or ln.reporting_group_source is not None for ln in lines):
        _invalid()
    if [ln.line_no for ln in lines] != list(range(1, len(lines) + 1)):
        _invalid()
    paths = _paths(s, tenant_id, proof["groups"], len(lines))
    summary = journal.sale_summary(sale, lines)
    summary.update(id=w["entity"], receipt_no=proof["receipt_no"],
                   reporting_groups=[[ln.line_no, path, "receipt" if path is not None else None]
                                     for ln, path in zip(lines, paths)])
    if journal._sha(journal._canonical(summary)) != w["summary"]:
        _invalid()
    return inbox, sale, [(ln.id, path) for ln, path in zip(lines, paths) if path is not None]


def accept(s, tenant_id, device_id, proof, now):
    """Idempotent receipt of complete evidence. The inbox lock serializes
    competing submissions; all rows are appended together or none are."""
    inbox, sale, paths = verify(s, tenant_id, device_id, proof)
    digest = proof["entry"]["summary"]
    wire = journal._canonical(proof["entry"])
    parent = s.scalar(select(SaleGroupReceiptProof).where(
        SaleGroupReceiptProof.tenant_id == tenant_id, SaleGroupReceiptProof.inbox_id == inbox.id))
    prior = list(s.scalars(select(SaleGroupProof).where(
        SaleGroupProof.tenant_id == tenant_id, SaleGroupProof.sale_line_id.in_([ln.id for ln in sale.lines]))))
    if parent is not None or prior:
        if (parent is None or parent.wire != wire or parent.local_receipt_no != proof["receipt_no"]
                or parent.summary_hash != digest
                or {(p.sale_line_id, p.path, p.inbox_id) for p in prior}
                != {(lid, path, inbox.id) for lid, path in paths}):
            _invalid()
    else:
        s.add(SaleGroupReceiptProof(inbox_id=inbox.id, tenant_id=tenant_id, wire=wire,
                                    local_receipt_no=proof["receipt_no"], summary_hash=digest, received_at=now))
        s.flush()
        s.add_all(SaleGroupProof(sale_line_id=lid, tenant_id=tenant_id, inbox_id=inbox.id, path=path)
                  for lid,path in paths)
    answer = {"entry_id": inbox.entry_id, "summary_hash": digest, "status": "accepted"}
    s.commit()
    return answer


def send_over_http(url):
    from .edge_sync import connector, TIMEOUT_S
    connect, prefix = connector(url, TIMEOUT_S)

    def send(token, proof):
        body = journal._canonical(proof).encode("utf-8")
        if len(body) > MAX_PROOF_BYTES:
            return 413, None
        conn = connect()
        try:
            conn.request("POST", prefix + "/api/v1/sync/group-proof", body,
                         {"Content-Type": "application/json", "X-Device-Token": token})
            answer = conn.getresponse()
            raw = answer.read(4096)
            return answer.status, json.loads(raw) if answer.status == 200 else None
        finally:
            conn.close()
    return send


def deliver_one(factory, tenant_id, device_id, token, send, now):
    """At most one supplement after the money queue. A lost reply leaves a
    durable retry; rejected metadata never changes the monetary outbox state."""
    with factory() as s:
        if s.scalar(select(SyncOutbox.entry_id).where(
            SyncOutbox.tenant_id == tenant_id, SyncOutbox.device_id == device_id,
            SyncOutbox.status.in_(("pending", "rejected"))).limit(1)):
            return False
        row = s.scalar(select(SyncOutbox).where(
            SyncOutbox.tenant_id == tenant_id, SyncOutbox.device_id == device_id,
            SyncOutbox.entry_type == "sale", SyncOutbox.status.in_(("acked", "quarantined")),
            or_(SyncOutbox.group_proof_status.is_(None), SyncOutbox.group_proof_status == "pending"),
            SyncOutbox.payload.not_like('%"reporting_group_paths":%'),
            or_(SyncOutbox.group_proof_next_at.is_(None), SyncOutbox.group_proof_next_at <= now))
            .order_by(case((SyncOutbox.group_proof_status == "pending", 0), else_=1), SyncOutbox.seq).limit(1))
        if row is None:
            return False
        entry_id = row.entry_id
        proof = prepare(s, tenant_id, device_id, entry_id)
        if proof is None:
            # Legacy or damaged local evidence cannot be invented. This is
            # distinct from receiving a central acknowledgement.
            row.group_proof_status = "unavailable"
            s.commit()
            return False
    try:
        status, answer = send(token, proof)
    except Exception:
        status, answer = 0, None
    acknowledged = (status == 200 and isinstance(answer, dict)
                    and answer == {"entry_id": entry_id, "summary_hash": proof["entry"]["summary"],
                                   "status": "accepted"})
    with factory() as s:
        row = s.scalar(select(SyncOutbox).where(
            SyncOutbox.tenant_id == tenant_id, SyncOutbox.device_id == device_id,
            SyncOutbox.entry_id == entry_id).with_for_update())
        if row is not None and row.group_proof_status in (None, "pending"):
            if acknowledged:
                row.group_proof_status, row.group_proof_next_at = "acked", None
            else:
                row.group_proof_next_at = now + timedelta(minutes=5)
            s.commit()
    return acknowledged


def stored_proof(s, tenant_id, inbox_id):
    """Machine-readable reconstruction for independent audit. Read-only,
    scoped to the original inbox; no permission to accept a new proof."""
    receipt = s.scalar(select(SaleGroupReceiptProof).where(
        SaleGroupReceiptProof.tenant_id == tenant_id, SaleGroupReceiptProof.inbox_id == inbox_id))
    if receipt is None:
        return None
    inbox = s.scalar(select(DeviceInbox).where(DeviceInbox.tenant_id == tenant_id, DeviceInbox.id == inbox_id))
    sale = s.scalar(select(Sale).where(Sale.tenant_id == tenant_id, Sale.id == inbox.sale_id))
    paths = {p.sale_line_id:p.path for p in s.scalars(select(SaleGroupProof).where(
        SaleGroupProof.tenant_id == tenant_id, SaleGroupProof.inbox_id == inbox_id))}
    # Original dictionary order is first use in the original line sequence.
    dictionary, indexes, refs = [], {}, []
    for line in sale.lines:
        path = paths.get(line.id)
        if path is None:
            refs.append(None)
            continue
        if path not in indexes:
            indexes[path] = len(dictionary)
            dictionary.append(json.loads(path))
        refs.append(indexes[path])
    return {"entry": json.loads(receipt.wire), "receipt_no": receipt.local_receipt_no,
            "groups": {"paths": dictionary, "lines": refs}}
