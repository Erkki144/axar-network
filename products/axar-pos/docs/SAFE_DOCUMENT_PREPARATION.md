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
