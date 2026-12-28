"""Bounded private PDF review window. Extracted text is not an approved plan."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time

from . import safe_documents as sd

MAX_PAGES = 8
MAX_PAGE_BYTES = 65536
MAX_PAGE_TEXT = 16000
MAX_WINDOW_SECONDS = 12
EXTRACTOR = "poppler-layout-page-v1"


def _read(tool, args, raw, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return None, "budget_exhausted"
    executable = shutil.which(tool)
    limiter = shutil.which("prlimit")
    if not executable or not limiter:
        return None, "reader_unavailable"
    try:
        with tempfile.TemporaryFile() as output:
            subprocess.run([limiter, f"--fsize={MAX_PAGE_BYTES+1}", "--as=536870912", "--cpu=6", "--",
                            executable, *args], input=raw, stdout=output, stderr=subprocess.DEVNULL,
                           timeout=min(remaining, 8), check=True, env={**os.environ, "LC_ALL":"C"})
            output.seek(0)
            data = output.read(MAX_PAGE_BYTES+1)
        if len(data) > MAX_PAGE_BYTES:
            return None, "page_too_large"
        return data.decode("utf-8"), None
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None, "extraction_failed"


def inspect_pdf(raw: bytes, start: int, count: int) -> dict:
    if not (type(start) is int and type(count) is int and start >= 1 and 1 <= count <= MAX_PAGES):
        raise sd.InvalidSource("choose a valid PDF page window")
    result = {"source_sha256":sd.digest(raw), "extractor":EXTRACTOR,
              "start_page":start, "requested_count":count, "page_count":None,
              "pages":[], "next_page":None, "status":"metadata_unavailable", "review_required":True}
    deadline = time.monotonic()+MAX_WINDOW_SECONDS
    info, error = _read("pdfinfo", ["-"], raw, deadline)
    if error:
        result["status"] = error
        return result
    found = re.search(r"^Pages:\s*(\d+)\s*$", info, re.MULTILINE)
    if not found or not 1 <= int(found[1]) <= 10000:
        return result
    total = int(found[1]); result["page_count"] = total
    if start > total:
        raise sd.InvalidSource("page window is outside the original document")
    end = min(total, start+count-1)
    for number in range(start, end+1):
        page = {"page":number, "status":"text_unverified", "text":"", "text_sha256":None,
                "candidates":[], "candidate_status":"not_generated"}
        parsed,error = _read("pdftotext",["-f",str(number),"-l",str(number),"-layout","-enc","UTF-8","-","-"],raw,deadline)
        if parsed is None:
            page["status"] = error
        else:
            # Keep all page-local line numbering except end-of-page separator.
            value = parsed.rstrip("\f")
            if len(value)>MAX_PAGE_TEXT:
                page["status"] = "page_too_large"
            elif not value.strip():
                page["status"] = "manual_transcription_needed"
            else:
                page["text"] = value
                page["text_sha256"] = sd.digest(value.encode("utf-8"))
                candidates,status = sd.suggestions(value)
                page["candidate_status"] = status
                page["candidates"] = candidates
        result["pages"].append(page)
    result["next_page"] = end+1 if end<total else None
    result["status"] = "window_unverified" if all(p["status"]=="text_unverified" and p["candidate_status"]!="too_many_candidates" for p in result["pages"]) else "window_needs_manual_review"
    return result

# Selected page excerpts become an immutable *draft* through the same revision
# chain. The client supplies anchors only, never OCR text or measurements.
from typing import Annotated
from pydantic import BaseModel, Field
from sqlalchemy import select
from . import services
from .models import Location, SafeFormRevision

Hash = Annotated[str,Field(pattern=r"^[a-f0-9]{64}$")]
PageNumber = Annotated[int,Field(strict=True,ge=1,le=10000)]

class LineAnchor(BaseModel):
    model_config={"extra":"forbid"}
    page: PageNumber
    line: Annotated[int,Field(strict=True,ge=1,le=MAX_PAGE_TEXT)]
    page_text_sha256: Hash

class PageSelection(sd.pa.Input):
    expected_revision: Annotated[int,Field(strict=True,ge=1)]
    expected_hash: Hash
    source_sha256: Hash
    start_page: PageNumber
    count: Annotated[int,Field(strict=True,ge=1,le=MAX_PAGES)]
    replace_existing: Annotated[bool,Field(strict=True)] = False
    selected: Annotated[list[LineAnchor],Field(min_length=1,max_length=200)]


def request_hash(document_id,body):
    return sd.digest(sd.canonical({"action":"page_selection","document":document_id,
        **body.model_dump(exclude={"request_key"})}).encode())


def _previous(s,who,body,req,box):
    prior=s.scalar(select(SafeFormRevision).where(SafeFormRevision.tenant_id==who.tenant_id,
        SafeFormRevision.request_key==body.request_key))
    if prior:
        if prior.request_hash!=req:raise services.Conflict("draft request key already used")
        return sd.revision_out(prior,box)
    return None


def prepare_selection(s,who,document_id,body,box,now):
    d=sd.doc(s,who,document_id)
    if d.media_type!="application/pdf" or d.sha256!=body.source_sha256:
        raise sd.InvalidSource("selected pages must reference the exact archived PDF")
    prior=_previous(s,who,body,request_hash(d.id,body),box)
    if prior is not None:return prior,None
    return None,sd.original(s,who,document_id,box,now)


def selected_evidence(raw,body):
    result=inspect_pdf(raw,body.start_page,body.count)
    if result["source_sha256"]!=body.source_sha256 or result["page_count"] is None:
        raise sd.InvalidSource("exact PDF page evidence is unavailable")
    by_page={p["page"]:p for p in result["pages"]}
    chosen=[];seen=set()
    for a in body.selected:
        p=by_page.get(a.page)
        if not p or p["status"]!="text_unverified" or p["text_sha256"]!=a.page_text_sha256:
            raise services.Conflict("source page changed or is unreadable; review it again")
        candidate=next((c for c in p["candidates"] if c["source_line"]==a.line),None)
        if candidate is None or (a.page,a.line) in seen:
            raise sd.InvalidSource("select each proposed source line only once")
        seen.add((a.page,a.line))
        chosen.append((a,p["text"].splitlines()[a.line-1],candidate))
    chosen.sort(key=lambda t:(t[0].page,t[0].line))
    return result,chosen


def persist_selection(s,who,document_id,body,extracted,box,now):
    d=sd.doc(s,who,document_id)
    if d.media_type!="application/pdf" or d.sha256!=body.source_sha256:
        raise sd.InvalidSource("selected pages must reference the exact archived PDF")
    if s.scalar(select(Location.id).where(Location.tenant_id==d.tenant_id,Location.id==d.location_id).with_for_update()) is None:
        raise services.NotFound("location not found")
    req=request_hash(d.id,body)
    prior=_previous(s,who,body,req,box)
    if prior is not None:return prior
    current=sd.current(s,d);old=sd.revision_out(current,box)
    if current.revision!=body.expected_revision or current.payload_hash!=body.expected_hash:
        raise services.Conflict("SAFE draft changed; refresh")
    result,chosen=extracted
    scope=old.get("page_scope")
    if scope is None:
        if not body.replace_existing:raise sd.InvalidSource("explicitly start a page-selected revision; previous draft remains in history")
        anchors=[];lines=[];fields=[]
    else:
        if body.replace_existing:raise sd.InvalidSource("append selected pages without replacing page draft edits")
        if scope["source_sha256"]!=d.sha256 or scope["page_count"]!=result["page_count"]:
            raise services.Conflict("source page count changed; review again")
        anchors=list(scope["anchors"]);lines=old["source_text"].splitlines();fields=list(old["fields"])
    existed={(a["page"],a["line"]):a for a in anchors}
    added=0
    for a,line,candidate in chosen:
        key=(a.page,a.line)
        if key in existed:
            if existed[key]["page_text_sha256"]!=a.page_text_sha256:
                raise services.Conflict("previously selected page changed; review again")
            continue
        lines.append(line);n=len(lines)
        anchors.append({"source_line":n,"page":a.page,"line":a.line,"page_text_sha256":a.page_text_sha256,"extractor":result["extractor"]})
        fields.append({**candidate,"source_line":n});added+=1
    source_text="\n".join(lines)
    if not added:raise sd.InvalidSource("no new source lines selected")
    if len(anchors)>200 or len(fields)>200 or len(source_text)>sd.MAX_TEXT:
        raise sd.InvalidSource("this source selection exceeds the draft evidence limit")
    payload={"source_text":source_text,"extraction_origin":"local_pdf_page_selection_unverified",
        "generation_status":"page_selection_unreviewed","fields":fields,
        "page_scope":{"source_sha256":d.sha256,"page_count":result["page_count"],"anchors":anchors,
                      "review_status":"partial_source_unverified","review_note":""}}
    saved=sd.append(s,who,d,box,payload,current.revision+1,body.request_key,req,now)
    return sd.revision_out(saved,box)
