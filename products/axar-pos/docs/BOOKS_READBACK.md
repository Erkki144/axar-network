# #4: Read back an uncertain accounting delivery

A timeout, connection loss, or process exit after a write is not a rejection.
Recovery must start with a read-only lookup in the intended provider company by
the immutable export reference. If the provider cannot supply a complete lookup
(including pagination), recovery must leave the delivery unknown, not resend.

The verifier expects a frozen journal in provider account codes, integer cents,
and canonical dimensions. The future delivery adapter must freeze that plan and
its mappings before attempting delivery. It must not reconstruct it from
current mappings, menu data, or amounts alone. For one unique match, compare
company, outlet, business date, currency, and the complete multiset of journal
lines, including dimensions. Reordering is harmless, combining or omitting
lines is not. A receipt must refer to a committed record, not an accepted
request. The integration must persist a verified receipt transactionally and
must not overwrite an existing conflicting receipt. That write, its uniqueness
across exports, the lease/restart boundary, and the adapter itself are out of
scope here.

The synthetic SQLite provider commits entry A before dropping the reply; it
then returns a reply for entry B, whose total and business day are identical.
Reopening the provider store and reading repeatedly does not create another
record. A partial lookup, wrong outlet, missing receipt, duplicates, and changed
lines cannot clear the unknown state.

This module is not wired into the delivery queue or Office. It never writes to
either. No live accounting system, provider-specific search capability, or
end-to-end application restart is verified here.
