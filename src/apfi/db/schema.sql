-- AP Intelligence Platform: the ledger of one session workspace (SQLite).
--
-- Money is INTEGER cents. Quantities and unit prices are exact decimal TEXT. Dates are ISO TEXT.
-- The financial invariants are enforced here, by the database, and not only by the application:
--   * a journal entry posts only if it balances, has at least two lines and its period is open;
--   * posted entries and their lines are never updated or deleted; corrections are reversing entries;
--   * an invoice is posted at most once, only when approved and free of posting holds;
--   * a payment covers only posted invoices without a payment hold, to the bank account on file;
--   * invoice status changes follow the allowed transitions;
--   * audit, approval, correction, control-result and event records are append-only.

PRAGMA foreign_keys = ON;

CREATE TABLE meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- ------------------------------------------------------------ master data

CREATE TABLE departments (
    department TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    cost_center TEXT NOT NULL UNIQUE,
    head TEXT NOT NULL
);

CREATE TABLE accounts (
    account TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    type TEXT NOT NULL CHECK (type IN ('asset', 'liability', 'equity', 'revenue', 'expense')),
    subtype TEXT NOT NULL,
    normal_balance TEXT NOT NULL CHECK (normal_balance IN ('debit', 'credit')),
    flags TEXT NOT NULL DEFAULT ''
);

CREATE TABLE vendors (
    vendor_id TEXT PRIMARY KEY,
    legal_name TEXT NOT NULL,
    aliases TEXT NOT NULL DEFAULT '',
    tax_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN ('active', 'inactive', 'blocked')),
    category TEXT NOT NULL,
    default_account TEXT NOT NULL REFERENCES accounts(account),
    default_department TEXT NOT NULL REFERENCES departments(department),
    terms_days INTEGER NOT NULL CHECK (terms_days >= 0),
    terms_text TEXT NOT NULL,
    po_required INTEGER NOT NULL CHECK (po_required IN (0, 1)),
    remit_lines TEXT NOT NULL,
    bank_last4 TEXT NOT NULL CHECK (length(bank_last4) = 4),
    email TEXT NOT NULL,
    risk TEXT NOT NULL,
    is_1099 INTEGER NOT NULL CHECK (is_1099 IN (0, 1)),
    taxable_goods INTEGER NOT NULL CHECK (taxable_goods IN (0, 1)),
    collects_tax INTEGER NOT NULL CHECK (collects_tax IN (0, 1)),
    tax_exempt_purchase INTEGER NOT NULL CHECK (tax_exempt_purchase IN (0, 1)),
    invoice_prefix TEXT NOT NULL DEFAULT ''
);

CREATE TABLE vendor_changes (
    change_id INTEGER PRIMARY KEY AUTOINCREMENT,
    vendor_id TEXT NOT NULL REFERENCES vendors(vendor_id),
    field TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    reason TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    actor_name TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE tax_jurisdictions (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    rate TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT ''
);

CREATE TABLE contracts (
    contract_id TEXT PRIMARY KEY,
    vendor_id TEXT NOT NULL REFERENCES vendors(vendor_id),
    kind TEXT NOT NULL,
    description TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    billing TEXT NOT NULL,
    monthly_amount_cents INTEGER,
    not_to_exceed_cents INTEGER NOT NULL CHECK (not_to_exceed_cents >= 0),
    department TEXT NOT NULL REFERENCES departments(department),
    account TEXT NOT NULL REFERENCES accounts(account),
    status TEXT NOT NULL
);

CREATE TABLE personas (
    role TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    title TEXT NOT NULL,
    approval_limit_cents INTEGER,               -- NULL: no limit
    permissions TEXT NOT NULL
);

CREATE TABLE approval_matrix (
    rule_id INTEGER PRIMARY KEY AUTOINCREMENT,
    level INTEGER NOT NULL,
    role TEXT NOT NULL REFERENCES personas(role),
    min_cents INTEGER NOT NULL,
    max_cents INTEGER,                          -- NULL: no maximum
    applies_to TEXT NOT NULL CHECK (applies_to IN ('po_matched', 'non_po')),
    note TEXT NOT NULL DEFAULT ''
);

CREATE TABLE periods (
    period TEXT PRIMARY KEY,                    -- YYYY-MM
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'closed'))
);

CREATE TABLE period_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    period TEXT NOT NULL REFERENCES periods(period),
    action TEXT NOT NULL CHECK (action IN ('close', 'reopen')),
    actor_role TEXT NOT NULL,
    actor_name TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE purchase_orders (
    po_number TEXT PRIMARY KEY,
    vendor_id TEXT NOT NULL REFERENCES vendors(vendor_id),
    department TEXT NOT NULL REFERENCES departments(department),
    order_date TEXT NOT NULL,
    freight_terms TEXT NOT NULL CHECK (freight_terms IN ('prepay_and_add', 'included')),
    approved_by TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'closed')),
    total_cents INTEGER NOT NULL
);

CREATE TABLE po_lines (
    po_number TEXT NOT NULL REFERENCES purchase_orders(po_number),
    line_no INTEGER NOT NULL,
    item_code TEXT NOT NULL,
    description TEXT NOT NULL,
    quantity TEXT NOT NULL,
    uom TEXT NOT NULL,
    unit_price TEXT NOT NULL,
    account TEXT NOT NULL REFERENCES accounts(account),
    amount_cents INTEGER NOT NULL,
    PRIMARY KEY (po_number, line_no)
);

CREATE TABLE goods_receipts (
    gr_number TEXT NOT NULL,
    po_number TEXT NOT NULL,
    line_no INTEGER NOT NULL,
    receipt_date TEXT NOT NULL,
    quantity TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    je_id TEXT REFERENCES journal_entries(je_id),
    PRIMARY KEY (gr_number, po_number, line_no),
    FOREIGN KEY (po_number, line_no) REFERENCES po_lines(po_number, line_no)
);

-- ------------------------------------------------------------ invoices

CREATE TABLE invoices (
    doc_id TEXT PRIMARY KEY,
    origin TEXT NOT NULL CHECK (origin IN ('history', 'sample', 'upload')),
    doc_type TEXT NOT NULL DEFAULT 'invoice' CHECK (doc_type IN ('invoice', 'credit_note', 'other')),
    filename TEXT,
    sha256 TEXT,
    file_format TEXT,
    received_at TEXT NOT NULL,
    status TEXT NOT NULL,
    vendor_id TEXT REFERENCES vendors(vendor_id),
    vendor_name_printed TEXT,
    invoice_number TEXT,
    normalized_number TEXT,
    core_number TEXT,
    invoice_date TEXT,
    due_date TEXT,
    currency TEXT NOT NULL DEFAULT 'USD',
    subtotal_cents INTEGER,
    tax_cents INTEGER,
    total_cents INTEGER,
    po_number TEXT,
    contract_id TEXT,
    department TEXT REFERENCES departments(department),
    original_doc_id TEXT REFERENCES invoices(doc_id),   -- a credit note's original invoice
    extraction_source TEXT,                              -- recorded | session_cache | fresh_ai | history
    confidence TEXT,
    posting_period TEXT REFERENCES periods(period),
    description TEXT NOT NULL DEFAULT ''
);

CREATE INDEX invoices_vendor ON invoices(vendor_id);
CREATE INDEX invoices_status ON invoices(status);

CREATE TABLE invoice_status_transitions (
    from_status TEXT NOT NULL,
    to_status TEXT NOT NULL,
    PRIMARY KEY (from_status, to_status)
);

INSERT INTO invoice_status_transitions (from_status, to_status) VALUES
    ('received', 'extracted'), ('received', 'extraction_failed'), ('received', 'rejected'),
    ('extraction_failed', 'extracted'), ('extraction_failed', 'rejected'),
    ('extracted', 'validated'), ('extracted', 'exception'), ('extracted', 'rejected'),
    ('validated', 'pending_approval'), ('validated', 'exception'),
    ('exception', 'validated'), ('exception', 'pending_approval'), ('exception', 'exception'),
    ('exception', 'rejected'), ('exception', 'duplicate'),
    ('pending_approval', 'approved'), ('pending_approval', 'exception'), ('pending_approval', 'rejected'),
    ('approved', 'posted'), ('approved', 'exception'),
    ('posted', 'paid'), ('posted', 'reversed'), ('posted', 'applied'),
    ('paid', 'reversed');

CREATE TRIGGER invoices_insert_status BEFORE INSERT ON invoices
WHEN NEW.origin <> 'history' AND NEW.status <> 'received'
BEGIN
    SELECT RAISE(ABORT, 'a new document starts as received');
END;

CREATE TRIGGER invoices_status_transition BEFORE UPDATE OF status ON invoices
WHEN OLD.status <> NEW.status AND NOT EXISTS (
    SELECT 1 FROM invoice_status_transitions WHERE from_status = OLD.status AND to_status = NEW.status)
BEGIN
    SELECT RAISE(ABORT, 'invoice status change not allowed');
END;

CREATE TRIGGER invoices_to_posted BEFORE UPDATE OF status ON invoices
WHEN NEW.status = 'posted' AND OLD.status <> 'posted' AND NOT EXISTS (
    SELECT 1 FROM journal_entries WHERE doc_id = NEW.doc_id AND source IN ('ap_invoice', 'ap_credit')
      AND status = 'posted')
BEGIN
    SELECT RAISE(ABORT, 'an invoice is posted only with its posted journal entry');
END;

CREATE TRIGGER invoices_to_paid BEFORE UPDATE OF status ON invoices
WHEN NEW.status IN ('paid', 'applied') AND OLD.status <> NEW.status
  AND NOT EXISTS (SELECT 1 FROM payment_allocations WHERE doc_id = NEW.doc_id)
BEGIN
    SELECT RAISE(ABORT, 'an invoice is paid (or a credit note applied) only through a payment');
END;

CREATE TRIGGER invoices_to_approved BEFORE UPDATE OF status ON invoices
WHEN NEW.status = 'approved' AND OLD.status <> 'approved' AND (
    NOT EXISTS (SELECT 1 FROM approvals WHERE doc_id = NEW.doc_id AND decision = 'approved')
    OR EXISTS (SELECT 1 FROM holds WHERE doc_id = NEW.doc_id AND kind = 'posting' AND status = 'active'))
BEGIN
    SELECT RAISE(ABORT, 'approval needs a recorded approval and no active posting hold');
END;

CREATE TRIGGER invoices_no_delete BEFORE DELETE ON invoices
BEGIN
    SELECT RAISE(ABORT, 'invoices are never deleted');
END;

-- Identity fields are fixed once the document has been posted.
CREATE TRIGGER invoices_frozen_after_posting BEFORE UPDATE ON invoices
WHEN OLD.status IN ('posted', 'paid', 'reversed', 'applied') AND (
    NEW.vendor_id IS NOT OLD.vendor_id OR NEW.invoice_number IS NOT OLD.invoice_number
    OR NEW.total_cents IS NOT OLD.total_cents OR NEW.invoice_date IS NOT OLD.invoice_date
    OR NEW.po_number IS NOT OLD.po_number OR NEW.posting_period IS NOT OLD.posting_period)
BEGIN
    SELECT RAISE(ABORT, 'a posted invoice cannot be changed; reverse it instead');
END;

CREATE TABLE invoice_lines (
    doc_id TEXT NOT NULL REFERENCES invoices(doc_id),
    line_no INTEGER NOT NULL,
    description TEXT NOT NULL,
    item_code TEXT,
    quantity TEXT,
    unit_price TEXT,
    amount_cents INTEGER NOT NULL,
    category TEXT,
    account TEXT REFERENCES accounts(account),
    department TEXT REFERENCES departments(department),
    po_number TEXT,
    po_line INTEGER,
    PRIMARY KEY (doc_id, line_no)
);

CREATE TABLE extractions (
    extraction_row INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT NOT NULL REFERENCES invoices(doc_id),
    source TEXT NOT NULL,
    model TEXT,
    cache_key TEXT,
    confidence TEXT,
    cost_usd TEXT,
    record_json TEXT NOT NULL,
    verification_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE corrections (
    correction_id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT NOT NULL REFERENCES invoices(doc_id),
    field TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    reason TEXT NOT NULL,
    evidence TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    actor_name TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE validation_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT NOT NULL REFERENCES invoices(doc_id),
    trigger TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE control_results (
    run_id INTEGER NOT NULL REFERENCES validation_runs(run_id),
    doc_id TEXT NOT NULL REFERENCES invoices(doc_id),
    control_id TEXT NOT NULL,
    name TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('pass', 'fail', 'review', 'not_applicable')),
    severity TEXT NOT NULL CHECK (severity IN ('info', 'low', 'medium', 'high', 'critical')),
    evidence_json TEXT NOT NULL,
    explanation TEXT NOT NULL,
    resolution TEXT NOT NULL,
    blocks_posting INTEGER NOT NULL CHECK (blocks_posting IN (0, 1)),
    blocks_payment INTEGER NOT NULL CHECK (blocks_payment IN (0, 1)),
    route TEXT,
    policy_ref TEXT,
    PRIMARY KEY (run_id, control_id)
);

CREATE TABLE coding_suggestions (
    suggestion_id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT NOT NULL REFERENCES invoices(doc_id),
    line_no INTEGER,
    account TEXT REFERENCES accounts(account),
    department TEXT REFERENCES departments(department),
    source TEXT NOT NULL,                    -- rule | ai
    rationale TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('suggested', 'confirmed', 'rejected')),
    decided_by_role TEXT,
    decided_by_name TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE holds (
    hold_id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT NOT NULL REFERENCES invoices(doc_id),
    kind TEXT NOT NULL CHECK (kind IN ('posting', 'payment')),
    control_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('active', 'released')),
    placed_at TEXT NOT NULL,
    released_at TEXT,
    released_by_role TEXT,
    released_by_name TEXT,
    release_reason TEXT
);

CREATE UNIQUE INDEX holds_one_active ON holds(doc_id, kind, control_id) WHERE status = 'active';

CREATE TRIGGER holds_release_only BEFORE UPDATE ON holds
WHEN NOT (OLD.status = 'active' AND NEW.status = 'released'
          AND NEW.released_by_role IS NOT NULL AND NEW.release_reason IS NOT NULL
          AND NEW.doc_id = OLD.doc_id AND NEW.kind = OLD.kind AND NEW.control_id = OLD.control_id)
BEGIN
    SELECT RAISE(ABORT, 'a hold can only be released, with who and why');
END;

CREATE TRIGGER holds_payment_release_by_treasury BEFORE UPDATE ON holds
WHEN OLD.kind = 'payment' AND OLD.control_id = 'CTL-05' AND NEW.status = 'released'
  AND NEW.released_by_role <> 'treasury'
BEGIN
    SELECT RAISE(ABORT, 'only treasury releases a bank-detail payment hold');
END;

CREATE TRIGGER holds_no_delete BEFORE DELETE ON holds
BEGIN
    SELECT RAISE(ABORT, 'holds are never deleted');
END;

CREATE TABLE approvals (
    approval_id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT NOT NULL REFERENCES invoices(doc_id),
    role TEXT NOT NULL REFERENCES personas(role),
    name TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('approved', 'rejected')),
    amount_cents INTEGER NOT NULL,
    comment TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

-- Segregation of duties: whoever corrected an invoice's data may not approve it.
CREATE TRIGGER approvals_segregation BEFORE INSERT ON approvals
WHEN NEW.decision = 'approved' AND EXISTS (
    SELECT 1 FROM corrections WHERE doc_id = NEW.doc_id AND actor_name = NEW.name)
BEGIN
    SELECT RAISE(ABORT, 'segregation of duties: the person who corrected this invoice cannot approve it');
END;

CREATE TRIGGER approvals_limit BEFORE INSERT ON approvals
WHEN NEW.decision = 'approved' AND EXISTS (
    SELECT 1 FROM personas WHERE role = NEW.role AND approval_limit_cents IS NOT NULL
      AND NEW.amount_cents > approval_limit_cents)
BEGIN
    SELECT RAISE(ABORT, 'the approval exceeds the approver''s limit');
END;

-- ------------------------------------------------------------ general ledger

CREATE TABLE journal_entries (
    je_id TEXT PRIMARY KEY,
    entry_date TEXT NOT NULL,
    period TEXT NOT NULL REFERENCES periods(period),
    source TEXT NOT NULL CHECK (source IN ('opening', 'summary', 'goods_receipt', 'ap_invoice', 'ap_credit',
                                           'ap_payment', 'tax_remittance', 'reversal', 'adjustment')),
    reference TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL,
    doc_id TEXT REFERENCES invoices(doc_id),
    reverses_je_id TEXT REFERENCES journal_entries(je_id),
    status TEXT NOT NULL CHECK (status IN ('draft', 'posted', 'discarded')),
    created_at TEXT NOT NULL,
    posted_at TEXT,
    posted_by_role TEXT,
    posted_by_name TEXT
);

CREATE INDEX journal_entries_period ON journal_entries(period);
-- One invoice or credit-note posting per document, ever: a reversed invoice is not posted again.
CREATE UNIQUE INDEX journal_entries_one_per_document ON journal_entries(doc_id)
    WHERE source IN ('ap_invoice', 'ap_credit') AND status <> 'discarded';
-- An entry is reversed at most once.
CREATE UNIQUE INDEX journal_entries_one_reversal ON journal_entries(reverses_je_id)
    WHERE reverses_je_id IS NOT NULL AND status <> 'discarded';

CREATE TRIGGER journal_entries_insert_draft BEFORE INSERT ON journal_entries
WHEN NEW.status <> 'draft'
BEGIN
    SELECT RAISE(ABORT, 'a journal entry is created as a draft and then posted');
END;

CREATE TRIGGER journal_entries_post BEFORE UPDATE OF status ON journal_entries
WHEN NEW.status = 'posted'
BEGIN
    SELECT CASE
        WHEN OLD.status <> 'draft' THEN RAISE(ABORT, 'only a draft entry can be posted')
        WHEN (SELECT COUNT(*) FROM journal_lines WHERE je_id = NEW.je_id) < 2
            THEN RAISE(ABORT, 'a journal entry needs at least two lines')
        WHEN (SELECT COALESCE(SUM(debit_cents), 0) FROM journal_lines WHERE je_id = NEW.je_id)
             <> (SELECT COALESCE(SUM(credit_cents), 0) FROM journal_lines WHERE je_id = NEW.je_id)
            THEN RAISE(ABORT, 'debits must equal credits')
        WHEN (SELECT COALESCE(SUM(debit_cents), 0) FROM journal_lines WHERE je_id = NEW.je_id) = 0
            THEN RAISE(ABORT, 'a journal entry cannot be zero')
        WHEN (SELECT status FROM periods WHERE period = NEW.period) IS NOT 'open'
            THEN RAISE(ABORT, 'the accounting period is closed')
        WHEN NEW.period <> substr(NEW.entry_date, 1, 7)
            THEN RAISE(ABORT, 'the entry date is outside its period')
        WHEN NEW.posted_by_role IS NULL OR NEW.posted_at IS NULL
            THEN RAISE(ABORT, 'posting records who posted and when')
        WHEN NEW.source IN ('ap_invoice', 'ap_credit') AND (
                NEW.doc_id IS NULL
                OR (SELECT status FROM invoices WHERE doc_id = NEW.doc_id) IS NOT 'approved'
                OR EXISTS (SELECT 1 FROM holds WHERE doc_id = NEW.doc_id AND kind = 'posting'
                           AND status = 'active'))
            THEN RAISE(ABORT, 'only an approved invoice without a posting hold can be posted')
    END;
END;

CREATE TRIGGER journal_entries_immutable BEFORE UPDATE ON journal_entries
WHEN OLD.status IN ('posted', 'discarded')
BEGIN
    SELECT RAISE(ABORT, 'a posted or discarded journal entry is never changed');
END;

CREATE TRIGGER journal_entries_draft_fields BEFORE UPDATE ON journal_entries
WHEN OLD.status = 'draft' AND (NEW.je_id <> OLD.je_id OR NEW.status NOT IN ('draft', 'posted', 'discarded'))
BEGIN
    SELECT RAISE(ABORT, 'invalid change to a draft entry');
END;

CREATE TRIGGER journal_entries_no_delete BEFORE DELETE ON journal_entries
BEGIN
    SELECT RAISE(ABORT, 'journal entries are never deleted');
END;

CREATE TABLE journal_lines (
    je_id TEXT NOT NULL REFERENCES journal_entries(je_id),
    line_no INTEGER NOT NULL,
    account TEXT NOT NULL REFERENCES accounts(account),
    department TEXT REFERENCES departments(department),
    debit_cents INTEGER NOT NULL CHECK (debit_cents >= 0),
    credit_cents INTEGER NOT NULL CHECK (credit_cents >= 0),
    memo TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (je_id, line_no),
    CHECK ((debit_cents = 0) <> (credit_cents = 0))
);

CREATE INDEX journal_lines_account ON journal_lines(account);

CREATE TRIGGER journal_lines_insert_draft BEFORE INSERT ON journal_lines
WHEN (SELECT status FROM journal_entries WHERE je_id = NEW.je_id) IS NOT 'draft'
BEGIN
    SELECT RAISE(ABORT, 'lines are added only to a draft entry');
END;

CREATE TRIGGER journal_lines_no_update BEFORE UPDATE ON journal_lines
BEGIN
    SELECT RAISE(ABORT, 'journal lines are never changed');
END;

CREATE TRIGGER journal_lines_no_delete BEFORE DELETE ON journal_lines
BEGIN
    SELECT RAISE(ABORT, 'journal lines are never deleted');
END;

-- ------------------------------------------------------------ payments (simulated)

CREATE TABLE payments (
    payment_id TEXT PRIMARY KEY,
    payment_date TEXT NOT NULL,
    vendor_id TEXT NOT NULL REFERENCES vendors(vendor_id),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    method TEXT NOT NULL,
    bank_last4 TEXT NOT NULL,
    je_id TEXT REFERENCES journal_entries(je_id),
    simulated INTEGER NOT NULL DEFAULT 1 CHECK (simulated = 1),
    created_by_role TEXT NOT NULL,
    created_by_name TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TRIGGER payments_bank_on_file BEFORE INSERT ON payments
WHEN NEW.bank_last4 IS NOT (SELECT bank_last4 FROM vendors WHERE vendor_id = NEW.vendor_id)
  OR (SELECT status FROM vendors WHERE vendor_id = NEW.vendor_id) IS NOT 'active'
BEGIN
    SELECT RAISE(ABORT, 'payments go only to an active vendor''s bank account on file');
END;

CREATE TRIGGER payments_immutable BEFORE UPDATE ON payments
WHEN OLD.je_id IS NOT NULL OR NEW.payment_id <> OLD.payment_id OR NEW.amount_cents <> OLD.amount_cents
  OR NEW.vendor_id <> OLD.vendor_id OR NEW.bank_last4 <> OLD.bank_last4
BEGIN
    SELECT RAISE(ABORT, 'a payment is never changed');
END;

CREATE TRIGGER payments_no_delete BEFORE DELETE ON payments
BEGIN
    SELECT RAISE(ABORT, 'payments are never deleted');
END;

CREATE TABLE payment_allocations (
    payment_id TEXT NOT NULL REFERENCES payments(payment_id),
    doc_id TEXT NOT NULL UNIQUE REFERENCES invoices(doc_id),
    amount_cents INTEGER NOT NULL CHECK (amount_cents <> 0),   -- negative for a credit note applied
    PRIMARY KEY (payment_id, doc_id)
);

CREATE TRIGGER payment_allocations_eligible BEFORE INSERT ON payment_allocations
BEGIN
    SELECT CASE
        WHEN (SELECT status FROM invoices WHERE doc_id = NEW.doc_id) IS NOT 'posted'
            THEN RAISE(ABORT, 'only a posted invoice can be paid')
        WHEN EXISTS (SELECT 1 FROM holds WHERE doc_id = NEW.doc_id AND status = 'active')
            THEN RAISE(ABORT, 'an invoice on hold cannot be paid')
        WHEN (SELECT vendor_id FROM invoices WHERE doc_id = NEW.doc_id)
             IS NOT (SELECT vendor_id FROM payments WHERE payment_id = NEW.payment_id)
            THEN RAISE(ABORT, 'the payment and the invoice belong to different vendors')
        WHEN NEW.amount_cents <> (SELECT total_cents FROM invoices WHERE doc_id = NEW.doc_id)
            THEN RAISE(ABORT, 'an invoice is paid in full')
    END;
END;

CREATE TRIGGER payment_allocations_no_change BEFORE UPDATE ON payment_allocations
BEGIN
    SELECT RAISE(ABORT, 'payment allocations are never changed');
END;

CREATE TRIGGER payment_allocations_no_delete BEFORE DELETE ON payment_allocations
BEGIN
    SELECT RAISE(ABORT, 'payment allocations are never deleted');
END;

-- ------------------------------------------------------------ audit and AI usage

CREATE TABLE audit_log (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    actor_name TEXT NOT NULL,
    action TEXT NOT NULL,
    entity TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    detail_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE llm_calls (
    call_id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    purpose TEXT NOT NULL,
    model TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL,
    input_tokens INTEGER,
    output_tokens INTEGER,
    cost_usd TEXT,
    booked_usd TEXT,
    latency_ms INTEGER,
    detail TEXT
);

-- Master data is never deleted.
CREATE TRIGGER vendors_no_delete BEFORE DELETE ON vendors BEGIN SELECT RAISE(ABORT, 'never deleted'); END;
CREATE TRIGGER accounts_no_delete BEFORE DELETE ON accounts BEGIN SELECT RAISE(ABORT, 'never deleted'); END;
CREATE TRIGGER departments_no_delete BEFORE DELETE ON departments BEGIN SELECT RAISE(ABORT, 'never deleted'); END;
CREATE TRIGGER periods_no_delete BEFORE DELETE ON periods BEGIN SELECT RAISE(ABORT, 'never deleted'); END;
CREATE TRIGGER purchase_orders_no_delete BEFORE DELETE ON purchase_orders
    BEGIN SELECT RAISE(ABORT, 'never deleted'); END;
CREATE TRIGGER goods_receipts_no_delete BEFORE DELETE ON goods_receipts
    BEGIN SELECT RAISE(ABORT, 'never deleted'); END;
CREATE TRIGGER invoice_lines_no_delete BEFORE DELETE ON invoice_lines
    BEGIN SELECT RAISE(ABORT, 'never deleted'); END;
-- Who may approve what is fixed for the life of a session: personas and the approval matrix never change.
CREATE TRIGGER personas_no_update BEFORE UPDATE ON personas
    BEGIN SELECT RAISE(ABORT, 'personas and their permissions never change'); END;
CREATE TRIGGER personas_no_delete BEFORE DELETE ON personas BEGIN SELECT RAISE(ABORT, 'never deleted'); END;
CREATE TRIGGER approval_matrix_no_update BEFORE UPDATE ON approval_matrix
    BEGIN SELECT RAISE(ABORT, 'the approval matrix never changes'); END;
CREATE TRIGGER approval_matrix_no_delete BEFORE DELETE ON approval_matrix
    BEGIN SELECT RAISE(ABORT, 'never deleted'); END;
-- A vendor's bank account or status changes only together with a recorded change (vendor_changes row first).
CREATE TRIGGER vendors_sensitive_change BEFORE UPDATE ON vendors
WHEN (NEW.bank_last4 IS NOT OLD.bank_last4 AND NOT EXISTS (
          SELECT 1 FROM vendor_changes WHERE vendor_id = NEW.vendor_id AND field = 'bank_last4'
            AND new_value = NEW.bank_last4 AND change_id = (SELECT MAX(change_id) FROM vendor_changes)))
  OR (NEW.status IS NOT OLD.status AND NOT EXISTS (
          SELECT 1 FROM vendor_changes WHERE vendor_id = NEW.vendor_id AND field = 'status'
            AND new_value = NEW.status AND change_id = (SELECT MAX(change_id) FROM vendor_changes)))
  OR NEW.vendor_id IS NOT OLD.vendor_id
BEGIN
    SELECT RAISE(ABORT, 'a vendor''s bank account or status changes only with a recorded change');
END;

-- Append-only records.
CREATE TRIGGER audit_log_no_update BEFORE UPDATE ON audit_log BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER audit_log_no_delete BEFORE DELETE ON audit_log BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER approvals_no_update BEFORE UPDATE ON approvals BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER approvals_no_delete BEFORE DELETE ON approvals BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER corrections_no_update BEFORE UPDATE ON corrections BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER corrections_no_delete BEFORE DELETE ON corrections BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER control_results_no_update BEFORE UPDATE ON control_results
    BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER control_results_no_delete BEFORE DELETE ON control_results
    BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER extractions_no_update BEFORE UPDATE ON extractions BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER extractions_no_delete BEFORE DELETE ON extractions BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER vendor_changes_no_update BEFORE UPDATE ON vendor_changes
    BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER vendor_changes_no_delete BEFORE DELETE ON vendor_changes
    BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER period_events_no_update BEFORE UPDATE ON period_events
    BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER period_events_no_delete BEFORE DELETE ON period_events
    BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER llm_calls_no_update BEFORE UPDATE ON llm_calls BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER llm_calls_no_delete BEFORE DELETE ON llm_calls BEGIN SELECT RAISE(ABORT, 'append-only'); END;
