"""SAFE source intake: private immutable original → editable candidate register.

No authority validation, activation, real readings or food-release decision.
Local extraction is optional; a scanned/unreadable file remains archived,
requiring an explicit reviewed transcription. Every candidate cites a line.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
from typing import Annotated, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import load_only
from cryptography.exceptions import InvalidTag
from . import auth, people_admin as pa, services
from .models import Location, SafeDocument, SafeFormRevision

MAX_BYTES = 8 * 1024 * 1024
MAX_B64 = (MAX_BYTES + 2) // 3 * 4
MAX_TEXT = 64000
MAX_REQUEST = MAX_B64 + 512 * 1024
Id = Annotated[str, Field(min_length=1,max_length=36)]
Short = Annotated[str, Field(max_length=200)]
Media = Literal["application/pdf","image/png","image/jpeg","text/plain","application/vnd.etsi.asic-e+zip","application/vnd.openxmlformats-officedocument.wordprocessingml.document","application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"]
Kind = Literal["temperature","check","text"]

class Upload(pa.Input):
    location_id: Annotated[int, Field(strict=True,ge=1)]
    title: Annotated[str,Field(min_length=1,max_length=200)]
    authority_reference: Short = ""
    filename: Annotated[str,Field(min_length=1,max_length=200)]
    media_type: Media
    content_b64: Annotated[str,Field(min_length=1,max_length=MAX_B64,repr=False)]
    transcription: Annotated[str,Field(max_length=MAX_TEXT,repr=False)] = ""

class Candidate(BaseModel):
    model_config = {"extra":"forbid"}
    source_line: Annotated[int,Field(strict=True,ge=1)]
    label: Annotated[str,Field(min_length=1,max_length=200)]
    kind: Kind
    unit: Annotated[str,Field(max_length=20)] = ""
    frequency: Short = ""
    limit_text: Short = ""

class Draft(pa.Input):
    expected_revision: Annotated[int,Field(strict=True,ge=1)]
    transcription: Annotated[str,Field(max_length=MAX_TEXT)] | None = Field(default=None,repr=False)
    fields: Annotated[list[Candidate],Field(max_length=200)]
    page_reviewed: Annotated[bool,Field(strict=True)] | None = None
    page_review_note: Annotated[str,Field(max_length=1000)] | None = None

class InvalidSource(services.DomainError):
    status_code=422
    code="invalid_safe_source"

def require_owner(who):
    if who.demo or who.kind!="admin" or not who.mfa or "owner" not in who.roles:
        raise services.Forbidden("SAFE source documents require an authenticated owner")

def canonical(data):
    return json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(",",":"))

def digest(raw):
    return hashlib.sha256(raw).hexdigest()

def content(body):
    try:
        raw=base64.b64decode(body.content_b64,validate=True)
    except (ValueError,binascii.Error):
        raise InvalidSource("invalid source encoding") from None
    if not 1<=len(raw)<=MAX_BYTES:
        raise InvalidSource("source exceeds archive limit")
    if body.media_type=="text/plain":
        try:raw.decode("utf-8")
        except UnicodeDecodeError:raise InvalidSource("text must be UTF-8") from None
    else:
        magic={"application/pdf":b"%PDF-","image/png":b"\x89PNG\r\n\x1a\n","image/jpeg":b"\xff\xd8\xff",
            "application/vnd.etsi.asic-e+zip":b"PK\x03\x04",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document":b"PK\x03\x04",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet":b"PK\x03\x04"}
        if not raw.startswith(magic[body.media_type]):
            raise InvalidSource("source format does not match file header")
    return raw

def extract(raw,media,transcription):
    if transcription.strip():
        return transcription.strip(),"manual_transcription_unverified"
    if media=="text/plain":
        text=raw.decode("utf-8")
        if len(text)>MAX_TEXT:return "","text_too_long"
        return text.strip(),"local_text"
    # Tool availability varies by installation. Never infer a clean plan from
    # a failed extraction, scanned PDF, or a truncated document. Only bounded
    # local text extraction; no external provider and no document execution.
    if media=="application/pdf" and shutil.which("pdftotext") and shutil.which("prlimit"):
        try:
            with tempfile.TemporaryFile() as output:
                subprocess.run([shutil.which("prlimit"),"--fsize=262144","--as=536870912","--cpu=6","--",
                    shutil.which("pdftotext"),"-layout","-","-"],input=raw,stdout=output,
                    stderr=subprocess.DEVNULL,timeout=8,check=True)
                output.seek(0)
                data=output.read(262145)
            if len(data)>262144:return "","text_too_long"
            text=data.decode("utf-8")
            if len(text)>MAX_TEXT:return "","text_too_long"
            if text.strip():return text.strip(),"local_pdf_text_unverified"
        except (OSError,subprocess.SubprocessError,UnicodeError):
            pass
    return "","transcription_needed"

def suggestions(text):
    """Conservative line-based candidate labels, never regulatory decisions."""
    rows=[]
    for n,line in enumerate(text.splitlines(),1):
        normalized=" ".join(line.split())
        folded=normalized.casefold()
        if len(normalized)<3:continue
        kind=None;unit=""
        if any(x in folded for x in ("temperatuur","°c")):
            kind="temperature";unit="°C"
        elif any(x in folded for x in ("puhast","desinfitseer","kahjur","hügieen","koolitus","kalibreer","hooldus")):
            kind="check"
        elif any(x in folded for x in ("külmik","sügavkülm","kuumhoid","jahutamine")):
            kind="text"
        elif any(x in folded for x in ("partii","allergeen","säiliv","kõlblik","parim enne","saateleht","jälgitav","mahakand")):
            kind="text"
        if kind:
            rows.append({"source_line":n,"label":normalized[:200],"kind":kind,"unit":unit,
                         "frequency":"","limit_text":""})
        if len(rows)>200:return [],"too_many_candidates"
    return rows,("suggestions_only" if rows else "manual_fields_needed")

def aad(row,part):
    return "safe-v1:"+row.tenant_id+":"+row.id+":"+part

def opened(box,row,part,value):
    try:return box.open(value,aad(row,part))
    except (ValueError,InvalidTag):
        raise services.Conflict("SAFE source integrity could not be verified") from None

def doc(s,who,document_id):
    require_owner(who)
    q=select(SafeDocument).where(SafeDocument.tenant_id==who.tenant_id,SafeDocument.id==document_id)
    d=s.scalar(q)
    if not d:raise services.NotFound("SAFE document not found")
    return d

def current(s,d):
    return s.scalar(select(SafeFormRevision).where(SafeFormRevision.tenant_id==d.tenant_id,
        SafeFormRevision.document_id==d.id).order_by(SafeFormRevision.revision.desc()).limit(1))

def metadata(d,box):
    return {"id":d.id,"location_id":d.location_id,"sha256":d.sha256,"media_type":d.media_type,
            "size_bytes":d.size_bytes,"created_at":d.created_at.isoformat(),
            **json.loads(opened(box,d,"meta",d.metadata_enc)),"authority_status":"recorded_not_verified"}

def revision_out(r,box):
    raw=opened(box,r,"draft",r.payload_enc)
    if digest(raw.encode())!=r.payload_hash:raise services.Conflict("SAFE draft integrity could not be verified")
    return {"revision":r.revision,"hash":r.payload_hash,"state":"draft",**json.loads(raw)}

def append(s,who,d,box,payload,revision,key,request_hash,now):
    raw=canonical(payload)
    r=SafeFormRevision(id=pa._uuid(),tenant_id=d.tenant_id,document_id=d.id,revision=revision,
        payload_hash=digest(raw.encode()),request_key=key,request_hash=request_hash,
        created_by=who.staff_id,created_at=now)
    r.payload_enc=box.seal(raw,aad(r,"draft"))
    s.add(r);s.flush()
    auth.audit(s,now,"safe.form_draft","ok",tenant_id=d.tenant_id,staff_id=who.staff_id,
        session_id=who.session_id,detail=f"document={d.id};revision={revision}")
    return r

def upload(s,who,body,box,now):
    require_owner(who)
    raw=content(body);sha=digest(raw)
    if not body.title.strip():raise InvalidSource("document title is required")
    if s.scalar(select(Location.id).where(Location.tenant_id==who.tenant_id,Location.id==body.location_id)
                .with_for_update()) is None:
        raise services.NotFound("location not found")
    req=digest(canonical({**body.model_dump(exclude={"content_b64","request_key"}),"sha256":sha}).encode())
    prev=s.scalar(select(SafeDocument).where(SafeDocument.tenant_id==who.tenant_id,
        SafeDocument.request_key==body.request_key))
    if prev:
        if prev.request_hash!=req:raise services.Conflict("source request key used for different document")
        return {"document":metadata(prev,box),"draft":revision_out(current(s,prev),box)}
    prev=s.scalar(select(SafeDocument).where(SafeDocument.tenant_id==who.tenant_id,
        SafeDocument.location_id==body.location_id,SafeDocument.sha256==sha))
    if prev:raise services.Conflict("this original is already archived for this location")
    text,origin=extract(raw,body.media_type,body.transcription)
    rows,status=suggestions(text)
    d=SafeDocument(id=pa._uuid(),tenant_id=who.tenant_id,location_id=body.location_id,sha256=sha,
        media_type=body.media_type,size_bytes=len(raw),request_key=body.request_key,request_hash=req,
        created_by=who.staff_id,created_at=now)
    d.metadata_enc=box.seal(canonical({"title":body.title.strip(),"filename":body.filename,
        "authority_reference":body.authority_reference.strip()}),aad(d,"meta"))
    d.original_enc=box.seal(base64.b64encode(raw).decode(),aad(d,"original"))
    s.add(d);s.flush()
    r=append(s,who,d,box,{"source_text":text,"extraction_origin":origin,"generation_status":status,"fields":rows},
        1,body.request_key,req,now)
    return {"document":metadata(d,box),"draft":revision_out(r,box)}

def listing(s,who,box,location_id):
    require_owner(who)
    q=select(SafeDocument).options(load_only(SafeDocument.id,SafeDocument.tenant_id,SafeDocument.location_id,SafeDocument.sha256,
        SafeDocument.media_type,SafeDocument.size_bytes,SafeDocument.created_at,SafeDocument.metadata_enc)).where(SafeDocument.tenant_id==who.tenant_id)
    if location_id is not None:q=q.where(SafeDocument.location_id==location_id)
    return [metadata(d,box) for d in s.scalars(q.order_by(SafeDocument.created_at.desc(),SafeDocument.id).limit(100))]

def detail(s,who,document_id,box):
    d=doc(s,who,document_id)
    return {"document":metadata(d,box),"draft":revision_out(current(s,d),box)}

def history(s,who,document_id,box):
    d=doc(s,who,document_id)
    return [revision_out(r,box) for r in s.scalars(select(SafeFormRevision).where(
        SafeFormRevision.tenant_id==d.tenant_id,SafeFormRevision.document_id==d.id)
        .order_by(SafeFormRevision.revision).limit(100))]

def original(s,who,document_id,box,now):
    d=doc(s,who,document_id)
    raw=base64.b64decode(opened(box,d,"original",d.original_enc),validate=True)
    if len(raw)!=d.size_bytes or digest(raw)!=d.sha256:raise services.Conflict("SAFE source digest mismatch")
    auth.audit(s,now,"safe.original_read","ok",tenant_id=d.tenant_id,staff_id=who.staff_id,
               session_id=who.session_id,detail=f"document={d.id}")
    return raw

def save_draft(s,who,document_id,body,box,now):
    d=doc(s,who,document_id)
    # Serialize edits on the existing mutable location row. The original
    # table itself remains SELECT/INSERT only even on PostgreSQL.
    if s.scalar(select(Location.id).where(Location.tenant_id==d.tenant_id,Location.id==d.location_id)
                .with_for_update()) is None:
        raise services.NotFound("location not found")
    values=body.model_dump(exclude={"request_key"})
    # Preserve the exact request fingerprint of older document drafts; new
    # optional page-review fields only participate when explicitly supplied.
    for key in ("page_reviewed","page_review_note"):
        if values[key] is None:values.pop(key)
    req=digest(canonical({"document":d.id,**values}).encode())
    prev=s.scalar(select(SafeFormRevision).where(SafeFormRevision.tenant_id==who.tenant_id,
        SafeFormRevision.request_key==body.request_key))
    if prev:
        if prev.request_hash!=req:raise services.Conflict("draft request key already used")
        return revision_out(prev,box)
    old=current(s,d)
    if old.revision!=body.expected_revision:raise services.Conflict("SAFE draft changed; refresh")
    data=revision_out(old,box)
    scope=data.get("page_scope")
    if scope is None and (body.page_reviewed is not None or body.page_review_note is not None):
        raise InvalidSource("PDF page review requires a page-selected draft")
    if scope is not None and body.transcription is not None and body.transcription.strip()!=data["source_text"]:
        raise InvalidSource("page evidence cannot be replaced by an edited transcription")
    text=data["source_text"] if body.transcription is None else body.transcription.strip()
    if body.transcription is not None and (text!=data["source_text"]):
        rows,status=suggestions(text)
        if body.fields:raise InvalidSource("changed transcription needs a fresh proposal before field edits")
        origin="manual_transcription_unverified"
    else:
        rows=[f.model_dump() for f in body.fields];status="user_reviewed_draft";origin=data["extraction_origin"]
        lines=text.splitlines()
        for row in rows:
            n=row["source_line"]
            if n>len(lines) or not lines[n-1].strip() or not row["label"].strip():
                raise InvalidSource("every draft field needs an existing source line")
            if row["kind"]=="temperature" and row["unit"]!="°C":
                raise InvalidSource("temperature draft requires explicit °C unit")
    payload={"source_text":text,"extraction_origin":origin,"generation_status":status,"fields":rows}
    if scope is not None:
        anchors={a["source_line"] for a in scope["anchors"]}
        if any(f["source_line"] not in anchors for f in rows):
            raise InvalidSource("page-selected fields require exact archived source anchors")
        note=(body.page_review_note or "").strip()
        if body.page_reviewed is True and (not rows or len(note)<3):
            raise InvalidSource("explicit page-scope review and rationale are required")
        approved=body.page_reviewed is True
        payload["generation_status"]="user_reviewed_draft" if approved else "page_selection_unreviewed"
        payload["page_scope"]={**scope,"review_status":"owner_reviewed_scope_not_authority_verified" if approved else "partial_source_unverified",
                               "review_note":note if approved else ""}
    r=append(s,who,d,box,payload,old.revision+1,body.request_key,req,now)
    return revision_out(r,box)
