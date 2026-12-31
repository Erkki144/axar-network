# PEOPLE access: employee-centered operation rules

Independent design after reviewing [Odoo's access rights](https://www.odoo.com/documentation/19.0/applications/general/users/access_rights.html),
[7shifts manager permissions](https://kb.7shifts.com/hc/en-us/articles/4417519940499-Manager-Permissions)
and [Deputy managed areas](https://help.deputy.com/hc/en-au/articles/17580368273423-Set-up-Managed-Areas).

The employee has one Staff identity. Business position and work assignment,
login realm (till, Office, employee portal), allowed workplace/register and
action capability are separate layers. A business title never grants access.

## Implemented v1

Owner opens **Töötajad → search → Õigused**. The card displays per-location
rules and effective access, with quick presets: view only / plan draft /
plan and publish, individually adjustable (inherit/allow/deny). Save requires
reason and exact employee/version; history shows previous immutable decisions.
Existing manager defaults: team read in assigned places, no delegated plan
write. No real accounts changed by development.

A manager's current authenticated Office role and assigned locations are the
maximum scope. A denial of team view blocks planning. Publishing additionally
needs explicit draft permission. Owner is not editable through this module;
ordinary portal/cashier users do not become Office users. Role or employment
status change invalidates earlier personalized policy, requiring new owner
review before any delegated PEOPLE access returns. Server checks the current
policy and scope on each request, under staff locks for writes. Current grants
are never inferred by the browser alone; no separate payroll or contract
permission is enabled by the planner. Existing work overlap invariant remains,
across all locations even when other locations' details aren't visible.

Scoped manager sees approved team locations, assigned employees and business
jobs. They may enter or edit only plans of staff assigned to the place if
allowed. Publish/cancel separately gated; existing attendance, pay, contracts,
location assignment, login and other permissions cannot be changed through
this view. History is owner-readable, encrypted sensitive document data remains
in its own register. No external service, production access, or real user
credentials used.

## Remaining staged coverage

The fine-grained v1 rules cover **TEAM and SCHEDULE**, not all legacy POS/Office
routes. Legacy roles/register grants remain intact. Extend one domain at a time
with the same verified catalog: attendance review vs approval, private HR
contracts vs signing authority, payroll/export, inventory read vs prepare/post,
sales/refunds/discounts, reports/finances and settings. For each, connect
actual server operation and record scope, UI affordance, audit and role change,
plus offline signed permission snapshots for till operations before promising
fine-grained offline access. Never claim a hidden button is authorization.
Templates should show effective differences and require preview/review; direct
grants shall not propagate to another person or silently outlive the scope.
No access changes to a real company until owner-approved deployment/pilot.

The staff card also exposes the existing role-derived gates by location for
comparison, clearly labeled as baseline (not editable and not a substitute for
the route's further scope and device checks). A former employee's permission
history remains readable to the owner, but not editable.

## R10: separate actual-time actions

Two additional default-deny capabilities, **Tööaja tõendite ülevaatus** and
**Ülevaadatud tööaja kinnitamine**, reuse the immutable R9 per-person policy.
Neither automatically implies the other; both require team view at the same
site. Existing saved policies inherit denial for new capabilities. The owner
may split review and confirmation between managers. The manager sees the raw
observation, job, planned/actual times and break classification for permitted
sites; no wage amounts/terms/contract details. Review creates a single draft,
not confirmed hours, and cannot be done on one's own work. Approval only
accepts an unchanged reviewed draft tied to exact authenticated observations;
no manual time/term/warehouse changes and no own time approval. A revoked
capability is checked before retry. The ordinary owner process remains able to
handle complex corrections, and produces the existing date/location labour
evidence; statutory payroll is not yet a part of this action.

**Remaining:** editable attendance correction and absence workflows, HR
document/signature and legal identity permissions, payroll close/export and
financial views, fine-grained legacy POS/stock/reports and signed offline
permissions. Do not equate approval of recorded time with legal payroll.

## R11: owner-named reusable permission templates

The employee card offers **Minu õiguste mallid**. Save any named set of the
five currently enforced choices (team view, draft/publish schedule, review/
approve clock evidence), rename, archive or inspect its version history. Unicode
case-folded names are unique in the tenant. A saved active template can prefill
one selected location or all already permitted locations in the individual
employee form. It does not update that employee until the owner uses the
separate **Salvesta õigused** confirmation; it never grants new locations, creates
a login, or modifies a person retroactively when the template changes.
The mutable template head has immutable version evidence; a populated template
registry refuses unsafe downgrade. Existing permission versions continue to
be independent even after the sample template is archived or renamed.
