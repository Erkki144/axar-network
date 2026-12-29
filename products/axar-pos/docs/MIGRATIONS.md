# Database migrations — numbering rules

Alembic migrations live in `axar_pos/migrations/versions/`. Each file is named
`NNNN_<topic>.py`, with `revision = "NNNN"` and `down_revision` = the previous
number, so the history is one straight line.

## Rules
1. **A migration that is on `main` is never changed, renumbered or removed.**
   Databases may already have it applied. Fixes go into a new migration.
2. **Exactly one head.** Two open PRs that each add the next number create two
   heads. The PR that merges second renumbers *its own* migration to the next
   free number and points `down_revision` at the newly merged one.
3. Both rules are enforced by `tests/test_migration_history.py`
   (`test_single_head_and_linear_chain`,
   `test_revisions_already_released_in_main_are_unchanged`), which runs in CI.
4. Every migration supports `upgrade` and `downgrade`; CI runs
   up → down → up plus `alembic check` on an empty PostgreSQL database.

## Register (2026-11-25, updated with O1c)

| Number | Migration | Where | State |
| --- | --- | --- | --- |
| 0001 | `baseline_schema` | `main` | released |
| 0002 | `server_identity` | `main` | released |
| 0003 | `outbox_v2_consumers` | `main` | released |
| 0004 | `inventory_and_costing` | `main` | released |
| 0005 | `device_journal_register_series` | `main` (PR #49) | released |
| 0006 | `offline_sync` | PR #53 (O1b) | open |
| 0007 | `offline_limit` | PR O1c (stacked on #53) | open |
| 0008 | `payments_c3` | PR #26 (stacked on O1c) | open |
| 0009–0016 | catalog, drawer, PIN, grants, refunds, express, day closures, sold out | `main` | released |
| 0017 | `ai_proposals` | PR CORE-P0 AI proposals | open |
| 0018 | `products.prep_station`, `kitchen_ticket_lines.station`, counter `kitchen_tickets` | PR #117 (owner 07.12) | released |
| 0019 | `note` on `order_lines`, `sale_lines`, `kitchen_ticket_lines` | PR #118 (owner 07.12) | released |
| 0020 | `order_voids` (+ void kitchen tickets) | PR #120 (owner 07.12) | released |
| 0021 | line discounts on `order_lines`/`sale_lines` + `pos_settings.discount_free_pct` | PR #123 (owner 07.12) | released |
| 0022 | `orders.merged_into` (bill merge) | PR #126 (owner 07.12) | released |
| 0023 | `kitchens`, `kitchen_routes`, `kitchen_ticket_lines.kitchen_id/ready_at` | PR #128 (owner 08.12) | released |
| 0024 | `order_line_moves` (split a bill by items) | PR #129 (owner 08.12) | released |
| 0025 | `kitchen_ticket_lines.started_at`, `locations.kds_warn_min/kds_late_min` (KDS "töös" + timers) | PR #132 (owner 08.12) | released |
| 0026 | `products.variant_of_id/variant_label` (forced choice as variants) | PR #133 (owner 08.12) | released |
| 0027 | `orders.fired_course`, `order_lines.course`, `kitchen_ticket_lines.course` (courses: hold / fire) | PR #135 (owner 08.12) | released |
| 0028 | `dining_tables.seats/map_row/map_col` (floor map) | PR pos-floor-map (owner 09.12) | draft |
| 0051 | `kitchen_line_moves` (which bill holds the units on a kitchen ticket now, F66) | `claude/kitchen-follows-bill` | merged into PRIME (24.12) |
| 0052 | `kitchen_line_deliveries` (ready food a waiter took to the table, F67) | `claude/food-taken-to-table` | merged into PRIME (24.12) |
| 0055 | `product_groups.default_tax/default_station` (what a new product takes from its group) | `claude/group-defaults` (owner 25.12) | merged into PRIME (#317) |
| 0062 | `stock_levels` (when goods are ordered and up to how much, per warehouse) | `claude/stock-minimum-order` | merged into PRIME (#345); 0056-0060 = PRIME menus, 0061 = bank lines |
| 0064 | `form_answers` (one press in the office, one piece of work, F116) | `claude/office-form-check` | merged into PRIME (#353) |
| 0065 | `purchase_orders`, `purchase_order_lines`, `supplier_documents.order_id` (what was ordered and is on its way) | `claude/purchase-orders` | merged into PRIME (#355) |
| 0063 | `product_stock_settings`, `sales_warehouse_settings` (what a sale took from stock and from which warehouse, since when, F107) | `claude/nice-cray-ogg95m` | merged into PRIME (#334); comes after 0065 |
| 0061 | `bank_line_decisions` (what a person did with bank money no invoice took, F106) | `claude/nice-cray-4s2w74` | merged into PRIME (#347); comes after 0063 |
| 0053 | legal receipt profile (#294) | reserved by AION | not published yet; its `down_revision` must be the head at that time |
| 0054 | `order_lines` without "one line per product" (ROADMAP_ONE 1.4) | #330 (with #323, #315) | draft; comes after 0061 |
| 0074 | `items.allergens` (which of the 14 allergens the goods contain; NULL = nobody has checked) | `claude/allergens` | draft; comes after 0054 (0066-0073 are held by other drafts); whichever merges later moves its `down_revision` |
| 0075 | `recipe_lines.loss_bp` (the share of an ingredient that is thrown away; `qty_micro` stays what stock gives) | `claude/recipe-loss` | draft; comes after 0074 |
| 0076 | `late_cost_shares.part` (one invoice may reach the same sale line more than once, F146) | `claude/late-cost-parts` | draft; comes after 0075 |
| 0077 | `supplier_invoice_notes`, `supplier_document_lines.note_id` (one invoice for several delivery notes) | `claude/collective-invoice` | draft; comes after 0076 |
| 0078 | `supplier_credits`, `supplier_credit_lines` (a supplier's credit note for goods sent back or never delivered) | `claude/supplier-credit` | draft; comes after 0077 |
| 0079 | `auth_events.detail` becomes text: a log row is kept whole (F147); rows cut before stay as they are | `claude/audit-whole` | draft; comes after 0078 |
| 0081 | `late_cost_shares.credit_id`, `price_variances.credit_id` (which later discount of a supplier a difference comes from; 0 = the invoice itself) | `claude/supplier-discount` | draft; comes after 0079 (0080 is held by another draft) |
| 0082 | `cost_limits` (how much of the price the ingredients may cost: all, a group, a product) | `claude/margin-guard` | draft; comes after 0081 |
| 0087 | `stock_counts.as_you_go`, `stock_count_lines.counted_at` (each item is compared with the book at the moment it was counted, F155) | `claude/easy-count` | draft; comes after 0082 (0083/0084 are held by #380); whichever merges later moves its `down_revision` |

When a PR merges, update this table in the same PR.
