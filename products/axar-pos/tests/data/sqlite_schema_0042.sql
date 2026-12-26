-- A till's/local server's database as release 0042 (18.12.2026) created it. Frozen: never edit.
CREATE TABLE tenants (
	id VARCHAR(64) NOT NULL,
	name VARCHAR(200) NOT NULL,
	PRIMARY KEY (id)
);
CREATE TABLE tax_rates (
	id INTEGER NOT NULL,
	category VARCHAR(32) NOT NULL,
	rate_bp INTEGER NOT NULL,
	valid_from DATE NOT NULL,
	valid_to DATE,
	PRIMARY KEY (id),
	UNIQUE (category, valid_from)
);
CREATE TABLE tenant_counters (
	tenant_id VARCHAR(64) NOT NULL,
	name VARCHAR(32) NOT NULL,
	value INTEGER NOT NULL,
	PRIMARY KEY (tenant_id, name),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id)
);
CREATE TABLE product_groups (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	parent_id INTEGER,
	name VARCHAR(100) NOT NULL,
	sort INTEGER NOT NULL,
	active BOOLEAN NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(parent_id) REFERENCES product_groups (id)
);
CREATE TABLE price_lists (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	name VARCHAR(100) NOT NULL,
	active BOOLEAN NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_price_list_name UNIQUE (tenant_id, name),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id)
);
CREATE TABLE ai_proposals (
	id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	intent VARCHAR(40) NOT NULL,
	payload TEXT NOT NULL,
	payload_hash VARCHAR(64) NOT NULL,
	observed_hash VARCHAR(64) NOT NULL,
	agent VARCHAR(64) NOT NULL,
	idempotency_key VARCHAR(80) NOT NULL,
	rationale VARCHAR(500),
	source_ref VARCHAR(100),
	status VARCHAR(12) NOT NULL,
	created_at DATETIME NOT NULL,
	expires_at DATETIME NOT NULL,
	decided_by VARCHAR(64),
	decided_at DATETIME,
	decision_note VARCHAR(200),
	result_ref VARCHAR(64),
	PRIMARY KEY (id),
	CONSTRAINT uq_ai_proposal_key UNIQUE (tenant_id, agent, idempotency_key),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id)
);
CREATE TABLE outbox_events (
	id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	type VARCHAR(64) NOT NULL,
	version INTEGER NOT NULL,
	source VARCHAR(64) NOT NULL,
	occurred_at DATETIME NOT NULL,
	correlation_id VARCHAR(36) NOT NULL,
	payload TEXT NOT NULL,
	payload_hash VARCHAR(64) NOT NULL,
	recorded_seq BIGINT,
	aggregate_type VARCHAR(32),
	aggregate_id VARCHAR(36),
	aggregate_version INTEGER,
	causation_id VARCHAR(36),
	actor TEXT,
	location_id INTEGER,
	PRIMARY KEY (id),
	CONSTRAINT uq_outbox_seq UNIQUE (tenant_id, recorded_seq),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id)
);
CREATE TABLE event_consumers (
	name VARCHAR(64) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	cursor BIGINT NOT NULL,
	lease_owner VARCHAR(64),
	lease_until DATETIME,
	fencing_token BIGINT NOT NULL,
	failing_seq BIGINT,
	attempts INTEGER NOT NULL,
	next_attempt_at DATETIME,
	last_error VARCHAR(500),
	blocked_at DATETIME,
	updated_at DATETIME,
	PRIMARY KEY (name, tenant_id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id)
);
CREATE TABLE event_inbox (
	consumer VARCHAR(64) NOT NULL,
	event_id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	recorded_seq BIGINT NOT NULL,
	processed_at DATETIME NOT NULL,
	PRIMARY KEY (consumer, event_id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id)
);
CREATE TABLE export_queue (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	destination VARCHAR(32) NOT NULL,
	event_id VARCHAR(36) NOT NULL,
	event_type VARCHAR(64) NOT NULL,
	event_version INTEGER NOT NULL,
	recorded_seq BIGINT NOT NULL,
	payload TEXT NOT NULL,
	payload_hash VARCHAR(64) NOT NULL,
	status VARCHAR(16) NOT NULL,
	receipt_id VARCHAR(128),
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_export_event UNIQUE (tenant_id, destination, event_id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id)
);
CREATE TABLE event_dead_letters (
	id INTEGER NOT NULL,
	consumer VARCHAR(64) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	event_id VARCHAR(36) NOT NULL,
	recorded_seq BIGINT NOT NULL,
	attempts INTEGER NOT NULL,
	error VARCHAR(500) NOT NULL,
	created_at DATETIME NOT NULL,
	resolved_at DATETIME,
	resolution VARCHAR(32),
	PRIMARY KEY (id),
	CONSTRAINT uq_dead_letter UNIQUE (consumer, event_id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id)
);
CREATE TABLE bank_transactions (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	bank_tx_id VARCHAR(64) NOT NULL,
	booked_date DATE NOT NULL,
	amount_cents BIGINT NOT NULL,
	reference VARCHAR(35) NOT NULL,
	payer VARCHAR(200) NOT NULL,
	invoice_id VARCHAR(36),
	allocated_cents BIGINT NOT NULL,
	status VARCHAR(12) NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_bank_tx UNIQUE (tenant_id, bank_tx_id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id)
);
CREATE TABLE mock_terminal_txns (
	payment_id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	amount_cents BIGINT NOT NULL,
	result VARCHAR(10) NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (payment_id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id)
);
CREATE TABLE mock_terminal_refunds (
	refund_id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	payment_id VARCHAR(36) NOT NULL,
	amount_cents BIGINT NOT NULL,
	result VARCHAR(10) NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (refund_id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id)
);
CREATE TABLE item_groups (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	parent_id INTEGER,
	name VARCHAR(100) NOT NULL,
	sort INTEGER DEFAULT '0' NOT NULL,
	active BOOLEAN DEFAULT true NOT NULL,
	changed_by VARCHAR(64),
	changed_at DATETIME,
	PRIMARY KEY (id),
	CONSTRAINT ck_item_group_name CHECK (length(trim(name)) > 0),
	CONSTRAINT ck_item_group_not_own_parent CHECK (parent_id IS NULL OR parent_id <> id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(parent_id) REFERENCES item_groups (id)
);
CREATE TABLE suppliers (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	code VARCHAR(32) NOT NULL,
	name VARCHAR(200) NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (tenant_id, code),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id)
);
CREATE TABLE staff (
	id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	display_name VARCHAR(100) NOT NULL,
	active BOOLEAN NOT NULL,
	pin_hash VARCHAR(200),
	pin_index VARCHAR(80),
	failed_pin_attempts INTEGER NOT NULL,
	pin_locked_until DATETIME,
	login VARCHAR(64),
	password_hash VARCHAR(200),
	totp_secret_enc VARCHAR(200),
	totp_last_step BIGINT,
	failed_login_attempts INTEGER NOT NULL,
	login_locked_until DATETIME,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_staff_name UNIQUE (tenant_id, display_name),
	CONSTRAINT uq_staff_login UNIQUE (tenant_id, login),
	CONSTRAINT uq_staff_pin_index UNIQUE (tenant_id, pin_index),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id)
);
CREATE TABLE auth_events (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64),
	at DATETIME NOT NULL,
	event VARCHAR(48) NOT NULL,
	outcome VARCHAR(16) NOT NULL,
	staff_id VARCHAR(36),
	device_id VARCHAR(36),
	session_id VARCHAR(36),
	ip VARCHAR(64),
	detail VARCHAR(300),
	PRIMARY KEY (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id)
);
CREATE TABLE device_journal (
	id VARCHAR(26) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	stream_id VARCHAR(64) NOT NULL,
	seq INTEGER NOT NULL,
	entry_type VARCHAR(32) NOT NULL,
	entity_id VARCHAR(36) NOT NULL,
	summary_hash VARCHAR(64) NOT NULL,
	prev_hash VARCHAR(64) NOT NULL,
	hash VARCHAR(64) NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_journal_stream_seq UNIQUE (tenant_id, stream_id, seq),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id)
);
CREATE TABLE sync_outbox (
	entry_id VARCHAR(26) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	device_id VARCHAR(64) NOT NULL,
	seq INTEGER NOT NULL,
	entry_type VARCHAR(32) NOT NULL,
	payload TEXT NOT NULL,
	payload_hash VARCHAR(64) NOT NULL,
	status VARCHAR(16) NOT NULL,
	attempts INTEGER NOT NULL,
	next_attempt_at DATETIME,
	last_error VARCHAR(300),
	server_result VARCHAR(300),
	created_at DATETIME NOT NULL,
	acked_at DATETIME,
	PRIMARY KEY (entry_id),
	CONSTRAINT uq_sync_outbox_seq UNIQUE (tenant_id, device_id, seq),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id)
);
CREATE TABLE device_cursors (
	tenant_id VARCHAR(64) NOT NULL,
	device_id VARCHAR(64) NOT NULL,
	last_seq INTEGER NOT NULL,
	last_hash VARCHAR(64) NOT NULL,
	updated_at DATETIME NOT NULL,
	PRIMARY KEY (tenant_id, device_id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id)
);
CREATE TABLE device_inbox (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	device_id VARCHAR(64) NOT NULL,
	seq INTEGER NOT NULL,
	entry_id VARCHAR(26) NOT NULL,
	entry_type VARCHAR(32) NOT NULL,
	entry_hash VARCHAR(64) NOT NULL,
	payload TEXT NOT NULL,
	payload_hash VARCHAR(64) NOT NULL,
	status VARCHAR(16) NOT NULL,
	reason VARCHAR(300),
	sale_id VARCHAR(36),
	received_at DATETIME NOT NULL,
	resolved_by VARCHAR(64),
	resolved_at DATETIME,
	resolution_note VARCHAR(300),
	PRIMARY KEY (id),
	CONSTRAINT uq_device_inbox_seq UNIQUE (tenant_id, device_id, seq),
	CONSTRAINT uq_device_inbox_entry UNIQUE (tenant_id, entry_id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id)
);
CREATE TABLE pos_settings (
	tenant_id VARCHAR(64) NOT NULL,
	offline_limit_hours INTEGER NOT NULL,
	open_price_max_cents BIGINT DEFAULT '20000' NOT NULL,
	discount_free_pct INTEGER DEFAULT '10' NOT NULL,
	refund_free_cents BIGINT DEFAULT '0' NOT NULL,
	refund_free_staff_cents_24h BIGINT DEFAULT '0' NOT NULL,
	updated_at DATETIME NOT NULL,
	updated_by VARCHAR(64) NOT NULL,
	PRIMARY KEY (tenant_id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id)
);
CREATE TABLE edge_sync_state (
	tenant_id VARCHAR(64) NOT NULL,
	device_id VARCHAR(64) NOT NULL,
	last_contact_at DATETIME NOT NULL,
	max_seen_at DATETIME NOT NULL,
	offline_limit_hours INTEGER NOT NULL,
	PRIMARY KEY (tenant_id, device_id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id)
);
CREATE TABLE locations (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	code VARCHAR(32) NOT NULL,
	name VARCHAR(200) NOT NULL,
	price_list_id INTEGER,
	kds_warn_min INTEGER DEFAULT '8' NOT NULL,
	kds_late_min INTEGER DEFAULT '15' NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (tenant_id, code),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(price_list_id) REFERENCES price_lists (id)
);
CREATE TABLE items (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	sku VARCHAR(64) NOT NULL,
	name VARCHAR(200) NOT NULL,
	kind VARCHAR(16) NOT NULL,
	uom VARCHAR(8) NOT NULL,
	active BOOLEAN NOT NULL,
	group_id INTEGER,
	PRIMARY KEY (id),
	UNIQUE (tenant_id, sku),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(group_id) REFERENCES item_groups (id)
);
CREATE TABLE approvals (
	id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	action VARCHAR(32) NOT NULL,
	request_hash VARCHAR(64) NOT NULL,
	approver_id VARCHAR(36) NOT NULL,
	approver_role VARCHAR(16) NOT NULL,
	requested_by VARCHAR(36) NOT NULL,
	session_id VARCHAR(36) NOT NULL,
	device_id VARCHAR(36) NOT NULL,
	created_at DATETIME NOT NULL,
	expires_at DATETIME NOT NULL,
	used_at DATETIME,
	PRIMARY KEY (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(approver_id) REFERENCES staff (id),
	FOREIGN KEY(requested_by) REFERENCES staff (id)
);
CREATE TABLE registers (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	location_id INTEGER NOT NULL,
	code VARCHAR(32) NOT NULL,
	name VARCHAR(200) NOT NULL,
	active BOOLEAN NOT NULL,
	receipt_prefix VARCHAR(8),
	receipt_floor INTEGER DEFAULT '1' NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (tenant_id, code),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(location_id) REFERENCES locations (id)
);
CREATE TABLE products (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	sku VARCHAR(64) NOT NULL,
	name VARCHAR(200) NOT NULL,
	price_cents BIGINT NOT NULL,
	tax_category VARCHAR(32) NOT NULL,
	category VARCHAR(64) NOT NULL,
	active BOOLEAN NOT NULL,
	stock_mode VARCHAR(8) DEFAULT 'none' NOT NULL,
	stock_item_id INTEGER,
	stock_since DATETIME,
	group_id INTEGER,
	short_name VARCHAR(40),
	kind VARCHAR(16) DEFAULT 'standard' NOT NULL,
	hidden_at_till BOOLEAN DEFAULT false NOT NULL,
	description VARCHAR(500),
	version INTEGER DEFAULT '1' NOT NULL,
	prep_station VARCHAR(16) DEFAULT 'kitchen',
	variant_of_id INTEGER,
	variant_label VARCHAR(60),
	PRIMARY KEY (id),
	UNIQUE (tenant_id, sku),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(stock_item_id) REFERENCES items (id),
	FOREIGN KEY(group_id) REFERENCES product_groups (id),
	FOREIGN KEY(variant_of_id) REFERENCES products (id)
);
CREATE TABLE kitchens (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	location_id INTEGER NOT NULL,
	name VARCHAR(60) NOT NULL,
	printer_name VARCHAR(60),
	active BOOLEAN NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_kitchen_name UNIQUE (tenant_id, location_id, name),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(location_id) REFERENCES locations (id)
);
CREATE TABLE warehouses (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	location_id INTEGER NOT NULL,
	code VARCHAR(32) NOT NULL,
	name VARCHAR(100) NOT NULL,
	is_default BOOLEAN NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (tenant_id, code),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(location_id) REFERENCES locations (id)
);
CREATE TABLE item_packs (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	item_id INTEGER NOT NULL,
	name VARCHAR(60) NOT NULL,
	qty_micro BIGINT NOT NULL,
	barcode VARCHAR(32),
	supplier_id INTEGER,
	supplier_sku VARCHAR(64),
	active BOOLEAN DEFAULT true NOT NULL,
	created_by VARCHAR(64) NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT ck_item_pack_qty_positive CHECK (qty_micro > 0),
	CONSTRAINT ck_item_pack_sku_needs_supplier CHECK (supplier_sku IS NULL OR supplier_id IS NOT NULL),
	CONSTRAINT uq_item_pack_barcode UNIQUE (tenant_id, barcode),
	CONSTRAINT uq_item_pack_supplier_sku UNIQUE (tenant_id, supplier_id, supplier_sku),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(item_id) REFERENCES items (id),
	FOREIGN KEY(supplier_id) REFERENCES suppliers (id)
);
CREATE TABLE staff_roles (
	id INTEGER NOT NULL,
	staff_id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	role VARCHAR(16) NOT NULL,
	location_id INTEGER,
	PRIMARY KEY (id),
	CONSTRAINT uq_staff_role UNIQUE (staff_id, role, location_id),
	FOREIGN KEY(staff_id) REFERENCES staff (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(location_id) REFERENCES locations (id)
);
CREATE TABLE day_closures (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	location_id INTEGER NOT NULL,
	business_date DATE NOT NULL,
	z_no INTEGER NOT NULL,
	created_by VARCHAR(64) NOT NULL,
	created_at DATETIME NOT NULL,
	report_json TEXT NOT NULL,
	report_hash VARCHAR(64) NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_day_closure_day UNIQUE (tenant_id, location_id, business_date),
	CONSTRAINT uq_day_closure_no UNIQUE (tenant_id, location_id, z_no),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(location_id) REFERENCES locations (id)
);
CREATE TABLE product_availability (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	location_id INTEGER NOT NULL,
	product_id INTEGER NOT NULL,
	sold_out_at DATETIME NOT NULL,
	sold_out_by VARCHAR(64) NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_product_sold_out UNIQUE (tenant_id, location_id, product_id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(location_id) REFERENCES locations (id),
	FOREIGN KEY(product_id) REFERENCES products (id)
);
CREATE TABLE product_barcodes (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	product_id INTEGER NOT NULL,
	code VARCHAR(32) NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_barcode_code UNIQUE (tenant_id, code),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(product_id) REFERENCES products (id)
);
CREATE TABLE price_versions (
	id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	product_id INTEGER NOT NULL,
	price_list_id INTEGER,
	price_cents BIGINT,
	valid_from DATETIME NOT NULL,
	status VARCHAR(12) NOT NULL,
	reason VARCHAR(200),
	created_by VARCHAR(64) NOT NULL,
	created_at DATETIME NOT NULL,
	decided_by VARCHAR(64),
	decided_at DATETIME,
	decision_note VARCHAR(200),
	PRIMARY KEY (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(product_id) REFERENCES products (id),
	FOREIGN KEY(price_list_id) REFERENCES price_lists (id)
);
CREATE TABLE drawer_sessions (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	register_id INTEGER NOT NULL,
	status VARCHAR(16) NOT NULL,
	opened_by VARCHAR(64) NOT NULL,
	opened_at DATETIME NOT NULL,
	opening_float_cents BIGINT NOT NULL,
	cash_sales_cents BIGINT NOT NULL,
	sale_count INTEGER NOT NULL,
	cash_refunds_cents BIGINT NOT NULL,
	cash_in_cents BIGINT DEFAULT '0' NOT NULL,
	cash_out_cents BIGINT DEFAULT '0' NOT NULL,
	refund_count INTEGER NOT NULL,
	closed_by VARCHAR(64),
	closed_at DATETIME,
	expected_cents BIGINT,
	counted_cents BIGINT,
	variance_cents BIGINT,
	note TEXT,
	PRIMARY KEY (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(register_id) REFERENCES registers (id)
);
CREATE TABLE dining_tables (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	location_id INTEGER NOT NULL,
	code VARCHAR(32) NOT NULL,
	name VARCHAR(100) NOT NULL,
	active BOOLEAN NOT NULL,
	kind VARCHAR(16) DEFAULT 'table' NOT NULL,
	register_id INTEGER,
	seats INTEGER,
	map_row INTEGER,
	map_col INTEGER,
	PRIMARY KEY (id),
	UNIQUE (tenant_id, code),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(location_id) REFERENCES locations (id),
	FOREIGN KEY(register_id) REFERENCES registers (id)
);
CREATE TABLE kitchen_routes (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	location_id INTEGER NOT NULL,
	register_id INTEGER,
	station VARCHAR(16) NOT NULL,
	kitchen_id INTEGER NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(location_id) REFERENCES locations (id),
	FOREIGN KEY(register_id) REFERENCES registers (id),
	FOREIGN KEY(kitchen_id) REFERENCES kitchens (id)
);
CREATE TABLE supplier_documents (
	id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	supplier_id INTEGER NOT NULL,
	doc_type VARCHAR(16) NOT NULL,
	doc_no VARCHAR(64) NOT NULL,
	doc_date DATE NOT NULL,
	warehouse_id INTEGER NOT NULL,
	matches_document_id VARCHAR(36),
	status VARCHAR(16) NOT NULL,
	freight_cents BIGINT NOT NULL,
	review BOOLEAN DEFAULT false NOT NULL,
	created_by VARCHAR(64) NOT NULL,
	created_at DATETIME NOT NULL,
	posted_by VARCHAR(64),
	posted_at DATETIME,
	PRIMARY KEY (id),
	CONSTRAINT uq_supplier_document UNIQUE (tenant_id, supplier_id, doc_type, doc_no),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(supplier_id) REFERENCES suppliers (id),
	FOREIGN KEY(warehouse_id) REFERENCES warehouses (id)
);
CREATE TABLE supplier_item_names (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	supplier_id INTEGER NOT NULL,
	name_key VARCHAR(200) NOT NULL,
	name VARCHAR(200) NOT NULL,
	item_id INTEGER NOT NULL,
	pack_id INTEGER,
	confirmed_by VARCHAR(64) NOT NULL,
	confirmed_at DATETIME NOT NULL,
	changed_by VARCHAR(64),
	changed_at DATETIME,
	PRIMARY KEY (id),
	CONSTRAINT ck_supplier_name_key_nonempty CHECK (length(name_key) > 0),
	CONSTRAINT uq_supplier_item_name UNIQUE (tenant_id, supplier_id, name_key),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(supplier_id) REFERENCES suppliers (id),
	FOREIGN KEY(item_id) REFERENCES items (id),
	FOREIGN KEY(pack_id) REFERENCES item_packs (id)
);
CREATE TABLE stock_balances (
	tenant_id VARCHAR(64) NOT NULL,
	item_id INTEGER NOT NULL,
	warehouse_id INTEGER NOT NULL,
	qty_micro BIGINT NOT NULL,
	value_cents BIGINT NOT NULL,
	last_unit_cost_micro BIGINT NOT NULL,
	PRIMARY KEY (item_id, warehouse_id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(item_id) REFERENCES items (id),
	FOREIGN KEY(warehouse_id) REFERENCES warehouses (id)
);
CREATE TABLE stock_movements (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	item_id INTEGER NOT NULL,
	warehouse_id INTEGER NOT NULL,
	kind VARCHAR(24) NOT NULL,
	qty_micro BIGINT NOT NULL,
	value_cents BIGINT NOT NULL,
	cogs_cents BIGINT NOT NULL,
	ref_type VARCHAR(24) NOT NULL,
	ref_id VARCHAR(64) NOT NULL,
	ref_line INTEGER NOT NULL,
	negative_stock BOOLEAN NOT NULL,
	business_date DATE NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_stock_movement_ref UNIQUE (tenant_id, kind, ref_type, ref_id, ref_line, item_id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(item_id) REFERENCES items (id),
	FOREIGN KEY(warehouse_id) REFERENCES warehouses (id)
);
CREATE TABLE recipes (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	product_id INTEGER,
	output_item_id INTEGER,
	version INTEGER NOT NULL,
	valid_from DATE NOT NULL,
	yield_micro BIGINT NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(product_id) REFERENCES products (id),
	FOREIGN KEY(output_item_id) REFERENCES items (id)
);
CREATE TABLE stock_write_offs (
	id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	warehouse_id INTEGER NOT NULL,
	reason VARCHAR(16) NOT NULL,
	note VARCHAR(300),
	value_cents BIGINT NOT NULL,
	idempotency_key VARCHAR(64) NOT NULL,
	request_hash VARCHAR(64) NOT NULL,
	business_date DATE NOT NULL,
	created_by VARCHAR(64) NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_write_off_idempotency UNIQUE (tenant_id, idempotency_key),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(warehouse_id) REFERENCES warehouses (id)
);
CREATE TABLE stock_counts (
	id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	warehouse_id INTEGER NOT NULL,
	status VARCHAR(10) NOT NULL,
	as_of DATETIME NOT NULL,
	note VARCHAR(300),
	gain_cents BIGINT DEFAULT '0' NOT NULL,
	loss_cents BIGINT DEFAULT '0' NOT NULL,
	created_by VARCHAR(64) NOT NULL,
	created_at DATETIME NOT NULL,
	posted_by VARCHAR(64),
	posted_at DATETIME,
	PRIMARY KEY (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(warehouse_id) REFERENCES warehouses (id)
);
CREATE TABLE staff_register_grants (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	staff_id VARCHAR(36) NOT NULL,
	register_id INTEGER NOT NULL,
	created_by VARCHAR(36) NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_staff_register_grant UNIQUE (staff_id, register_id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(staff_id) REFERENCES staff (id),
	FOREIGN KEY(register_id) REFERENCES registers (id)
);
CREATE TABLE devices (
	id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	location_id INTEGER NOT NULL,
	register_id INTEGER,
	name VARCHAR(100) NOT NULL,
	token_hash VARCHAR(64) NOT NULL,
	enrolled_by VARCHAR(36) NOT NULL,
	created_at DATETIME NOT NULL,
	last_seen_at DATETIME,
	revoked_at DATETIME,
	failed_pin_attempts INTEGER NOT NULL,
	pin_locked_until DATETIME,
	PRIMARY KEY (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(location_id) REFERENCES locations (id),
	FOREIGN KEY(register_id) REFERENCES registers (id),
	UNIQUE (token_hash)
);
CREATE TABLE enrollment_codes (
	id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	code_hash VARCHAR(64) NOT NULL,
	location_id INTEGER NOT NULL,
	register_id INTEGER,
	device_name VARCHAR(100) NOT NULL,
	created_by VARCHAR(36) NOT NULL,
	created_at DATETIME NOT NULL,
	expires_at DATETIME NOT NULL,
	used_at DATETIME,
	device_id VARCHAR(36),
	PRIMARY KEY (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	UNIQUE (code_hash),
	FOREIGN KEY(location_id) REFERENCES locations (id),
	FOREIGN KEY(register_id) REFERENCES registers (id)
);
CREATE TABLE drawer_cash_movements (
	id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	register_id INTEGER NOT NULL,
	drawer_session_id INTEGER NOT NULL,
	sequence_no INTEGER NOT NULL,
	direction VARCHAR(3) NOT NULL,
	amount_cents BIGINT NOT NULL,
	reason_code VARCHAR(32) NOT NULL,
	reason_text VARCHAR(300) NOT NULL,
	actor VARCHAR(64) NOT NULL,
	approval_id VARCHAR(36),
	idempotency_key VARCHAR(128) NOT NULL,
	request_hash VARCHAR(64) NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_drawer_cash_move_key UNIQUE (tenant_id, idempotency_key),
	CONSTRAINT uq_drawer_cash_move_seq UNIQUE (tenant_id, sequence_no),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(register_id) REFERENCES registers (id),
	FOREIGN KEY(drawer_session_id) REFERENCES drawer_sessions (id)
);
CREATE TABLE sales (
	id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	receipt_no INTEGER NOT NULL,
	register_id INTEGER NOT NULL,
	drawer_session_id INTEGER NOT NULL,
	cashier_id VARCHAR(64) NOT NULL,
	device_id VARCHAR(36),
	session_id VARCHAR(36),
	idempotency_key VARCHAR(128) NOT NULL,
	request_hash VARCHAR(64) NOT NULL,
	correlation_id VARCHAR(36) NOT NULL,
	created_at DATETIME NOT NULL,
	business_date DATE NOT NULL,
	payment_method VARCHAR(16) NOT NULL,
	net_cents BIGINT NOT NULL,
	vat_cents BIGINT NOT NULL,
	total_cents BIGINT NOT NULL,
	cash_rounding_cents BIGINT NOT NULL,
	cash_due_cents BIGINT NOT NULL,
	tendered_cents BIGINT NOT NULL,
	change_cents BIGINT NOT NULL,
	register_receipt_no INTEGER,
	receipt_label VARCHAR(24),
	stock_warehouse_id INTEGER,
	consumption_planned BOOLEAN DEFAULT false NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_sale_idempotency UNIQUE (tenant_id, idempotency_key),
	CONSTRAINT uq_sale_receipt_no UNIQUE (tenant_id, receipt_no),
	CONSTRAINT uq_sale_register_receipt UNIQUE (tenant_id, register_id, register_receipt_no),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(register_id) REFERENCES registers (id),
	FOREIGN KEY(drawer_session_id) REFERENCES drawer_sessions (id),
	FOREIGN KEY(stock_warehouse_id) REFERENCES warehouses (id)
);
CREATE TABLE supplier_document_lines (
	id INTEGER NOT NULL,
	document_id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	line_no INTEGER NOT NULL,
	item_id INTEGER NOT NULL,
	qty_micro BIGINT NOT NULL,
	net_cents BIGINT NOT NULL,
	vat_rate_bp INTEGER NOT NULL,
	vat_recoverable BOOLEAN NOT NULL,
	pack_id INTEGER,
	pack_count INTEGER,
	supplier_name VARCHAR(200),
	supplier_code VARCHAR(64),
	PRIMARY KEY (id),
	CONSTRAINT ck_doc_line_pack_pair CHECK ((pack_id IS NULL AND pack_count IS NULL) OR (pack_id IS NOT NULL AND pack_count IS NOT NULL AND pack_count > 0)),
	FOREIGN KEY(document_id) REFERENCES supplier_documents (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(item_id) REFERENCES items (id),
	CONSTRAINT fk_doc_line_pack FOREIGN KEY(pack_id) REFERENCES item_packs (id)
);
CREATE TABLE receiving_checks (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	document_id VARCHAR(36) NOT NULL,
	line_no INTEGER NOT NULL,
	status VARCHAR(8) NOT NULL,
	received_qty_micro BIGINT NOT NULL,
	received_net_cents BIGINT NOT NULL,
	note VARCHAR(200),
	checked_by VARCHAR(64) NOT NULL,
	checked_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT ck_receiving_check_status CHECK (status IN ('ok', 'short', 'damaged', 'extra')),
	CONSTRAINT ck_receiving_check_nonneg CHECK (received_qty_micro >= 0 AND received_net_cents >= 0),
	CONSTRAINT ck_receiving_check_nothing_free CHECK (received_qty_micro > 0 OR received_net_cents = 0),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(document_id) REFERENCES supplier_documents (id)
);
CREATE TABLE supplier_returns (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	document_id VARCHAR(36) NOT NULL,
	return_no VARCHAR(64) NOT NULL,
	item_id INTEGER NOT NULL,
	qty_micro BIGINT NOT NULL,
	value_cents BIGINT NOT NULL,
	ref_line INTEGER NOT NULL,
	business_date DATE NOT NULL,
	returned_by VARCHAR(64),
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_supplier_return UNIQUE (tenant_id, document_id, return_no, item_id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(document_id) REFERENCES supplier_documents (id),
	FOREIGN KEY(item_id) REFERENCES items (id)
);
CREATE TABLE recipe_lines (
	id INTEGER NOT NULL,
	recipe_id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	item_id INTEGER NOT NULL,
	qty_micro BIGINT NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(recipe_id) REFERENCES recipes (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(item_id) REFERENCES items (id)
);
CREATE TABLE production_batches (
	id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	recipe_id INTEGER NOT NULL,
	warehouse_id INTEGER NOT NULL,
	output_item_id INTEGER NOT NULL,
	output_qty_micro BIGINT NOT NULL,
	cost_cents BIGINT NOT NULL,
	idempotency_key VARCHAR(128) NOT NULL,
	created_by VARCHAR(64) NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_batch_idempotency UNIQUE (tenant_id, idempotency_key),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(recipe_id) REFERENCES recipes (id),
	FOREIGN KEY(warehouse_id) REFERENCES warehouses (id),
	FOREIGN KEY(output_item_id) REFERENCES items (id)
);
CREATE TABLE stock_count_lines (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	count_id VARCHAR(36) NOT NULL,
	item_id INTEGER NOT NULL,
	counted_qty_micro BIGINT,
	confirm_zero BOOLEAN DEFAULT 0 NOT NULL,
	book_qty_micro BIGINT,
	adjustment_qty_micro BIGINT,
	adjustment_value_cents BIGINT,
	PRIMARY KEY (id),
	CONSTRAINT uq_stock_count_line UNIQUE (count_id, item_id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(count_id) REFERENCES stock_counts (id),
	FOREIGN KEY(item_id) REFERENCES items (id)
);
CREATE TABLE auth_sessions (
	id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	token_hash VARCHAR(64) NOT NULL,
	staff_id VARCHAR(36) NOT NULL,
	device_id VARCHAR(36),
	kind VARCHAR(8) NOT NULL,
	mfa BOOLEAN NOT NULL,
	created_at DATETIME NOT NULL,
	last_seen_at DATETIME NOT NULL,
	expires_at DATETIME NOT NULL,
	revoked_at DATETIME,
	PRIMARY KEY (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	UNIQUE (token_hash),
	FOREIGN KEY(staff_id) REFERENCES staff (id),
	FOREIGN KEY(device_id) REFERENCES devices (id)
);
CREATE TABLE sale_lines (
	id INTEGER NOT NULL,
	sale_id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	line_no INTEGER NOT NULL,
	product_id INTEGER NOT NULL,
	sku VARCHAR(64) NOT NULL,
	name VARCHAR(200) NOT NULL,
	unit_price_cents BIGINT NOT NULL,
	quantity INTEGER NOT NULL,
	note VARCHAR(140),
	discount_pct INTEGER,
	discount_reason VARCHAR(20),
	discount_cents BIGINT DEFAULT '0' NOT NULL,
	gross_cents BIGINT NOT NULL,
	tax_category VARCHAR(32) NOT NULL,
	vat_rate_bp INTEGER NOT NULL,
	vat_cents BIGINT NOT NULL,
	net_cents BIGINT NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(sale_id) REFERENCES sales (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(product_id) REFERENCES products (id)
);
CREATE TABLE sale_refund_state (
	sale_id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	refunded_gross_cents BIGINT NOT NULL,
	refunded_cash_cents BIGINT NOT NULL,
	PRIMARY KEY (sale_id),
	FOREIGN KEY(sale_id) REFERENCES sales (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id)
);
CREATE TABLE refunds (
	id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	refund_no INTEGER NOT NULL,
	original_sale_id VARCHAR(36) NOT NULL,
	register_id INTEGER NOT NULL,
	drawer_session_id INTEGER NOT NULL,
	cashier_id VARCHAR(64) NOT NULL,
	approved_by VARCHAR(64) NOT NULL,
	approver_role VARCHAR(32) NOT NULL,
	device_id VARCHAR(36),
	session_id VARCHAR(36),
	reason VARCHAR(500) NOT NULL,
	idempotency_key VARCHAR(128) NOT NULL,
	request_hash VARCHAR(64) NOT NULL,
	correlation_id VARCHAR(36) NOT NULL,
	created_at DATETIME NOT NULL,
	business_date DATE NOT NULL,
	payment_method VARCHAR(16) NOT NULL,
	total_cents BIGINT NOT NULL,
	vat_cents BIGINT NOT NULL,
	net_cents BIGINT NOT NULL,
	cash_rounding_cents BIGINT NOT NULL,
	cash_paid_cents BIGINT NOT NULL,
	card_refund_cents BIGINT DEFAULT '0' NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_refund_idempotency UNIQUE (tenant_id, idempotency_key),
	CONSTRAINT uq_refund_no UNIQUE (tenant_id, refund_no),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(original_sale_id) REFERENCES sales (id),
	FOREIGN KEY(register_id) REFERENCES registers (id),
	FOREIGN KEY(drawer_session_id) REFERENCES drawer_sessions (id)
);
CREATE TABLE orders (
	id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	location_id INTEGER NOT NULL,
	table_id INTEGER NOT NULL,
	status VARCHAR(16) NOT NULL,
	version INTEGER NOT NULL,
	opened_by VARCHAR(64) NOT NULL,
	created_at DATETIME NOT NULL,
	updated_at DATETIME NOT NULL,
	sale_id VARCHAR(36),
	merged_into VARCHAR(36),
	fired_course INTEGER DEFAULT '1' NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(location_id) REFERENCES locations (id),
	FOREIGN KEY(table_id) REFERENCES dining_tables (id),
	UNIQUE (sale_id),
	FOREIGN KEY(sale_id) REFERENCES sales (id),
	FOREIGN KEY(merged_into) REFERENCES orders (id)
);
CREATE TABLE sale_consumption_plans (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	sale_id VARCHAR(36) NOT NULL,
	ref_line INTEGER NOT NULL,
	item_id INTEGER NOT NULL,
	warehouse_id INTEGER NOT NULL,
	qty_micro BIGINT NOT NULL,
	recipe_id INTEGER,
	recipe_version INTEGER,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_sale_consumption_plan UNIQUE (tenant_id, sale_id, ref_line, item_id),
	CONSTRAINT ck_sale_consumption_plan_qty CHECK (qty_micro > 0),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(sale_id) REFERENCES sales (id),
	FOREIGN KEY(item_id) REFERENCES items (id),
	FOREIGN KEY(warehouse_id) REFERENCES warehouses (id),
	FOREIGN KEY(recipe_id) REFERENCES recipes (id)
);
CREATE TABLE refund_allocations (
	sale_line_id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	sale_id VARCHAR(36) NOT NULL,
	original_quantity INTEGER NOT NULL,
	refunded_quantity INTEGER NOT NULL,
	refunded_gross_cents BIGINT NOT NULL,
	refunded_vat_cents BIGINT NOT NULL,
	PRIMARY KEY (sale_line_id),
	FOREIGN KEY(sale_line_id) REFERENCES sale_lines (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(sale_id) REFERENCES sales (id)
);
CREATE TABLE refund_lines (
	id INTEGER NOT NULL,
	refund_id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	line_no INTEGER NOT NULL,
	sale_line_id INTEGER NOT NULL,
	sku VARCHAR(64) NOT NULL,
	name VARCHAR(200) NOT NULL,
	unit_price_cents BIGINT NOT NULL,
	quantity INTEGER NOT NULL,
	gross_cents BIGINT NOT NULL,
	vat_rate_bp INTEGER NOT NULL,
	vat_cents BIGINT NOT NULL,
	net_cents BIGINT NOT NULL,
	disposition VARCHAR(8) DEFAULT 'none' NOT NULL,
	waste_reason VARCHAR(200),
	PRIMARY KEY (id),
	FOREIGN KEY(refund_id) REFERENCES refunds (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(sale_line_id) REFERENCES sale_lines (id)
);
CREATE TABLE order_lines (
	id INTEGER NOT NULL,
	order_id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	product_id INTEGER NOT NULL,
	quantity INTEGER NOT NULL,
	sent_quantity INTEGER NOT NULL,
	unit_price_cents BIGINT,
	note VARCHAR(140),
	discount_pct INTEGER,
	discount_reason VARCHAR(20),
	discount_text VARCHAR(140),
	discount_by VARCHAR(64),
	discount_approved_by VARCHAR(64),
	course INTEGER,
	PRIMARY KEY (id),
	UNIQUE (order_id, product_id),
	FOREIGN KEY(order_id) REFERENCES orders (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(product_id) REFERENCES products (id)
);
CREATE TABLE kitchen_tickets (
	id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	location_id INTEGER NOT NULL,
	order_id VARCHAR(36),
	sale_id VARCHAR(36),
	kind VARCHAR(8) DEFAULT 'table' NOT NULL,
	ticket_no INTEGER NOT NULL,
	table_name VARCHAR(100) NOT NULL,
	status VARCHAR(16) NOT NULL,
	idempotency_key VARCHAR(128) NOT NULL,
	created_at DATETIME NOT NULL,
	ready_at DATETIME,
	PRIMARY KEY (id),
	CONSTRAINT uq_ticket_idempotency UNIQUE (tenant_id, idempotency_key),
	CONSTRAINT uq_ticket_no UNIQUE (tenant_id, ticket_no),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(location_id) REFERENCES locations (id),
	FOREIGN KEY(order_id) REFERENCES orders (id),
	UNIQUE (sale_id),
	FOREIGN KEY(sale_id) REFERENCES sales (id)
);
CREATE TABLE order_line_moves (
	id INTEGER NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	from_order_id VARCHAR(36) NOT NULL,
	to_order_id VARCHAR(36) NOT NULL,
	product_id INTEGER NOT NULL,
	quantity INTEGER NOT NULL,
	sent_quantity INTEGER NOT NULL,
	moved_by VARCHAR(64) NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(from_order_id) REFERENCES orders (id),
	FOREIGN KEY(to_order_id) REFERENCES orders (id),
	FOREIGN KEY(product_id) REFERENCES products (id)
);
CREATE TABLE payments (
	id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	order_id VARCHAR(36) NOT NULL,
	sale_id VARCHAR(36),
	invoice_id VARCHAR(36),
	method VARCHAR(8) NOT NULL,
	status VARCHAR(10) NOT NULL,
	amount_cents BIGINT NOT NULL,
	rounding_cents BIGINT NOT NULL,
	tendered_cents BIGINT NOT NULL,
	change_cents BIGINT NOT NULL,
	register_id INTEGER NOT NULL,
	drawer_session_id INTEGER,
	provider_ref VARCHAR(64),
	idempotency_key VARCHAR(128) NOT NULL,
	request_hash VARCHAR(64) NOT NULL,
	created_by VARCHAR(64) NOT NULL,
	created_at DATETIME NOT NULL,
	updated_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_payment_idempotency UNIQUE (tenant_id, idempotency_key),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(order_id) REFERENCES orders (id),
	FOREIGN KEY(sale_id) REFERENCES sales (id),
	FOREIGN KEY(register_id) REFERENCES registers (id),
	FOREIGN KEY(drawer_session_id) REFERENCES drawer_sessions (id)
);
CREATE TABLE customer_invoices (
	id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	invoice_no INTEGER NOT NULL,
	reference_no VARCHAR(20) NOT NULL,
	order_id VARCHAR(36) NOT NULL,
	sale_id VARCHAR(36),
	customer_name VARCHAR(200) NOT NULL,
	customer_code VARCHAR(32),
	amount_cents BIGINT NOT NULL,
	paid_cents BIGINT NOT NULL,
	credited_cents BIGINT DEFAULT '0' NOT NULL,
	status VARCHAR(16) NOT NULL,
	due_date DATE NOT NULL,
	created_by VARCHAR(64) NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_customer_invoice_no UNIQUE (tenant_id, invoice_no),
	CONSTRAINT uq_customer_invoice_ref UNIQUE (tenant_id, reference_no),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(order_id) REFERENCES orders (id),
	FOREIGN KEY(sale_id) REFERENCES sales (id)
);
CREATE TABLE kitchen_ticket_lines (
	id INTEGER NOT NULL,
	ticket_id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	product_id INTEGER NOT NULL,
	name VARCHAR(200) NOT NULL,
	quantity INTEGER NOT NULL,
	station VARCHAR(16),
	note VARCHAR(140),
	kitchen_id INTEGER,
	ready_at DATETIME,
	started_at DATETIME,
	course INTEGER,
	PRIMARY KEY (id),
	FOREIGN KEY(ticket_id) REFERENCES kitchen_tickets (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(product_id) REFERENCES products (id),
	FOREIGN KEY(kitchen_id) REFERENCES kitchens (id)
);
CREATE TABLE order_voids (
	id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	order_id VARCHAR(36) NOT NULL,
	ticket_id VARCHAR(36) NOT NULL,
	product_id INTEGER NOT NULL,
	name VARCHAR(200) NOT NULL,
	quantity INTEGER NOT NULL,
	reason_code VARCHAR(20) NOT NULL,
	reason_text VARCHAR(300),
	voided_by VARCHAR(64) NOT NULL,
	approved_by VARCHAR(64),
	approval_id VARCHAR(36),
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(order_id) REFERENCES orders (id),
	UNIQUE (ticket_id),
	FOREIGN KEY(ticket_id) REFERENCES kitchen_tickets (id),
	FOREIGN KEY(product_id) REFERENCES products (id)
);
CREATE TABLE card_refund_attempts (
	id VARCHAR(36) NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	sale_id VARCHAR(36) NOT NULL,
	payment_id VARCHAR(36) NOT NULL,
	register_id INTEGER NOT NULL,
	idempotency_key VARCHAR(128) NOT NULL,
	request_hash VARCHAR(64) NOT NULL,
	amount_cents BIGINT NOT NULL,
	status VARCHAR(10) NOT NULL,
	refund_id VARCHAR(36),
	cashier_id VARCHAR(64) NOT NULL,
	approved_by VARCHAR(64) NOT NULL,
	approver_role VARCHAR(32) NOT NULL,
	provider_ref VARCHAR(64),
	detail VARCHAR(300),
	created_at DATETIME NOT NULL,
	updated_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_card_refund_idempotency UNIQUE (tenant_id, idempotency_key),
	FOREIGN KEY(tenant_id) REFERENCES tenants (id),
	FOREIGN KEY(sale_id) REFERENCES sales (id),
	FOREIGN KEY(payment_id) REFERENCES payments (id),
	FOREIGN KEY(register_id) REFERENCES registers (id),
	FOREIGN KEY(refund_id) REFERENCES refunds (id)
);
CREATE INDEX ix_product_groups_tenant_id ON product_groups (tenant_id);
CREATE INDEX ix_price_lists_tenant_id ON price_lists (tenant_id);
CREATE INDEX ix_ai_proposals_tenant_id ON ai_proposals (tenant_id);
CREATE INDEX ix_ai_proposals_status ON ai_proposals (tenant_id, status, created_at);
CREATE INDEX ix_outbox_events_tenant_id ON outbox_events (tenant_id);
CREATE INDEX ix_event_inbox_tenant_id ON event_inbox (tenant_id);
CREATE INDEX ix_export_queue_tenant_id ON export_queue (tenant_id);
CREATE INDEX ix_event_dead_letters_tenant_id ON event_dead_letters (tenant_id);
CREATE INDEX ix_bank_transactions_tenant_id ON bank_transactions (tenant_id);
CREATE INDEX ix_mock_terminal_txns_tenant_id ON mock_terminal_txns (tenant_id);
CREATE INDEX ix_mock_terminal_refunds_tenant_id ON mock_terminal_refunds (tenant_id);
CREATE INDEX ix_mock_terminal_refunds_payment_id ON mock_terminal_refunds (payment_id);
CREATE INDEX ix_item_groups_tenant_id ON item_groups (tenant_id);
CREATE INDEX ix_suppliers_tenant_id ON suppliers (tenant_id);
CREATE INDEX ix_staff_tenant_id ON staff (tenant_id);
CREATE INDEX ix_auth_events_tenant_id ON auth_events (tenant_id);
CREATE INDEX ix_device_journal_tenant_id ON device_journal (tenant_id);
CREATE INDEX ix_sync_outbox_tenant_id ON sync_outbox (tenant_id);
CREATE INDEX ix_device_inbox_tenant_id ON device_inbox (tenant_id);
CREATE INDEX ix_locations_tenant_id ON locations (tenant_id);
CREATE INDEX ix_items_group_id ON items (group_id);
CREATE INDEX ix_items_tenant_id ON items (tenant_id);
CREATE INDEX ix_approvals_tenant_id ON approvals (tenant_id);
CREATE INDEX ix_registers_tenant_id ON registers (tenant_id);
CREATE INDEX ix_products_tenant_id ON products (tenant_id);
CREATE INDEX ix_products_variant_of_id ON products (variant_of_id);
CREATE INDEX ix_kitchens_tenant_id ON kitchens (tenant_id);
CREATE INDEX ix_warehouses_tenant_id ON warehouses (tenant_id);
CREATE INDEX ix_item_packs_tenant_id ON item_packs (tenant_id);
CREATE INDEX ix_item_packs_item_id ON item_packs (item_id);
CREATE INDEX ix_staff_roles_staff_id ON staff_roles (staff_id);
CREATE INDEX ix_day_closures_location_id ON day_closures (location_id);
CREATE INDEX ix_day_closures_tenant_id ON day_closures (tenant_id);
CREATE INDEX ix_product_availability_tenant_id ON product_availability (tenant_id);
CREATE INDEX ix_product_barcodes_tenant_id ON product_barcodes (tenant_id);
CREATE INDEX ix_product_barcodes_product_id ON product_barcodes (product_id);
CREATE INDEX ix_price_versions_lookup ON price_versions (tenant_id, product_id, price_list_id, status, valid_from);
CREATE INDEX ix_price_versions_product_id ON price_versions (product_id);
CREATE INDEX ix_price_versions_tenant_id ON price_versions (tenant_id);
CREATE INDEX ix_drawer_sessions_tenant_id ON drawer_sessions (tenant_id);
CREATE INDEX ix_drawer_sessions_register_id ON drawer_sessions (register_id);
CREATE UNIQUE INDEX uq_one_open_drawer_per_register ON drawer_sessions (register_id) WHERE status = 'open';
CREATE INDEX ix_dining_tables_tenant_id ON dining_tables (tenant_id);
CREATE UNIQUE INDEX uq_table_map_cell ON dining_tables (tenant_id, location_id, map_row, map_col) WHERE active AND map_row IS NOT NULL AND map_col IS NOT NULL;
CREATE INDEX ix_kitchen_routes_tenant_id ON kitchen_routes (tenant_id);
CREATE UNIQUE INDEX uq_kitchen_route_register ON kitchen_routes (tenant_id, register_id, station) WHERE register_id IS NOT NULL;
CREATE UNIQUE INDEX uq_kitchen_route_default ON kitchen_routes (tenant_id, location_id, station) WHERE register_id IS NULL;
CREATE INDEX ix_supplier_documents_tenant_id ON supplier_documents (tenant_id);
CREATE INDEX ix_supplier_item_names_tenant_id ON supplier_item_names (tenant_id);
CREATE INDEX ix_stock_balances_tenant_id ON stock_balances (tenant_id);
CREATE INDEX ix_stock_movements_item_id ON stock_movements (item_id);
CREATE INDEX ix_stock_movements_tenant_id ON stock_movements (tenant_id);
CREATE INDEX ix_recipes_tenant_id ON recipes (tenant_id);
CREATE INDEX ix_stock_write_offs_tenant_id ON stock_write_offs (tenant_id);
CREATE INDEX ix_stock_counts_warehouse_status ON stock_counts (tenant_id, warehouse_id, status);
CREATE INDEX ix_stock_counts_tenant_id ON stock_counts (tenant_id);
CREATE INDEX ix_staff_register_grants_staff_id ON staff_register_grants (staff_id);
CREATE INDEX ix_staff_register_grants_tenant_id ON staff_register_grants (tenant_id);
CREATE INDEX ix_devices_tenant_id ON devices (tenant_id);
CREATE INDEX ix_enrollment_codes_tenant_id ON enrollment_codes (tenant_id);
CREATE INDEX ix_drawer_cash_movements_register_id ON drawer_cash_movements (register_id);
CREATE INDEX ix_drawer_cash_movements_drawer_session_id ON drawer_cash_movements (drawer_session_id);
CREATE INDEX ix_drawer_cash_movements_tenant_id ON drawer_cash_movements (tenant_id);
CREATE INDEX ix_sales_tenant_id ON sales (tenant_id);
CREATE INDEX ix_sales_business_date ON sales (business_date);
CREATE INDEX ix_sales_register_id ON sales (register_id);
CREATE INDEX ix_sales_drawer_session_id ON sales (drawer_session_id);
CREATE INDEX ix_supplier_document_lines_document_id ON supplier_document_lines (document_id);
CREATE INDEX ix_receiving_checks_document_id ON receiving_checks (document_id);
CREATE INDEX ix_receiving_checks_tenant_id ON receiving_checks (tenant_id);
CREATE INDEX ix_supplier_returns_document_id ON supplier_returns (document_id);
CREATE INDEX ix_supplier_returns_tenant_id ON supplier_returns (tenant_id);
CREATE INDEX ix_recipe_lines_recipe_id ON recipe_lines (recipe_id);
CREATE INDEX ix_production_batches_tenant_id ON production_batches (tenant_id);
CREATE INDEX ix_stock_count_lines_count_id ON stock_count_lines (count_id);
CREATE INDEX ix_stock_count_lines_tenant_id ON stock_count_lines (tenant_id);
CREATE INDEX ix_auth_sessions_staff_id ON auth_sessions (staff_id);
CREATE INDEX ix_auth_sessions_tenant_id ON auth_sessions (tenant_id);
CREATE INDEX ix_auth_sessions_device_id ON auth_sessions (device_id);
CREATE INDEX ix_sale_lines_sale_id ON sale_lines (sale_id);
CREATE INDEX ix_sale_refund_state_tenant_id ON sale_refund_state (tenant_id);
CREATE INDEX ix_refunds_tenant_id ON refunds (tenant_id);
CREATE INDEX ix_refunds_drawer_session_id ON refunds (drawer_session_id);
CREATE INDEX ix_refunds_original_sale_id ON refunds (original_sale_id);
CREATE INDEX ix_refunds_business_date ON refunds (business_date);
CREATE INDEX ix_refunds_register_id ON refunds (register_id);
CREATE INDEX ix_orders_tenant_id ON orders (tenant_id);
CREATE INDEX ix_orders_table_id ON orders (table_id);
CREATE UNIQUE INDEX uq_one_open_order_per_table ON orders (table_id) WHERE status IN ('open', 'partially_paid');
CREATE INDEX ix_sale_consumption_plans_tenant_id ON sale_consumption_plans (tenant_id);
CREATE INDEX ix_sale_consumption_plans_sale_id ON sale_consumption_plans (sale_id);
CREATE INDEX ix_refund_allocations_tenant_id ON refund_allocations (tenant_id);
CREATE INDEX ix_refund_allocations_sale_id ON refund_allocations (sale_id);
CREATE INDEX ix_refund_lines_refund_id ON refund_lines (refund_id);
CREATE INDEX ix_refund_lines_sale_line_id ON refund_lines (sale_line_id);
CREATE INDEX ix_order_lines_order_id ON order_lines (order_id);
CREATE INDEX ix_kitchen_tickets_order_id ON kitchen_tickets (order_id);
CREATE INDEX ix_kitchen_tickets_tenant_id ON kitchen_tickets (tenant_id);
CREATE INDEX ix_order_line_moves_from_order_id ON order_line_moves (from_order_id);
CREATE INDEX ix_order_line_moves_to_order_id ON order_line_moves (to_order_id);
CREATE INDEX ix_order_line_moves_tenant_id ON order_line_moves (tenant_id);
CREATE INDEX ix_payments_tenant_id ON payments (tenant_id);
CREATE INDEX ix_payments_order_id ON payments (order_id);
CREATE INDEX ix_payments_sale_id ON payments (sale_id);
CREATE INDEX ix_customer_invoices_tenant_id ON customer_invoices (tenant_id);
CREATE INDEX ix_kitchen_ticket_lines_ticket_id ON kitchen_ticket_lines (ticket_id);
CREATE INDEX ix_order_voids_tenant_id ON order_voids (tenant_id);
CREATE INDEX ix_order_voids_order_id ON order_voids (order_id);
CREATE INDEX ix_card_refund_attempts_tenant_id ON card_refund_attempts (tenant_id);
CREATE INDEX ix_card_refund_attempts_sale_id ON card_refund_attempts (sale_id);
CREATE UNIQUE INDEX uq_one_open_card_refund_per_sale ON card_refund_attempts (sale_id) WHERE status IN ('sending', 'unknown', 'approved');
