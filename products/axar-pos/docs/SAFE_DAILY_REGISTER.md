# SAFE operational slice 1C/1D (daily, online)

Builds on 0097 source and editable exact draft. 0098 introduces independently
immutable publication and actual observation; no claim of authority approval.

- Owner explicitly saves reviewed candidates, checks source and all typed rules,
  assigns an existing currently active staff member at the actual location,
  sets daily frequency, local due time and explicit limits/expected check.
  This first implementation supports **one observation per field per business
  day**, daily only; other frequencies are refused, not guessed. Clear
  'recorded_not_verified' authority status remains. Publication bound to exact
  draft revision/hash, original document digest and effective business day.
  Different version for a different date; a second publication on the same
  effective day is refused. No backdating. Original immutable.
- Employee portal -> Minu enesekontroll, only current assigned fields with
  current active staff/location eligibility, no original source/HR data.
  Owner Office -> Enesekontroll -> daily register (all sites, date).
  Owner can record on site as the owner, never impersonating assignee.
  Managers currently do not receive SAFE recording/publishing rights from
  legacy role; dedicated per-site SAFE grants must be implemented.
- Required actual input is strict integer temperature tenths, explicitly
  selected yes/no, or nonblank text, with optional note. Never prefilled
  measured values. Temperature limits are configured and inclusive. Missing,
  pending and overdue remain distinct; deviation remains unresolved. Text
  means recorded, not passed. One actual observation, bound to server time,
  actor, active publication/field/business date; stale displayed day refuses a new observation after rollover; exact retry returns original,
  changed retry/second record refused; new dates start blank. Old plan edits
  do not alter active publication, original readings or earlier date view.
  No correction or remeasurement yet; capture failure, then separate
  corrective-action/recheck record will follow (do not overwrite).
- New tables tenant foreign keys/policy, encrypted payload, immutable ORM,
  PostgreSQL insert/select only. Location row serializes writes; current
  employee context checked again; no real user grants. No AI, paid services,
  offline draft replay, bulk deployment, external notifications, stock/finance
  posting or automatic food safety clearance. Real food-safety expert must
  validate plan scope and limits; no regulatory compliance assertion.
- Browser tests at 390px actual employee / Office publication and record;
  include stale/duplicate/date-rollover and location boundaries in API tests.
  Independent review, full SQLite/PG/browser gate, backup/restore, offline and
  multi-frequency/multi-equipment, deviations/corrective, reports and actual
  data pilot remain before readiness.

I11 / F168. Older candidates F167 remain required. Reuse shared staff,
locations, source documents and existing SAFE draft rather than parallel
registries. Next: separate SAFE capabilities for site manager, equipment
register link, scheduled multiple/day or interval, unresolved deviation
assignment/halt/recheck and evidence, lot link, offline recovery, inspection
exports, source document history and actual independently verified pilot.
