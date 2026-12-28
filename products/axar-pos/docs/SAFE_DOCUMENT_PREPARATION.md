# AXAR SAFE, slice 1A — source → candidate register

References #33/#60, owner request 2026-12-28. This is preparation, NOT a
published plan, food-safety monitoring, regulatory approval, or legal
signature validation.

## Data path

1. Authenticated owner (MFA, admin realm) selects the existing location.
2. Upload original up to 8 MiB: UTF-8 TXT, PDF, PNG/JPEG, DOCX/XLSX or
   ASiC-E/BDOC. ZIP-like sources are opaque, not expanded or interpreted.
   Preserve exact original, SHA-256, byte length, media and encrypted title,
   filename and declared authority reference. The latter is not verified.
   Duplicate source per location and request-key conflicts are explicit.
3. Local text from TXT and, when available, bounded local Poppler
   `pdftotext` using `prlimit`. No provider call, unbounded decompression,
   or inline rendering of the original. Scanned/Office/signed files or
   unavailable/failed text reading require user transcription. File header
   check is not malware scanning or signature validation.
4. Deterministic conservative line matching proposes field types (temperature,
   check, text) and cites the original extracted line number. No frequency
   or critical limit is fabricated. Candidate count and extracted text are
   bounded. User must compare with the original; generation is not complete
   hazard analysis. Save edited labels, kind, unit, frequency and limit
   descriptions as new immutable draft revision with exact source reference,
   or provide changed transcription and regenerate new candidates. Old
   revisions and original remain. Read history/download under same owner
   gate; list latest 100, history currently first 100 (pagination pending).
5. Preview blank register fields disabled: no real readings, publication,
   staff assignment, business alerts, stock movement or actual approval.
   Next slice must publish only an exact reviewed version and enforce
   configured typed measurements, frequency, scope and exception decisions.

## Storage/authority

New `safe_documents` and `safe_form_revisions` (0097) use tenant-location
and tenant-document FK, unique request/digest and revision constraints,
existing SecretBox encryption with per-record purpose AAD, RLS/grant and
append-only ORM guard. All originals download as attachment, never inline;
no browser cache, no generic document bytes in lost-form map. Audit original
retrieval, upload and each draft revision. Do not copy into POS, PEOPLE,
general search or public repositories. No actual rights granted. Initial
owner-only administrative flow is intentionally narrower than future SAFE
roles; add separate plan approval/check recording/review/export capabilities
with exact site scope. Retention and key rotation/backup restore,
large-file streaming/archive pagination, malware handling and verification
of authority evidence must be tested before real deployment.

## Next ordered slices

- SAFE-1B: document/version associations (official decision and appendices,
  multiple sites, attachment types/expiry), extraction improvement with
  local OCR and document-page provenance; optional owner-reviewed AI only
  via approved provider. Never send real documents by default.
- SAFE-1C: approved site/process plan and named versioned form schema.
  Human qualified review validates all source requirements, actual limits,
  frequency/schedule, responsible roles, applicable equipment, evidence
  requirements and corrective actions. Change creates a new version.
- SAFE-1D mobile shift checklist and saved actual typed observations
  (event ID, business date, real time, staff/site/equipment, exact schema),
  daily dashboard, overdue/unknown and manager review. No assumed values.
- SAFE-2 deviations and inventory holds/dispositions/lot traceability.
- SAFE-3 durable offline authorized sync; SAFE-4 inspection evidence and
  independent complete workflow audit. Keep PTA/food-safety expert review,
  source-specific hazard analysis and owner approval before rollout.

No financial or stock invariant changes. I10 authorization/scope and I09
evidence/history are implicated: exact original download, tenant and realm
separation, current owner gate, append-only revision & stale edit guard,
body bounds, unknown never means approved. Synthetic tests only.

## Bounded PDF review windows (S3a, F173)

Owner's archived original can be inspected as successive windows of up to
8 pages, independent of the old whole-document 64k text/200-field ceiling.
The reader checks the archived SHA-256 and exact bytes, commits only the
existing original-read audit, then reads each page locally outside that
transaction. Total reader time is bounded; page output and candidate counts
are capped. Page numbering, page-local lines, extractor identifier and
extracted page-text SHA-256 are returned. Empty/unreadable/oversized pages
are explicitly incomplete, not zero checks or a valid empty plan; use a
verified transcription if necessary. Candidate frequency and limit remain
blank. The source window is private, not cached, not a document approval,
not a saved form or a published plan. Browser navigation is read-only and
preserves the current draft. Next, bind selected source excerpts to
immutable form-field evidence with page/table/row/cell anchors and explicit
review of missing pages before activating the reviewed plan. Do not equate
layout text with a correctly interpreted table or historical observation.

## Selected page evidence and explicit scope review (S3b, F175)

Select proposed source lines in a bounded window. The server validates the
original hash, re-extracts the exact page and candidate line (no client text),
and appends a new immutable revision after the existing location lock and
exact previous revision/hash check. A new page-based draft needs explicit
replacement opt-in; its previous revision remains in history. Selection
across windows appends new anchors without overwriting existing field edits.
Each anchor binds original digest, page, page-local line and page-text digest
via the immutable draft payload. No frequency, limit or reading is invented.
The short selected text cannot be changed into a replacement transcription.
The owner is shown which pages supplied selected anchors, not a fictional
review percentage; editing never implies review. Owner must explicitly check
scope and record a rationale including unselected or manually read pages
before publication can be configured. This is human attestation, not a
verified regulator approval or automated full-document interpretation. The
published payload retains exact scope/version; owner daily fields display
source page and line, employee sees only assigned operational fields. Raw
source text stays in the private source register. Actual typed measurement
and independent correction/closure still follow existing guarded paths.

Visual flow: archive original → select relevant source lines → review and
save → configure/publish. Explicit transition, visible progress, next-page
continuation, explicit selected-versus-reviewed status, dirty-edit protection, history; checked
lines cannot silently disappear on window navigation; saving other draft edits retains
the pending selection only for the same original, page and text digest. Unsaved scope
notes/checkboxes block new source selection until saved or cleared. A failed reader leaves the pending selection available for retry or explicit dismissal, without changing the saved draft. No hidden steps or automatic
writes to operational records. Structural table/cell anchors, OCR and richer
rule timing/equipment remain separate work.
