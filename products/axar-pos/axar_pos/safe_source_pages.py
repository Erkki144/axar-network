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
