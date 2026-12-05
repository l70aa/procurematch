CREATE TABLE IF NOT EXISTS purchase_orders (
    po_ref TEXT NOT NULL,
    po_line INTEGER NOT NULL CHECK (po_line > 0),
    supplier TEXT NOT NULL,
    quantity BIGINT NOT NULL CHECK (quantity > 0),
    unit_cents BIGINT NOT NULL CHECK (unit_cents >= 0),
    currency CHAR(3) NOT NULL DEFAULT 'USD',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (po_ref, po_line)
);

CREATE TABLE IF NOT EXISTS receipts (
    receipt_id TEXT PRIMARY KEY,
    po_ref TEXT NOT NULL,
    po_line INTEGER NOT NULL,
    received_on DATE NOT NULL,
    quantity BIGINT NOT NULL CHECK (quantity > 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (po_ref, po_line) REFERENCES purchase_orders (po_ref, po_line)
);

CREATE TABLE IF NOT EXISTS invoice_headers (
    invoice_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
    supplier TEXT NOT NULL,
    invoice_no TEXT NOT NULL,
    invoice_date DATE NOT NULL,
    currency CHAR(3) NOT NULL DEFAULT 'USD',
    owner TEXT NOT NULL DEFAULT 'Unassigned',
    status TEXT NOT NULL DEFAULT 'pending_review'
        CHECK (status IN ('pending_review', 'matched', 'approved', 'rejected', 'overridden', 'superseded')),
    imported_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    status_changed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    first_pass_outcome TEXT NOT NULL DEFAULT 'pending',
    first_pass_line_count INTEGER NOT NULL DEFAULT 0,
    first_pass_matched_lines INTEGER NOT NULL DEFAULT 0,
    UNIQUE (document_id, revision)
);
ALTER TABLE invoice_headers DROP CONSTRAINT IF EXISTS invoice_headers_status_check;
ALTER TABLE invoice_headers ADD CONSTRAINT invoice_headers_status_check
    CHECK (status IN ('pending_review', 'matched', 'approved', 'rejected', 'overridden', 'superseded'));

CREATE INDEX IF NOT EXISTS invoice_headers_supplier_invoice_idx
    ON invoice_headers (lower(supplier), lower(invoice_no), revision);
CREATE INDEX IF NOT EXISTS invoice_headers_status_owner_idx
    ON invoice_headers (status, owner, invoice_date DESC);

CREATE TABLE IF NOT EXISTS invoice_lines (
    invoice_id TEXT NOT NULL REFERENCES invoice_headers (invoice_id) ON DELETE CASCADE,
    document_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    line_no INTEGER NOT NULL CHECK (line_no > 0),
    po_ref TEXT NOT NULL,
    po_line INTEGER NOT NULL CHECK (po_line > 0),
    quantity BIGINT NOT NULL CHECK (quantity > 0),
    unit_cents BIGINT NOT NULL CHECK (unit_cents >= 0),
    PRIMARY KEY (invoice_id, line_no)
);

CREATE INDEX IF NOT EXISTS invoice_lines_po_idx ON invoice_lines (po_ref, po_line);

CREATE TABLE IF NOT EXISTS invoice_actions (
    action_id BIGSERIAL PRIMARY KEY,
    invoice_id TEXT NOT NULL REFERENCES invoice_headers (invoice_id),
    action TEXT NOT NULL CHECK (action IN ('approve', 'reject', 'override', 'assign', 'system_resolve', 'system_reopen')),
    reviewer TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    finding_id TEXT,
    owner TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE invoice_actions DROP CONSTRAINT IF EXISTS invoice_actions_action_check;
ALTER TABLE invoice_actions ADD CONSTRAINT invoice_actions_action_check
    CHECK (action IN ('approve', 'reject', 'override', 'assign', 'system_resolve', 'system_reopen'));
CREATE INDEX IF NOT EXISTS invoice_actions_history_idx
    ON invoice_actions (invoice_id, created_at DESC);

CREATE TABLE IF NOT EXISTS invoice_findings (
    finding_id TEXT PRIMARY KEY,
    invoice_id TEXT NOT NULL REFERENCES invoice_headers (invoice_id) ON DELETE CASCADE,
    line_no INTEGER NOT NULL,
    reason TEXT NOT NULL,
    owner TEXT NOT NULL CHECK (owner IN ('Warehouse', 'Purchasing', 'Finance')),
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved', 'overridden', 'superseded')),
    amount_cents BIGINT NOT NULL DEFAULT 0,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at TIMESTAMPTZ,
    UNIQUE (invoice_id, line_no, reason)
);
ALTER TABLE invoice_findings DROP CONSTRAINT IF EXISTS invoice_findings_status_check;
ALTER TABLE invoice_findings ADD CONSTRAINT invoice_findings_status_check
    CHECK (status IN ('open', 'resolved', 'overridden', 'superseded'));
CREATE INDEX IF NOT EXISTS invoice_findings_queue_idx
    ON invoice_findings (status, owner, first_seen_at);

CREATE TABLE IF NOT EXISTS workflow_outbox (
    event_id BIGSERIAL PRIMARY KEY,
    event_type TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    payload JSONB NOT NULL,
    status TEXT NOT NULL DEFAULT 'ready' CHECK (status IN ('ready', 'claimed', 'delivered', 'dead')),
    attempts INTEGER NOT NULL DEFAULT 0,
    available_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    claimed_by TEXT,
    lease_until TIMESTAMPTZ,
    last_error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    delivered_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS workflow_outbox_claim_idx
    ON workflow_outbox (status, available_at, event_id);

CREATE TABLE IF NOT EXISTS workflow_messages (
    message_id BIGSERIAL PRIMARY KEY,
    event_id BIGINT NOT NULL UNIQUE REFERENCES workflow_outbox (event_id),
    finding_id TEXT,
    invoice_id TEXT,
    event_type TEXT NOT NULL,
    owner TEXT,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    delivery_status TEXT NOT NULL DEFAULT 'simulated',
    delivered_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS workflow_messages_inbox_idx
    ON workflow_messages (delivered_at DESC);

CREATE TABLE IF NOT EXISTS import_batches (
    import_id BIGSERIAL PRIMARY KEY,
    dataset TEXT NOT NULL CHECK (dataset IN ('purchase_orders', 'receipts', 'invoice_lines')),
    filename TEXT NOT NULL DEFAULT '',
    sha256 CHAR(64) NOT NULL,
    rows_imported INTEGER NOT NULL,
    UNIQUE (dataset, sha256),
    imported_by TEXT NOT NULL DEFAULT 'system',
    imported_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS import_batches_dataset_sha256_idx
    ON import_batches (dataset, sha256);
