# PEOPLE contract register: first actual implementation (#33, #121)
Scope: owner prepares a document and the already-enrolled individual employee
reads an exact locked review revision. Acknowledgment records reading only.
**No qualified signature, legally binding signing workflow, signed-original
archive, employment activation, payroll posting, or statutory filing is implemented.**

## Data and access
- Existing tenant, Staff and immutable PeoplePayTerm are reused. The document
  snapshot records display names, effective dates, text and optional selected
  pay-term evidence. The staff/pay-term foreign key is tenant- and employee-paired.
  A linked amendment/termination references the employee's reviewed original;
  it is a preparation record, not a signed legal addendum.
- `people_contract_revisions`: append-only draft, review, withdrawn revisions.
  Unique series/version and request key; the exact canonical content has SHA-256
  and authenticated encryption with document-bound associated data. No content
  in request logs, general purpose form replay cache, URLs, audit details, or
  till/management cost data. Owner may access metadata/detail, workers only
  currently reviewed own document. Owner can inspect read-only historical revisions; export, employee
  post-employment access and retention workflow still pending.
- `people_contract_acknowledgments`: immutable record tied to exact revision,
  tenant, staff and hash; cannot migrate to different bytes or imply signature.
- Contract APIs require central, non-demo authenticated owner or employee MFA
  in the respective realm. No direct file links, global access or new roles.
  All successful detail accesses and writes audited with document ID only;
  responses no-store. Separate document key lifecycle, backups/restore, retention,
  legal hold and verified storage deployment must be designed/tested before use
  with real personal data.

## Validation scope / further work
Backend and browser fixtures are wholly synthetic. Real employer identity and
representative authority, private statutory employee profile, configurable
versioned templates, exact PDF and attachments, independent trusted signing
validation and original ASiC-E bytes, immutable archive, term activation,
signed changes/termination, own copy after departure, payroll period close,
absence/training and official export remain explicit subsequent gates.
Do not turn this preparation status into a signed contract or a payroll event.
