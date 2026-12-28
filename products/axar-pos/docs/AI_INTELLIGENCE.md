# AXAR INTELLIGENCE R1 — one provider, verified local data

Owner decision 27 Dec: one hosted AI contract, OpenAI initial provider; no separate Claude or Gemini runtime agreements. Claude is a development collaborator. No real API account, bill, model key or customer data transfer authorized in this slice. No live call was made.

## Workflow boundary
- Owner/MFA Office only: `GET /api/v1/admin/ai/status`, `POST /api/v1/admin/ai/plan`, `POST /api/v1/admin/ai/read`. Read can be used without hosted AI; external plan disabled by default (demo/edge always refused). Plan and read are separate authenticated requests, so revocation between them is effective. No raw database content enters the provider request: only the user's question and static tool schema.
- The one OpenAI HTTPS Responses request picks exactly one typed allowlisted read plan; no provider narrative, direct SQL, posted money or other writes. Unknown intent, extra fields, invalid types, noncompleted or multiple calls fail closed. No auto retry. Fixed API origin, TLS, no redirect, 12s timeout, 500 output tokens, store=false. Existing deterministic services answer exact cents, micro units, source evidence, missing rather than zero values. Max 31 consecutive sales days, bounded stock/advice display with truncation.
- Attempt budget: a durable per-tenant UTC-calendar-day reservation in existing append-only AuthEvent (no prompt/credential logged), serialized PG advisory lock / SQLite immediate transaction; count every reserved attempt incl failed. Commit before network (no POS DB lock at provider). Vendor-level account spend ceiling and privacy/data-processing review still required before real use.
- Config placeholders only (not active): AXAR_AI_EXTERNAL_ENABLED, AXAR_AI_MODEL, AXAR_AI_API_KEY via secret store, AXAR_AI_DAILY_ATTEMPT_LIMIT. Default false / unset / 0. No secrets in UI, logs or source. Runtime httpx existing version pin, no additional vendor SDK.

## Actual acceptance evidence
38 SQLite tests (new gateway and existing proposal lifecycle) pass; joined actual receipt/recipe/sale/worker/staff/rent result test 1 pass; actual PG16 6/6 incl concurrent budget and migrated model comparison. Test flow: net 20000 cents, COGS 2000, labour 2000, rent 1000, other 500, management result 14500; stock 6000000 micro kg value 3000 cents, 7200 actual seconds. Before stock worker, COGS/result missing rather than guessed. Tenant B cannot read A, wrong location refused, unknown money tool refused, budget max two concurrent attempts, synthetic HTTP only. No UI/real OpenAI/OCR/schedule optimization or production permission claim yet.

## Next narrow slices
R2 Office view: quick real reads without provider and natural question only if external explicitly enabled, graphs from sourced rows, stale request guard, role/viewport tests. R3 photo/PDF intake with typed extraction (local OCR first optional; no extra hosted contract), source crop/document identity, existing receiving matcher + draft only, no unconfirmed posting; amount/pack/unit/duplicate tests. R4 forecast/optimization on same source registry. Preserve existing approval/proposals mechanism; do not make AI authority.

## R2 Office interface
Actual owner login, new AI abiline tab; demo only seeded local quick reads (no hosted planning), owner-only server enforced; disabled provider hides conversational field, tangible read options usable immediately, collapsible location/warehouse/date/item filters. Source and timestamp, exact cents and micro quantities, explicit unknown, cards/meter graph, mobile 390px, stale plan/read guard. Real Chromium seeded receipt 10kg / €50 and €2.50 actual sale, populated UI, unknown profit, delayed real response held while switching to sales (no stale overwrite); mocked provider plan in UI then actual authenticated stock read. No vendor calls.
New regression: seeded hypothetical old cached form answer under current manager identity could bypass route handler and return old answer (RED 200); owner permission now checked before form cache, read routes always fresh, RED->403 fixed. This is a demonstrated synthetic cache boundary defect, not evidence of live data leak. Plan same form key returns same plan and consumes one reserved attempt; different payload refused; fresh attempt after cap429. SQLite10 targeted pass, PG16 8 pass incl migration comparison. Generic old Office cache elsewhere needs independent review as separate existing issue; no broad uncoordinated code changes.

## R3 — receiving extraction review (isolated pilot; not released)

The extracted input is **untrusted** and the source digest is supplied by the
caller. The original is not archived or validated here; a future asset storage
and document-link implementation must do that atomically with the draft.
`POST /api/v1/admin/ai/receiving/preview` validates tenant supplier/warehouse,
uses the existing receiving matcher, preserves the extracted source rows, marks
all rows unconfirmed and flags incomplete header, total discrepancy, missing VAT,
unsupported units and unrepresentable quantities. Only exact base quantities
are converted to millionths; no package quantity is guessed.
`POST /api/v1/admin/ai/receiving/prepare` recalculates the preview (no cache),
checks its hash, requires explicit confirmation of the document and every row,
and validates selected active items and units. It returns a payload for the
existing receiving draft (`review: true`); it never creates or posts a document,
learns names, or calls an AI. Invoice extraction is held until the existing
invoice-to-delivery reconciliation is integrated; no second stock receipt.
The existing draft/check/post endpoints, not AI, control all ledger movements.

Local OCR experiment: `python scripts/ocr_synthetic_pilot.py` (system Pillow,
Tesseract 5.5.0, English model, DejaVu fonts). 50 synthetic images of **one**
one-line layout, ten style variants and five perturbations, 49/50 exact
documents and 449/450 exact fields. One low-contrast name was read incorrectly,
with no missing fields; even apparently complete OCR requires human review.
No automatic confirmations. This is not a diverse supplier benchmark, Estonian
language benchmark, real invoice/PDF proof, or operational OCR endpoint.
Next: actual source storage/permissions, multiple layouts and rows, Estonian
characters, package and invoice reconciliation, mobile capture and side-by-side
confirmation UI, integration/CI and independent review. No external API or paid
service activated.

## R3 verification extension — cross-register history and bounded audit

The full R2 SQLite run caught an unsorted Office-only AI budget refusal
(`ai_daily_budget_exhausted`). Classify it in the existing F83 **ELSEWHERE**
registry, not in the till's definitive-payment-refusals group. The failure
stopped the R2 gate; the R3 successor must pass its own full exact gate.

Trace test: source 10,000 g / €50 becomes a 10 kg document line, physical
checks 8 kg / €40 and 9 kg / €45 remain as separate immutable rows and
audit before/after details. Ledger posts 9 kg / €45 once, consumes 1 kg / €5
for 5 portions, leaves 8 kg / €40, matches inventory reconciliation, margin
and AI stock read. Accounting exports remain pending, not acknowledged.

Audit regression: a 200-character note with escaped quotes/backslashes and
Estonian letters produced truncated invalid JSON in `AuthEvent.detail`.
Keep the note in `ReceivingCheck.note`, link its exact check ID in a compact
bounded audit event with previous/new status, quantity and amount. No
historical data is rewritten. This repairs this event family, not a proof
that every other audit event is bounded. Review all structured audit writers
and historical malformed events independently; retain the source evidence.

## R4 — source attachment and transactional review draft (isolated candidate)

The owner supplies a private original image/PDF as opaque bytes, a reviewed
extraction, and the prepared selection hash. The archive endpoint streams a
bounded JSON request; the actual payload is limited to 8 MiB and checked
against the caller's SHA-256. PNG/JPEG/PDF magic only is accepted; this is
**not** malware analysis, PDF parsing or safe inline rendering. Download
uses an attachment with no-store/nosniff. No file goes to a model.
The source record includes the original bytes, exact digest, typed extraction
with source text and initial units (caller-supplied, not independently
validated OCR), selected item snapshot and base quantity, reviewer and time.
Source row and existing `review:true` delivery draft commit atomically.
Source digest is tenant-unique; exact retry returns the same record; changing
the reviewed document for the same original is refused. Cancellation does not
remove original evidence. A correction/reuse flow must be designed separately,
not bypassed; existing non-AI receiving remains unchanged.
Owner-only, tenant-scoped metadata/download; immutable ORM + PostgreSQL
SELECT/INSERT rights, RLS and composite tenant/document FK. No inline file
view, automated OCR or real provider call. No automatic posting, learning
or stock movement; existing receiving checks/post remain authoritative.
Provisional local migration 0080, parent 0070; final integration after Claude's
0079 with coordinated head tests. Populated source downgrade refuses.
Still needed before release: true image/PDF recognition, mobile capture &
side-by-side review, source correction/addenda, backup/restore and retention,
safe raster rendering, full exact regression/CI and independent review.

## R5 — mobile Office manual source review and archive lookup

The owner can choose a local image/PDF or use the camera file picker, view a
PNG/JPEG thumbnail (browser image element, never inline PDF), enter the words
and values from the original, run the existing matcher/check totals, search
and explicitly select each stock item and VAT treatment, compare base quantities,
then confirm the whole document. No AI/OCR is claimed in this UI yet. Browser
hashes original bytes locally, server verifies again. Save sends the same reviewed
payload plus original only after confirmation; source-specific idempotency
avoids storing the raw document in the generic form retry map. Source archive
lookup by exact document number works for both normal and cancelled documents,
and owner can download original bytes with authenticated binary response.
Existing receipt still has to be checked/posted under Ladu → Arved. This UI is
not an automated image reader and must not silently guess cost, VAT or units.
R4 full regression caught missing guard classification of new supporting
source table (non-financial source evidence, independently validated SHA and FK;
ordinary receipt and stock remain reconciled); declared explicitly and tested
in R5. Four network-log tests also ran with a SOCKS proxy inherited from the
cloud environment; exact full rerun must unset proxies for localhost.

## R6 — suggestions, corrections and explicit learning

Benchmarks, vendor documentation:
- [Odoo 19 digitization and purchase matching](https://www.odoo.com/documentation/19.0/applications/finance/accounting/vendor_bills/invoice_digitization.html):
  fields are editable after recognition, match original PO, prefer structured
  XML when available; service normally uses paid credits. AXAR keeps the
  human-reviewed file and deterministic existing receiving rules.
- [MarketMan invoice capture and accounts payable](https://www.marketman.com/platform/marketman-accounts-payable-automation):
  vendor describes extracting line quantities/prices and flagging purchase
  discrepancies; AXAR carries the same principle into its own receipt workflow.
- [Lightspeed receiving items](https://retail-support.lightspeedhq.com/hc/en-us/articles/8153229791131-Receiving-items-in-purchase-orders):
  actual partial shipments and ambiguous supplier ID handling matter; keep
  physical receiving separate from digitizing a document.
These are vendor-documented concepts, not a claim of independent live tests.

Paste OCR/PDF text, prefill recognized values, keep exact text and correction
note plus original source file. Missing or uncertain units stay null; an
OCR '1' can suggest 'l' but never enters quantity accounting automatically.
Unknown lines and changed row count require explicit resolution. Display
bounded tenant-scoped suggestions with name/SKU/unit and differences; known
base-unit matches may prefill item IDs but every row remains unchecked. Human
may bulk-confirm exact known compatible items only; suggestions require
individual choice. VAT treatment explicit, may be applied in bulk. Optional
remember name uses existing receiving matcher and save transaction only, not
preview; full old/new learning change saved in immutable source evidence,
compact audit points to it. Product or pack identity is not inferred solely
from similarity. No externally hosted provider or automated inventory posting.

Actual local OCR benchmark: Tesseract 5.5 English + Estonian official
tessdata_fast commit 65727574dfcd264acbb0c3e07860e4e9e9b22185, est SHA256
515d4a773682b286369511e83fe412bcff16a92a886f99c761c1d760a7e30456.
10 distinct layouts × five image distortions, two line items per image.
v1 510/850 exact fields; partial parser v2 628/850 but more wrong nonempty
fields; refined v3 695/850, 8 wrong-nonempty, 147 missing, 49/50 documents
had review issues; only 1/50 exact documents, no auto approvals. Not a
real supplier sample. Tesseract native worker confinement cannot be verified in
this cloud (nested network namespace disallowed). Next browser-local isolated
WASM engine or properly sandboxed deployment worker; no untrusted native
image/PDF processing API. Separately, old SQLite upgrade failed because the
parent unique document/tenant index was missing on existing DB; fixed
idempotent db.migrate and existing exact shape test.

## R7 — local automatic photo reading in the browser

On a computer serving AXAR source, run once (free, network needed only for installation):
`python scripts/install_local_ocr.py`. Exact npm tarball integrity and pinned
Estonian/English traineddata SHA256 are verified before named files are copied;
licenses included, no install scripts, local generated assets excluded from Git.
Tesseract.js 6.0.1/core 6.0.0 (Apache-2.0) per
[official local installation guidance](https://github.com/naptha/tesseract.js/blob/master/docs/local-installation.md).
The browser fetches code/models only from its own AXAR host. The main office,
till, and their strict CSP are unchanged. Only the exact OCR child worker path
is allowed same-origin WASM compilation; orchestrator gets a same-origin worker,
no blob workers. Dedicated browser workers terminated on cancellation, file
replacement or 45s deadline; no native untrusted file parsing on server.
Upload photo automatically starts local recognition, sends recognized text only
to AXAR's own deterministic parser, prefills editable fields, preserves initial
and applied OCR text, corrections and original bytes. File bytes do not leave
the browser until explicit archive. A later manual edit/file change wins over
stale recognition. No automatic inventory posting or external provider.
If assets absent or PDF selected, fallback text paste/manual workflow remains.
Requires a secure context (localhost or HTTPS), WebAssembly and browser worker
support; physical phones and offline asset availability not yet verified.
CI browser job installs pinned assets and sets AXAR_TEST_LOCAL_OCR=1; manual
fallback tests simulate absent optional assets. No dependency on CDN at runtime.

## R8 — correction and restore preserve the original

A corrected ordinary draft has a new document ID and leaves its old document
cancelled with an existing replacement pointer. The original source row is
never rewritten or duplicated; the current document can find earlier-version
evidence by reversing that existing pointer. Search also works by corrected
document number and labels the original version explicitly. Bounded batched
traversal does not read other companies' documents/source bytes, refuses
cycles, ambiguous multiple predecessors and overlong chains. Current corrected
quantities remain separate from the original extraction.
Actual PG16 backup+pg_dump/pg_restore 16.16 test with populated source and
posted corrected draft: all table fingerprints equal, exact original bytes
and SHA retained, cross-tenant denial and app role append-only permissions
retained, current stock 9kg/45€, original documented line 10kg/50€. SQLite and
Chromium correction tests also pass. No new migration.

### R11–R12: internal replenishment and recoverable handoff

The existing Office order-advice read now also proposes internal transfers for
the configured recipients before buying more. Only *recorded* surplus above a
donor's configured target (or minimum) can be suggested. Purchase orders
already on their way reduce recipient need, but cannot be sent onward before
receipt. Meet all configured minima first, then targets; do not propose
fractional pieces. Negative/unknown stock and unconfigured donors are not
treated as physical availability. Unposted advice does not change order
quantities anywhere else. After actual transfer, recalculate the ordinary
order advice. This is not a forecast of visitor demand.

A suggested plan enters the same existing transfer review, with source reserve and destination target
protection on. The existing Today replenishment action and the existing Ladu → Tellimine screen lead straight to this same read, with no second dashboard. The whole-company owner sees it; location managers retain their scoped order workflow. The exact preview binds quantities, values, names/IDs,
directions, reserves, destination targets and confirmed incoming quantities; changed evidence requires
new review. Confirmation takes the same level-change and on-way order locks as the stock
settings/order writers and the same balance locks as ordinary transfers. Separate
prepared intents carry no stock, money, or reservation; after the owner
confirms actual handoff, the existing paired movement transaction creates
exactly one batch. The browser persists only a scoped opaque request UUID,
never the typed plan/credentials. Reopening and re-authenticating checks the
server's durable status: posted is recovered as recorded, prepared can be
explicitly retried under the same key. No automatic retry on reload. Separate
physical dispatch/in-transit/receipt remains a future workflow.
