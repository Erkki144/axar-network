"""Private, atomic reviewed source archive for the existing receipt workflow.

The caller supplies untrusted extraction and original opaque bytes. Verify the
digest on the server and keep exact bytes without rendering/executing them.
Only owner-confirmed base-unit delivery notes can become an ordinary draft.
The existing physical receipt checks and posting remain separate commands.
"""
import base64
import binascii
from datetime import date
import hashlib
import json
from typing import Annotated, Literal

from pydantic import Field, ValidationError
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError

from . import ai_gateway, ai_receiving, auth, inventory, services
from .models import Item, ReceivingSource, SupplierDocument

MAX_BYTES = 8 * 1024 * 1024
MAX_B64 = ((MAX_BYTES + 2) // 3) * 4
MAX_REQUEST = MAX_B64 + 2 * 1024 * 1024


class SourceUpload(ai_gateway.Input):
    review: ai_receiving.Prepare
    selection_hash: ai_receiving.Digest
    media_type: Literal["image/png", "image/jpeg", "application/pdf"]
    content_b64: Annotated[str, Field(min_length=1, max_length=MAX_B64, repr=False)]


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def decode(body):
    try:
        raw = base64.b64decode(body.content_b64, validate=True)
    except (ValueError, binascii.Error):
        raise ai_receiving.InvalidExtraction("invalid source encoding") from None
    if not 1 <= len(raw) <= MAX_BYTES:
        raise ai_receiving.InvalidExtraction("source file size exceeds the archive limit")
    # Magic bytes only, not a document safety/rendering certification. The
    # stored original is exposed as an attachment, never inline executable data.
    valid = {"image/png": raw.startswith(b"\x89PNG\r\n\x1a\n"),
             "image/jpeg": raw.startswith(b"\xff\xd8\xff"),
             "application/pdf": raw.startswith(b"%PDF-")}[body.media_type]
    if not valid:
        raise ai_receiving.InvalidExtraction("source format does not match file header")
    if hashlib.sha256(raw).hexdigest() != body.review.extraction.source_sha256:
        raise ai_receiving.InvalidExtraction("source digest does not match the reviewed document")
    return raw


def _number(doc):
    return doc.cancelled_doc_no or doc.doc_no


def _version(doc):
    return {"document_id":doc.id,"doc_no":_number(doc),"status":doc.status,
            "replaced_by_id":doc.replaced_by_id,"doc_date":doc.doc_date.isoformat()}


def _metadata(src, doc, path=None):
    origin=path[-1] if path else doc
    return {"document_id":doc.id,"status":doc.status,"source_document_id":origin.id,
            "source_doc_no":_number(origin),"source_status":origin.status,
            "source_scope":"current_document" if doc.id==origin.id else "earlier_version",
            "versions":[_version(x) for x in (path or [doc])],
            "source_sha256":src.source_sha256,"media_type":src.media_type,"size_bytes":src.size_bytes,
            "created_by":src.created_by,"created_at":src.created_at.isoformat(),
            "original_archived":True,"evidence":json.loads(src.evidence_json)}


def _docs(s, tenant):
    # Column query, not ORM document + line graphs; do not load source bytes
    # or thousands of document lines while searching an original.
    d=SupplierDocument
    return select(d.id,d.doc_no,d.cancelled_doc_no,d.doc_date,d.supplier_id,d.warehouse_id,
                  d.status,d.replaced_by_id).where(d.tenant_id==tenant)


def _paths(s, tenant, docs):
    """Batch reverse traversal of actual existing correction edges.

    At each depth two bounded queries; no per-document query fanout or
    cross-company linkage. Fail closed on ambiguous, cyclic or overlong
    lineage rather than guessing which original applies.
    """
    pending={d.id:[d] for d in docs}
    found={}
    for _ in range(32):
        if not pending:return found
        tail={p[-1].id for p in pending.values()}
        sources={r.document_id:r for r in s.execute(select(ReceivingSource.document_id,
                    ReceivingSource.source_sha256,ReceivingSource.media_type).where(
                    ReceivingSource.tenant_id==tenant,ReceivingSource.document_id.in_(tail)))}
        for key,path in list(pending.items()):
            if path[-1].id in sources:
                found[key]=(sources[path[-1].id],path)
                del pending[key]
        if not pending:return found
        tail={p[-1].id for p in pending.values()}
        parents={}
        for d in s.execute(_docs(s,tenant).where(SupplierDocument.replaced_by_id.in_(tail))):
            if d.replaced_by_id in parents:
                raise services.Conflict("ambiguous receiving source correction lineage")
            parents[d.replaced_by_id]=d
        for key,path in list(pending.items()):
            parent=parents.get(path[-1].id)
            if parent is None:
                del pending[key];continue
            if parent.id in {d.id for d in path}:
                raise services.Conflict("cyclic receiving source correction lineage")
            path.append(parent)
    if pending:
        raise services.Conflict("receiving source correction lineage too long")
    return found


def by_document(s, who, settings, document_id):
    ai_gateway.require_owner(who, settings)
    doc=s.execute(_docs(s,who.tenant_id).where(SupplierDocument.id==document_id)).one_or_none()
    if doc is None:raise services.NotFound("source document not found")
    pair=_paths(s,who.tenant_id,[doc]).get(doc.id)
    if pair is None:raise services.NotFound("source document not found")
    hint,path=pair
    src=s.scalar(select(ReceivingSource).where(ReceivingSource.tenant_id==who.tenant_id,
                 ReceivingSource.document_id==hint.document_id))
    if src is None:raise services.NotFound("source document not found")
    return src,doc,path


def metadata(s, who, settings, document_id):
    return _metadata(*by_document(s,who,settings,document_id))


def search(s, who, settings, doc_no):
    ai_gateway.require_owner(who,settings)
    q=doc_no.strip()
    if not q:raise ai_receiving.InvalidExtraction("enter the original document number")
    docs=s.execute(_docs(s,who.tenant_id).where(or_(SupplierDocument.doc_no==q,
                   SupplierDocument.cancelled_doc_no==q)).order_by(
                   SupplierDocument.doc_date.desc(),SupplierDocument.id).limit(101)).all()
    paths=_paths(s,who.tenant_id,docs[:100])
    rows=[]
    for d in docs[:100]:
        if d.id not in paths:continue
        src,path=paths[d.id];origin=path[-1]
        rows.append({"document_id":d.id,"source_document_id":origin.id,
                     "source_doc_no":_number(origin),
                     "source_scope":"current_document" if origin.id==d.id else "earlier_version",
                     "source_sha256":src.source_sha256,"media_type":src.media_type,
                     "doc_no":_number(d),"doc_date":d.doc_date.isoformat(),"supplier_id":d.supplier_id,
                     "warehouse_id":d.warehouse_id,"status":d.status})
    return {"rows":rows,"truncated":len(docs)>100}


def original(s, who, settings, document_id):
    src, doc, path = by_document(s, who, settings, document_id)
    raw=src.content
    if len(raw)!=src.size_bytes or hashlib.sha256(raw).hexdigest()!=src.source_sha256:
        raise services.Conflict("source integrity check failed")
    return raw,src.media_type


def archive(s, who, settings, body, draft_schema):
    ai_gateway.require_owner(who, settings)
    raw = decode(body)
    review = body.review
    digest = review.extraction.source_sha256
    request_hash = hashlib.sha256(canonical({"review": review.model_dump(), "selection_hash":body.selection_hash, "media_type": body.media_type}).encode()).hexdigest()

    def existing():
        row = s.execute(select(ReceivingSource, SupplierDocument).join(
            SupplierDocument, (SupplierDocument.id == ReceivingSource.document_id) &
            (SupplierDocument.tenant_id == ReceivingSource.tenant_id)).where(
            ReceivingSource.tenant_id == who.tenant_id, ReceivingSource.source_sha256 == digest)).one_or_none()
        if row is not None:
            src, doc = row
            if src.request_hash != request_hash:
                raise services.Conflict("this original is already linked to a different reviewed document")
            return _metadata(src, doc)
        return None

    known = existing()
    if known is not None:
        return known, False
    prepared = ai_receiving.prepare(s, who, settings, review)
    d = prepared["draft"]
    if prepared["selection_hash"] != body.selection_hash:
        raise services.Conflict("selected goods changed; review them again")
    try:
        draft_schema.model_validate(d)
    except ValidationError:
        raise ai_receiving.InvalidExtraction("reviewed draft violates receiving limits") from None
    items = {it.id: it for it in s.scalars(select(Item).where(Item.tenant_id == who.tenant_id,
            Item.id.in_([ln["item_id"] for ln in d["lines"]])).order_by(Item.id).with_for_update()
            .execution_options(populate_existing=True))}
    # Recheck after locking the selected items; don't silently turn archived or
    # renamed data into a new association after the person inspected the preview.
    if len(items) != len({ln["item_id"] for ln in d["lines"]}) or prepared != ai_receiving.prepare(s, who, settings, review):
        raise services.Conflict("selected goods changed; review the source again")
    selection = prepared["selection"]
    now = settings.clock()
    learned_changes=[]

    def link(doc):
        src = ReceivingSource(document_id=doc.id, tenant_id=who.tenant_id, source_sha256=digest,
            request_hash=request_hash, media_type=body.media_type, size_bytes=len(raw), content=raw,
            evidence_json=canonical({"review": review.model_dump(), "selection": selection,
                                     "draft": d, "learned_changes":learned_changes, "extraction_origin": "caller_supplied_reviewed"}),
            created_by=who.staff_id, created_at=now)
        s.add(src)
        s.flush()
        # Bounded audit: the entire source and the actual choice are in the
        # linked append-only record, never in the HTTP or auth-event log.
        auth.audit(s, now, "stock.source_archived", "ok", tenant_id=who.tenant_id, staff_id=who.staff_id,
                   session_id=who.session_id, device_id=who.device_id,
                   detail=canonical({"document": doc.id, "sha256": digest, "size_bytes": len(raw)}))
        for idx,change in enumerate(learned_changes,1):
            # The full old/new mapping is preserved in the immutable source
            # evidence; bounded audit points to the exact change.
            auth.audit(s, now, "stock.supplier_name_learned", "ok", tenant_id=who.tenant_id,
                       staff_id=who.staff_id, session_id=who.session_id, device_id=who.device_id,
                       detail=canonical({"document":doc.id,"change_index":idx,"supplier":change["supplier"],
                                         "item":change["item"],"was":change["was"]}))

    try:
        doc = inventory.create_document(s, who.tenant_id, supplier_id=d["supplier_id"],
            warehouse_id=d["warehouse_id"], doc_type=d["doc_type"], doc_no=d["doc_no"],
            doc_date=date.fromisoformat(d["doc_date"]), lines=[inventory.DocLine(**ln) for ln in d["lines"]],
            freight_cents=d["freight_cents"], review=True, paper_net_cents=d["paper_net_cents"],
            actor=who.staff_id, now=now, before_commit=link,on_learned=learned_changes.append)
    except (inventory.DuplicateDocument, IntegrityError):
        s.rollback()
        # Both source uniqueness and document uniqueness participate in one
        # transaction. A lost acknowledgement or concurrent same request replays
        # the same draft; a different request cannot steal the source.
        known = existing()
        if known is not None:
            return known, False
        raise services.Conflict("source or document is already registered") from None
    return metadata(s, who, settings, doc.id), True
