"""The invoice lifecycle: receive, extract, validate, correct, approve, post, pay, reverse.

Each action is one ``BEGIN IMMEDIATE`` transaction: it either happens completely, with its audit record, or not
at all. Who may do what comes from the persona's permissions in the ledger; the database's triggers enforce the
financial rules again underneath (status transitions, holds, segregation of duties, approval limits, balanced
posting, payment to the account on file).

Approvals and payments are simulated demonstrations of control flow. Nothing here contacts a bank or an ERP.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import date

from apfi.accounting.journal import (
    SYSTEM, AccountingError, Actor, EntryLine, audit, create_draft, discard_draft, post_entry, record_payment,
    reverse_entry,
)
from apfi.classify.coding import CodingPlan, code_document
from apfi.classify.recommend import eligible_accounts
from apfi.controls.catalog import ControlResult
from apfi.controls.checks import (
    UNVERIFIED_VENDOR, Analysis, DocumentEvidence, analyze, required_approver, run_controls,
)
from apfi.db.connection import transaction, utc_now
from apfi.dates import posting_date
from apfi.models.extraction import ExtractedDocument
from apfi.money import from_cents, to_cents
from apfi.policy import Policy
from apfi.reference.lookups import Reference, name_key
from apfi.workflow.facts import build_facts

CORRECTABLE = ("po_number", "contract_id", "department", "vendor_id", "account")
# A higher authority may approve in place of a lower one (POL-APM 2.1); the database still enforces limits.
AUTHORITY = {"department_head": ("department_head", "controller", "cfo"), "controller": ("controller", "cfo"),
             "cfo": ("cfo",), "ap_manager": ("ap_manager", "controller", "cfo")}
APPROVE_PERMISSIONS = {"department_head": "approve_department", "ap_manager": "approve_po_matched",
                       "controller": "approve", "cfo": "approve"}


class WorkflowError(RuntimeError):
    """An action the workflow refuses; the message is safe to show to the person who asked."""


@dataclass
class Evaluation:
    doc_id: str
    analysis: Analysis
    coding: CodingPlan | None
    results: list[ControlResult]
    status: str = ""
    draft_je: str | None = None

    @property
    def blocks_posting(self) -> list[ControlResult]:
        return [r for r in self.results if r.blocks_posting]

    @property
    def blocks_payment(self) -> list[ControlResult]:
        return [r for r in self.results if r.blocks_payment]

    @property
    def required_role(self) -> str | None:
        return next((r.route for r in self.results if r.control_id == "CTL-14" and r.outcome == "pass"), None)

    def result(self, control_id: str) -> ControlResult | None:
        return next((r for r in self.results if r.control_id == control_id), None)


def recommended_action(results: list[ControlResult]) -> str:
    """The next step a person takes, from the controls (most decisive first)."""
    failed = {r.control_id for r in results if r.outcome == "fail" and r.blocks_posting}
    for control, action in (("CTL-06", "reject_duplicate"), ("CTL-01", "manual_review"),
                            ("CTL-17", "hold_suspicious_content"), ("CTL-04", "hold_vendor"),
                            ("CTL-07", "reject_request_correction"), ("CTL-08", "reject_request_correction"),
                            ("CTL-18", "hold_currency"), ("CTL-03", "manual_review"),
                            ("CTL-02", "hold_until_corrected"), ("CTL-09", "hold_purchase_order"),
                            ("CTL-10", "hold_match_exception"), ("CTL-11", "hold_match_exception"),
                            ("CTL-12", "hold_balance_exceeded"), ("CTL-13", "hold_needs_po_or_contract"),
                            ("CTL-16", "confirm_coding"), ("CTL-15", "hold_period")):
        if control in failed:
            return action
    if failed:
        return "hold"
    return "approve_and_post_payment_hold" if any(r.blocks_payment for r in results) else "approve_and_post"


# ----------------------------------------------------------------------------------- permissions


def _persona(conn: sqlite3.Connection, actor: Actor) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM personas WHERE role = ?", (actor.role,)).fetchone()
    if row is None:
        raise WorkflowError(f"unknown role {actor.role!r}")
    return row


def _require(conn: sqlite3.Connection, actor: Actor, permission: str) -> None:
    if permission not in _persona(conn, actor)["permissions"].split(";"):
        raise WorkflowError(f"the {actor.role.replace('_', ' ')} role cannot {permission.replace('_', ' ')}")


def _invoice(conn: sqlite3.Connection, doc_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM invoices WHERE doc_id = ?", (doc_id,)).fetchone()
    if row is None:
        raise WorkflowError(f"no document {doc_id}")
    return row


def _set_status(conn: sqlite3.Connection, doc_id: str, *path: str) -> None:
    current = _invoice(conn, doc_id)["status"]
    for status in path:
        if status != current:
            conn.execute("UPDATE invoices SET status = ? WHERE doc_id = ?", (status, doc_id))
            current = status


# ----------------------------------------------------------------------------------- receive and extract


def register_document(conn: sqlite3.Connection, *, origin: str, filename: str, sha256: str, file_format: str,
                      actor: Actor) -> str:
    with transaction(conn):
        row = conn.execute("SELECT doc_id FROM invoices WHERE doc_id LIKE 'DOC-S-%' ORDER BY doc_id DESC "
                           "LIMIT 1").fetchone()
        doc_id = f"DOC-S-{(int(row[0][6:]) + 1 if row else 1):04d}"
        conn.execute("INSERT INTO invoices (doc_id, origin, filename, sha256, file_format, received_at, status) "
                     "VALUES (?, ?, ?, ?, ?, ?, 'received')",
                     (doc_id, origin, filename[:200], sha256, file_format, utc_now()))
        audit(conn, actor, "receive", "invoice", doc_id, {"filename": filename, "sha256": sha256, "origin": origin})
    return doc_id


def record_extraction(conn: sqlite3.Connection, doc_id: str, outcome, *, actor: Actor) -> None:
    """Store an extraction outcome (``apfi.extract.engine.DocumentOutcome``) and move the document on."""
    record = outcome.record
    verification = outcome.verification()
    doc = record.document if record else None
    doc_type = None
    if doc is not None:
        doc_type = doc.document_type.value if doc.document_type.value in ("invoice", "credit_note") else "other"
    with transaction(conn):
        conn.execute("INSERT INTO extractions (doc_id, source, model, cache_key, confidence, cost_usd, record_json, "
                     "verification_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (doc_id, outcome.source or outcome.outcome, record.model_requested if record else None,
                      record.cache_key if record else None,
                      outcome.confidence.level if outcome.confidence else None,
                      str(outcome.booked_usd) if outcome.booked_usd is not None else None,
                      record.model_dump_json() if record else "{}",
                      json.dumps({"outcome": outcome.outcome, **verification}, default=str), utc_now()))
        if outcome.provider_result is not None:
            attempts = outcome.provider_result.attempts
            usage = record.usage if record else None
            conn.execute("INSERT INTO llm_calls (at, purpose, model, status, attempts, input_tokens, output_tokens, "
                         "cost_usd, booked_usd, latency_ms, detail) VALUES (?, 'extraction', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (utc_now(), outcome.provider_result.model if hasattr(outcome.provider_result, "model")
                          else (record.model_requested if record else "unknown"), outcome.provider_result.status,
                          len(attempts), usage.input_tokens if usage else None, usage.output_tokens if usage else None,
                          str(outcome.cost_usd) if outcome.cost_usd is not None else None,
                          str(outcome.booked_usd) if outcome.booked_usd is not None else None,
                          sum(a.latency_ms or 0 for a in attempts), doc_id))
        conn.execute("UPDATE invoices SET extraction_source = ?, confidence = ?, doc_type = COALESCE(?, doc_type) "
                     "WHERE doc_id = ?", (outcome.source, outcome.confidence.level if outcome.confidence else None,
                                          doc_type, doc_id))
        _set_status(conn, doc_id, "extracted" if outcome.extracted else "extraction_failed")
        audit(conn, actor, "extract", "invoice", doc_id,
              {"outcome": outcome.outcome, "source": outcome.source,
               "confidence": outcome.confidence.level if outcome.confidence else None,
               "booked_usd": str(outcome.booked_usd) if outcome.booked_usd is not None else None})


# ----------------------------------------------------------------------------------- validate


def _latest_extraction(conn: sqlite3.Connection, doc_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM extractions WHERE doc_id = ? ORDER BY extraction_row DESC LIMIT 1",
                        (doc_id,)).fetchone()


def corrections_of(conn: sqlite3.Connection, doc_id: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for r in conn.execute("SELECT field, new_value FROM corrections WHERE doc_id = ? ORDER BY correction_id",
                          (doc_id,)):
        out[r["field"]] = r["new_value"]
    return out


def evaluate(conn: sqlite3.Connection, ref: Reference, policy: Policy, doc_id: str) -> Evaluation:
    """Analyze, code and check a document from its latest extraction and recorded corrections. Writes nothing."""
    inv = _invoice(conn, doc_id)
    row = _latest_extraction(conn, doc_id)
    verification = json.loads(row["verification_json"]) if row else {"outcome": "not_extracted"}
    evidence = DocumentEvidence.from_verification(verification.get("outcome", "not_extracted"), verification)
    facts = None
    if row is not None and row["record_json"] not in ("", "{}"):
        record = json.loads(row["record_json"])
        facts = build_facts(ExtractedDocument.model_validate(record["document"]))
    corrections = corrections_of(conn, doc_id)
    analysis = analyze(ref, policy, doc_id=doc_id, facts=facts, evidence=evidence, sha256=inv["sha256"],
                       corrections=corrections)
    released = conn.execute("SELECT released_by_name, released_at, release_reason FROM holds WHERE doc_id = ? "
                            "AND control_id = 'CTL-05' AND status = 'released' AND released_by_role = 'treasury' "
                            "ORDER BY hold_id DESC LIMIT 1", (doc_id,)).fetchone()
    if released:
        analysis.payment_verified = (f"{released['released_by_name']} on {released['released_at'][:10]}: "
                                     f"{released['release_reason']}")
    confirmed = {k: corrections[k] for k in ("account",) if k in corrections}
    if "account" in corrections and "department" in corrections:
        confirmed["department"] = corrections["department"]
    coding = code_document(ref, policy, analysis, confirmed)
    results = run_controls(ref, policy, analysis, coding)
    return Evaluation(doc_id, analysis, coding, results)


VALIDATABLE = ("extracted", "extraction_failed", "validated", "exception", "pending_approval", "approved")


def validate(conn: sqlite3.Connection, ref: Reference, policy: Policy, doc_id: str, *, trigger: str,
             actor: Actor = SYSTEM) -> Evaluation:
    """Run every control and record the run; place and release holds; set the status; prepare the draft entry."""
    status = _invoice(conn, doc_id)["status"]
    if status not in VALIDATABLE:
        raise WorkflowError(f"{doc_id} is {status}; it is no longer validated")
    ref.refresh()
    ev = evaluate(conn, ref, policy, doc_id)
    with transaction(conn):
        run_id = conn.execute("INSERT INTO validation_runs (doc_id, trigger, created_at) VALUES (?, ?, ?)",
                              (doc_id, trigger, utc_now())).lastrowid
        for r in ev.results:
            conn.execute("INSERT INTO control_results VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (run_id, doc_id, r.control_id, r.name, r.outcome, r.severity,
                          json.dumps(r.evidence, default=str, sort_keys=True), r.explanation, r.resolution,
                          int(r.blocks_posting), int(r.blocks_payment), r.route, r.policy_ref))
        _store_document_fields(conn, ev)
        _sync_holds(conn, ev, trigger)
        ev.status = _next_status(conn, ev, status)
        ev.draft_je = _sync_draft(conn, ev, policy)
        audit(conn, actor, "validate", "invoice", doc_id,
              {"run_id": run_id, "trigger": trigger, "status": ev.status,
               "failed": [r.control_id for r in ev.results if r.outcome == "fail"],
               "review": [r.control_id for r in ev.results if r.outcome == "review"],
               "recommended": recommended_action(ev.results)})
    return ev


def _store_document_fields(conn: sqlite3.Connection, ev: Evaluation) -> None:
    a, inv = ev.analysis, _invoice(conn, ev.doc_id)
    if inv["status"] in ("posted", "paid", "reversed", "applied"):
        return
    f = a.facts
    if f is None:
        return
    cents = (lambda v: to_cents(v) if v is not None else None)
    tax = f.tax if f.tax is not None else None
    description = "; ".join(ln.description for ln in f.lines)[:200]
    conn.execute(
        "UPDATE invoices SET doc_type = ?, vendor_id = ?, vendor_name_printed = ?, invoice_number = ?, "
        "normalized_number = ?, core_number = ?, invoice_date = ?, due_date = ?, currency = ?, subtotal_cents = ?, "
        "tax_cents = ?, total_cents = ?, po_number = ?, contract_id = ?, department = ?, original_doc_id = ?, "
        "posting_period = ?, description = ? WHERE doc_id = ?",
        (f.doc_type if f.doc_type in ("invoice", "credit_note") else "other",
         a.vendor.vendor_id if a.vendor else None, f.vendor_name, f.invoice_number, f.normalized_number,
         f.core_number, f.invoice_date.isoformat() if f.invoice_date else None, _due_date(a), f.effective_currency,
         cents(f.subtotal), cents(tax), cents(f.total), a.po_number if a.po else None,
         a.contract.contract_id if a.contract else None,
         a.department if a.department and conn.execute("SELECT 1 FROM departments WHERE department = ?",
                                                        (a.department,)).fetchone() else None,
         a.original_doc_id, a.posting.period if a.posting else None, description, ev.doc_id))
    existing = {r["line_no"] for r in conn.execute("SELECT line_no FROM invoice_lines WHERE doc_id = ?", (ev.doc_id,))}
    coding = {c.index: c for c in (ev.coding.line_coding if ev.coding else [])}
    for m in a.line_matches:
        ln, c = m.line, coding.get(m.line.index)
        values = (ln.description[:240], ln.item_code, str(ln.quantity) if ln.quantity is not None else None,
                  str(ln.unit_price) if ln.unit_price is not None else None,
                  to_cents(ln.amount) if ln.amount is not None and ln.amount == ln.amount.quantize(ln.amount.__class__("0.01")) else 0,
                  ln.category, c.account if c else None, c.department if c else None,
                  c.po_number if c else None, c.po_line if c else None)
        if ln.index + 1 in existing:
            conn.execute("UPDATE invoice_lines SET description = ?, item_code = ?, quantity = ?, unit_price = ?, "
                         "amount_cents = ?, category = ?, account = ?, department = ?, po_number = ?, po_line = ? "
                         "WHERE doc_id = ? AND line_no = ?", (*values, ev.doc_id, ln.index + 1))
        else:
            conn.execute("INSERT INTO invoice_lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (ev.doc_id, ln.index + 1, *values))


def _due_date(a: Analysis) -> str | None:
    f = a.facts
    if f.due_date:
        return f.due_date.isoformat()
    days = a.vendor.terms_days if a.vendor else f.terms_days
    if f.invoice_date and days is not None:
        from apfi.dates import add_days

        return add_days(f.invoice_date, days).isoformat()
    return None


def _sync_holds(conn: sqlite3.Connection, ev: Evaluation, trigger: str) -> None:
    """Place a hold for each blocking result; release holds whose control no longer blocks. A bank-detail payment
    hold (CTL-05) is released only by Treasury, never by revalidation."""
    wanted = {(kind, r.control_id): r for r in ev.results
              for kind, on in (("posting", r.blocks_posting), ("payment", r.blocks_payment)) if on}
    active = {(r["kind"], r["control_id"]): r["hold_id"] for r in conn.execute(
        "SELECT hold_id, kind, control_id FROM holds WHERE doc_id = ? AND status = 'active'", (ev.doc_id,))}
    now = utc_now()
    for (kind, control), r in wanted.items():
        if (kind, control) not in active:
            conn.execute("INSERT INTO holds (doc_id, kind, control_id, reason, status, placed_at) "
                         "VALUES (?, ?, ?, ?, 'active', ?)", (ev.doc_id, kind, control, r.explanation[:500], now))
    for (kind, control), hold_id in active.items():
        if (kind, control) in wanted or (kind == "payment" and control == "CTL-05"):
            continue
        conn.execute("UPDATE holds SET status = 'released', released_at = ?, released_by_role = ?, "
                     "released_by_name = ?, release_reason = ? WHERE hold_id = ?",
                     (now, SYSTEM.role, SYSTEM.name, f"{control} no longer fails on revalidation ({trigger})",
                      hold_id))


def _next_status(conn: sqlite3.Connection, ev: Evaluation, status: str) -> str:
    if ev.analysis.facts is None:
        return status                                       # extraction_failed stays; CTL-01 is recorded
    if ev.blocks_posting:
        _set_status(conn, ev.doc_id, "exception")
        return "exception"
    if status == "approved":
        return status
    if status in ("extracted", "validated"):
        _set_status(conn, ev.doc_id, "validated", "pending_approval")
    elif status == "exception":
        _set_status(conn, ev.doc_id, "pending_approval")
    return "pending_approval"


def _sync_draft(conn: sqlite3.Connection, ev: Evaluation, policy: Policy) -> str | None:
    """The entry an approver approves: discarded and rebuilt on each validation, so it always matches the
    latest coding."""
    for (je_id,) in conn.execute("SELECT je_id FROM journal_entries WHERE doc_id = ? AND status = 'draft' "
                                 "AND source IN ('ap_invoice', 'ap_credit')", (ev.doc_id,)).fetchall():
        discard_draft(conn, je_id)
    a = ev.analysis
    if ev.status not in ("pending_approval", "approved") or ev.coding is None or not ev.coding.balanced \
            or a.posting is None:
        return None
    f = a.facts
    lines = [EntryLine(ln.account, ln.department, ln.debit, ln.credit, ln.memo) for ln in ev.coding.lines]
    source = "ap_credit" if f.doc_type == "credit_note" else "ap_invoice"
    vendor = a.vendor.legal_name if a.vendor else f.vendor_name
    return create_draft(conn, entry_date=a.posting.posting_date, source=source, lines=lines, doc_id=ev.doc_id,
                        reference=f.invoice_number or ev.doc_id,
                        description=f"AP {'credit note' if source == 'ap_credit' else 'invoice'} "
                                    f"{f.invoice_number} ({vendor})"
                                    + (f"; {a.posting.note}" if a.posting.moved else ""))


# ----------------------------------------------------------------------------------- corrections


def apply_correction(conn: sqlite3.Connection, ref: Reference, policy: Policy, doc_id: str, *, field: str,
                     value: str, reason: str, evidence: str, actor: Actor, department: str | None = None) -> Evaluation:
    """Record a correction of a reference (never an amount, POL-AP 4.3) and validate again."""
    _require(conn, actor, "correct")
    if field not in CORRECTABLE:
        raise WorkflowError(f"{field!r} cannot be corrected; amounts are never changed (POL-AP 4.3)")
    if not reason.strip() or not evidence.strip():
        raise WorkflowError("a correction needs a reason and the evidence for it")
    inv = _invoice(conn, doc_id)
    if inv["status"] not in ("exception", "pending_approval"):
        raise WorkflowError(f"{doc_id} is {inv['status']}; only documents awaiting resolution or approval are "
                            "corrected")
    value = value.strip()
    current = evaluate(conn, ref, policy, doc_id)
    a = current.analysis
    if field == "po_number":
        value = value.upper()
        po = ref.purchase_order(value)
        if po is None:
            raise WorkflowError(f"purchase order {value} does not exist")
        if a.vendor is None or po.vendor_id != a.vendor.vendor_id:
            raise WorkflowError(f"purchase order {value} was not issued to this invoice's vendor")
        old = a.po_number
    elif field == "contract_id":
        value = value.upper()
        c = ref.contract(value)
        if c is None or a.vendor is None or c.vendor_id != a.vendor.vendor_id:
            raise WorkflowError(f"contract {value} is not on file for this vendor")
        old = a.contract_id
    elif field == "vendor_id":
        if a.vendor_match.status != "ambiguous" or value not in a.vendor_match.candidates:
            raise WorkflowError("a vendor is confirmed only among the candidates of an ambiguous match; an unknown "
                                "vendor goes through onboarding (POL-VND 2)")
        old = None
    elif field == "department":
        if value not in ref.departments():
            raise WorkflowError(f"{value} is not a department")
        old = a.department
    else:                                                       # account: confirm or change the coding
        accounts = ref.accounts()
        if value not in accounts or accounts[value]["type"] not in ("expense", "asset"):
            raise WorkflowError(f"{value} is not an expense or asset account")
        if accounts[value]["type"] == "expense" and (not department or department not in ref.departments()):
            raise WorkflowError("an expense account needs a department")
        old = None
    with transaction(conn):
        conn.execute("INSERT INTO corrections (doc_id, field, old_value, new_value, reason, evidence, actor_role, "
                     "actor_name, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (doc_id, field, old, value, reason[:500], evidence[:1000], actor.role, actor.name, utc_now()))
        if field == "account" and department:
            conn.execute("INSERT INTO corrections (doc_id, field, old_value, new_value, reason, evidence, actor_role, "
                         "actor_name, created_at) VALUES (?, 'department', ?, ?, ?, ?, ?, ?, ?)",
                         (doc_id, a.department, department, reason[:500], evidence[:1000], actor.role, actor.name,
                          utc_now()))
        if field == "account":
            conn.execute("INSERT INTO coding_suggestions (doc_id, line_no, account, department, source, rationale, "
                         "status, decided_by_role, decided_by_name, created_at) VALUES (?, NULL, ?, ?, 'person', ?, "
                         "'confirmed', ?, ?, ?)", (doc_id, value, department, reason[:500], actor.role, actor.name,
                                                   utc_now()))
        audit(conn, actor, "correct", "invoice", doc_id, {"field": field, "old": old, "new": value, "reason": reason})
    return validate(conn, ref, policy, doc_id, trigger=f"correction of {field}", actor=actor)


# ----------------------------------------------------------------------------------- a new vendor

UNVERIFIED = UNVERIFIED_VENDOR
#: The account on file for such a vendor: none yet (a placeholder, never a payable account).
NO_ACCOUNT_ON_FILE = "----"


def register_vendor(conn: sqlite3.Connection, ref: Reference, policy: Policy, doc_id: str, *, legal_name: str,
                    account: str, department: str, terms_days: int, reason: str, requested_by: Actor,
                    approved_by: Actor) -> tuple[str, list[str]]:
    """Register the unknown vendor of an invoice for this session (POL-VND 2, simplified), then validate again
    every invoice of the session that printed the same vendor name. Returns the vendor id and those documents.

    Requested by someone who processes invoices and approved by another person with approval authority. The
    vendor is marked unverified and has no bank account on file, so its invoices can be approved and posted but
    are not paid until Treasury verifies the bank details with the vendor (CTL-05). Nothing printed on the invoice
    is taken as verified."""
    _require(conn, requested_by, "process")
    _require(conn, approved_by, "approve")
    if (requested_by.role, requested_by.name) == (approved_by.role, approved_by.name):
        raise WorkflowError("the person who requests a new vendor cannot also approve it")
    if not reason.strip():
        raise WorkflowError("a new vendor needs a reason")
    inv = _invoice(conn, doc_id)
    if inv["status"] not in ("exception", "pending_approval") or inv["vendor_id"] is not None:
        raise WorkflowError(f"{doc_id} has no unidentified vendor to register")
    a = evaluate(conn, ref, policy, doc_id).analysis
    if a.vendor_match.status != "not_found":
        raise WorkflowError("only a vendor that matches nothing in the vendor master is registered; an ambiguous "
                            "match is confirmed among its candidates instead")
    name = " ".join(legal_name.split())
    if not 2 <= len(name) <= 120:
        raise WorkflowError("the vendor's legal name must be 2 to 120 characters")
    if name_key(name) != name_key(a.facts.vendor_name):
        raise WorkflowError("the legal name must be the vendor name printed on the invoice")
    if ref.resolve_vendor(name).status != "not_found":
        raise WorkflowError(f"{name!r} already matches a vendor in the master")
    if account not in eligible_accounts(ref, policy):
        raise WorkflowError(f"{account} is not an account a vendor can default to (an operating expense, fixed "
                            "asset, prepaid or freight account)")
    if department not in ref.departments():
        raise WorkflowError(f"{department} is not a department")
    if not 0 <= int(terms_days) <= 120:
        raise WorkflowError("payment terms must be 0 to 120 days")
    f = a.facts
    with transaction(conn):
        n = conn.execute("SELECT COUNT(*) FROM vendors WHERE vendor_id LIKE 'V-S-%'").fetchone()[0] + 1
        vendor_id = f"V-S-{n:03d}"
        conn.execute("INSERT INTO vendors (vendor_id, legal_name, aliases, tax_id, status, category, default_account, "
                     "default_department, terms_days, terms_text, po_required, remit_lines, bank_last4, email, risk, "
                     "is_1099, taxable_goods, collects_tax, tax_exempt_purchase, invoice_prefix) "
                     "VALUES (?, ?, '', ?, 'active', 'Registered in this session', ?, ?, ?, ?, 0, ?, ?, '', ?, 0, 0, "
                     "0, 0, '')",
                     (vendor_id, name, (f.vendor_tax_id or "").strip(), account, department, int(terms_days),
                      f"Net {int(terms_days)}", " | ".join(f.remit_lines), NO_ACCOUNT_ON_FILE, UNVERIFIED))
        for actor, step in ((requested_by, "requested"), (approved_by, "approved")):
            conn.execute("INSERT INTO vendor_changes (vendor_id, field, old_value, new_value, reason, actor_role, "
                         "actor_name, created_at) VALUES (?, 'registered', NULL, ?, ?, ?, ?, ?)",
                         (vendor_id, f"{step}: {name}", f"{reason} (from {doc_id})"[:500], actor.role, actor.name,
                          utc_now()))
        audit(conn, approved_by, "register_vendor", "vendor", vendor_id,
              {"legal_name": name, "doc_id": doc_id, "account": account, "department": department,
               "requested_by": requested_by.name, "reason": reason})
    key = name_key(name)
    same = [r["doc_id"] for r in conn.execute("SELECT doc_id, vendor_name_printed, status FROM invoices WHERE "
                                              "vendor_id IS NULL ORDER BY doc_id")
            if name_key(r["vendor_name_printed"]) == key and r["status"] in VALIDATABLE]
    for other in same:
        validate(conn, ref, policy, other, trigger=f"vendor {vendor_id} registered", actor=approved_by)
    return vendor_id, same


# ----------------------------------------------------------------------------------- approval and rejection


def approve(conn: sqlite3.Connection, ref: Reference, policy: Policy, doc_id: str, *, actor: Actor,
            comment: str = "") -> None:
    inv = _invoice(conn, doc_id)
    if inv["status"] != "pending_approval":
        raise WorkflowError(f"{doc_id} is {inv['status']}; only an invoice pending approval is approved")
    ev = evaluate(conn, ref, policy, doc_id)
    if ev.blocks_posting:
        raise WorkflowError("the invoice has controls that block posting: "
                            + ", ".join(r.control_id for r in ev.blocks_posting) + "; it must be validated again")
    required, _ = required_approver(ref, ev.analysis)
    if required is None:
        raise WorkflowError("no approver is defined for this invoice")
    if actor.role not in AUTHORITY.get(required, (required,)):
        raise WorkflowError(f"this invoice needs approval by the {required.replace('_', ' ')} (or a higher "
                            f"authority); the {actor.role.replace('_', ' ')} cannot approve it")
    _require(conn, actor, APPROVE_PERMISSIONS.get(actor.role, "approve"))
    amount = abs(inv["total_cents"] or 0)
    with transaction(conn):
        try:
            conn.execute("INSERT INTO approvals (doc_id, role, name, decision, amount_cents, comment, created_at) "
                         "VALUES (?, ?, ?, 'approved', ?, ?, ?)",
                         (doc_id, actor.role, actor.name, amount, comment[:500], utc_now()))
            _set_status(conn, doc_id, "approved")
        except sqlite3.DatabaseError as exc:
            raise WorkflowError(f"approval refused: {exc}") from exc
        audit(conn, actor, "approve", "invoice", doc_id, {"amount": str(from_cents(amount)), "required": required,
                                                          "comment": comment})


def reject(conn: sqlite3.Connection, doc_id: str, *, actor: Actor, reason: str, duplicate: bool = False) -> None:
    _require(conn, actor, "reject_with_reason")
    if not reason.strip():
        raise WorkflowError("a rejection needs a reason")
    inv = _invoice(conn, doc_id)
    allowed = ("exception",) if duplicate else ("received", "extraction_failed", "extracted", "exception",
                                                "pending_approval")
    if inv["status"] not in allowed:
        raise WorkflowError(f"{doc_id} is {inv['status']} and cannot be "
                            + ("confirmed as a duplicate" if duplicate else "rejected"))
    if duplicate:
        last = conn.execute("SELECT outcome FROM control_results WHERE doc_id = ? AND control_id = 'CTL-06' "
                            "ORDER BY run_id DESC LIMIT 1", (doc_id,)).fetchone()
        if last is None or last["outcome"] not in ("fail", "review"):
            raise WorkflowError("only an invoice that the duplicate control flagged is rejected as a duplicate")
    with transaction(conn):
        for (je_id,) in conn.execute("SELECT je_id FROM journal_entries WHERE doc_id = ? AND status = 'draft'",
                                     (doc_id,)).fetchall():
            discard_draft(conn, je_id)
        if actor.role in [r[0] for r in conn.execute("SELECT role FROM personas")]:
            conn.execute("INSERT INTO approvals (doc_id, role, name, decision, amount_cents, comment, created_at) "
                         "VALUES (?, ?, ?, 'rejected', ?, ?, ?)",
                         (doc_id, actor.role, actor.name, abs(inv["total_cents"] or 0), reason[:500], utc_now()))
        _set_status(conn, doc_id, "duplicate" if duplicate else "rejected")
        audit(conn, actor, "reject_duplicate" if duplicate else "reject", "invoice", doc_id, {"reason": reason})


REVIEWABLE = ("exception", "pending_approval", "approved")


def request_review(conn: sqlite3.Connection, doc_id: str, *, actor: Actor, note: str) -> None:
    """Ask for a second look at an invoice: an audited request with a note. It changes no status, hold or amount;
    the invoice stays where the controls put it until someone with the authority acts on it."""
    _require(conn, actor, "request_information")
    if not note.strip():
        raise WorkflowError("a review request says what should be looked at")
    inv = _invoice(conn, doc_id)
    if inv["status"] not in REVIEWABLE:
        raise WorkflowError(f"{doc_id} is {inv['status']}; only an invoice awaiting resolution, approval or posting "
                            "is sent for review")
    with transaction(conn):
        audit(conn, actor, "request_review", "invoice", doc_id, {"note": note[:500], "status": inv["status"]})


# ----------------------------------------------------------------------------------- posting


def post(conn: sqlite3.Connection, ref: Reference, policy: Policy, doc_id: str, *, actor: Actor) -> str:
    _require(conn, actor, "post")
    inv = _invoice(conn, doc_id)
    if inv["status"] != "approved":
        raise WorkflowError(f"{doc_id} is {inv['status']}; only an approved invoice is posted")
    draft = conn.execute("SELECT * FROM journal_entries WHERE doc_id = ? AND status = 'draft' AND source IN "
                         "('ap_invoice', 'ap_credit') ORDER BY je_id DESC LIMIT 1", (doc_id,)).fetchone()
    if draft is None:
        raise WorkflowError("no proposed journal entry; validate the invoice again")
    periods = ref.periods()
    with transaction(conn):
        je_id = draft["je_id"]
        if periods.get(draft["period"]) != "open":
            # The period closed after approval (POL-CLOSE 1.3): the same lines move to the earliest open period.
            moved = posting_date(date.fromisoformat(inv["invoice_date"]), periods)
            if moved is None:
                raise WorkflowError("no open period to post in")
            lines = [EntryLine(r["account"], r["department"], from_cents(r["debit_cents"]),
                               from_cents(r["credit_cents"]), r["memo"])
                     for r in conn.execute("SELECT * FROM journal_lines WHERE je_id = ? ORDER BY line_no", (je_id,))]
            discard_draft(conn, je_id)
            je_id = create_draft(conn, entry_date=moved.posting_date, source=draft["source"], lines=lines,
                                 doc_id=doc_id, reference=draft["reference"],
                                 description=f"{draft['description']}; {moved.note}")
            conn.execute("UPDATE invoices SET posting_period = ? WHERE doc_id = ?", (moved.period, doc_id))
        try:
            post_entry(conn, je_id, actor)
            _set_status(conn, doc_id, "posted")
        except (AccountingError, sqlite3.DatabaseError) as exc:
            raise WorkflowError(str(exc)) from exc
        audit(conn, actor, "post", "invoice", doc_id, {"je_id": je_id})
    return je_id


# ----------------------------------------------------------------------------------- holds and payments


def release_payment_hold(conn: sqlite3.Connection, doc_id: str, *, actor: Actor, verified: bool, reason: str,
                         new_bank_last4: str | None = None) -> None:
    """Treasury's decision on a payment-detail change (POL-VND 4.2–4.3): verified with the vendor through the
    contact on file (the master is updated first), or not verified (payment goes to the account on file)."""
    _require(conn, actor, "release_payment_hold")
    if not reason.strip():
        raise WorkflowError("record how the change was verified, or why it was not")
    hold = conn.execute("SELECT * FROM holds WHERE doc_id = ? AND kind = 'payment' AND control_id = 'CTL-05' AND "
                        "status = 'active'", (doc_id,)).fetchone()
    if hold is None:
        raise WorkflowError("there is no active bank-detail payment hold on this invoice")
    inv = _invoice(conn, doc_id)
    on_file = conn.execute("SELECT bank_last4 FROM vendors WHERE vendor_id = ?", (inv["vendor_id"],)).fetchone()
    if not verified and on_file is not None and on_file[0] == NO_ACCOUNT_ON_FILE:
        raise WorkflowError("this vendor has no bank account on file: it is paid only after Treasury verifies its "
                            "bank details with the vendor")
    if verified and (not new_bank_last4 or not new_bank_last4.isdigit() or len(new_bank_last4) != 4):
        raise WorkflowError("a verified change records the new account's last four digits")
    with transaction(conn):
        if verified:
            old = conn.execute("SELECT bank_last4 FROM vendors WHERE vendor_id = ?", (inv["vendor_id"],)).fetchone()[0]
            conn.execute("INSERT INTO vendor_changes (vendor_id, field, old_value, new_value, reason, actor_role, "
                         "actor_name, created_at) VALUES (?, 'bank_last4', ?, ?, ?, ?, ?, ?)",
                         (inv["vendor_id"], old, new_bank_last4, reason[:500], actor.role, actor.name, utc_now()))
            conn.execute("UPDATE vendors SET bank_last4 = ? WHERE vendor_id = ?", (new_bank_last4, inv["vendor_id"]))
            if conn.execute("SELECT risk FROM vendors WHERE vendor_id = ?", (inv["vendor_id"],)).fetchone()[0] \
                    == UNVERIFIED:      # a vendor registered in the session is verified with its bank details
                conn.execute("INSERT INTO vendor_changes (vendor_id, field, old_value, new_value, reason, actor_role, "
                             "actor_name, created_at) VALUES (?, 'risk', ?, 'verified', ?, ?, ?, ?)",
                             (inv["vendor_id"], UNVERIFIED, reason[:500], actor.role, actor.name, utc_now()))
                conn.execute("UPDATE vendors SET risk = 'verified' WHERE vendor_id = ?", (inv["vendor_id"],))
        outcome = "verified" if verified else "not verified; payment only to the account on file"
        conn.execute("UPDATE holds SET status = 'released', released_at = ?, released_by_role = ?, released_by_name = ?, "
                     "release_reason = ? WHERE hold_id = ?",
                     (utc_now(), actor.role, actor.name, f"{outcome}: {reason}"[:500], hold["hold_id"]))
        audit(conn, actor, "release_payment_hold", "invoice", doc_id, {"verified": verified, "reason": reason})


def pay(conn: sqlite3.Connection, policy: Policy, doc_ids: list[str], *, actor: Actor, payment_date: date) -> list[str]:
    """A simulated payment run: one payment per vendor, covering the selected posted invoices and credit notes."""
    _require(conn, actor, "run_payments")
    if not doc_ids:
        raise WorkflowError("select at least one invoice")
    by_vendor: dict[str, list[tuple[str, int, str]]] = {}
    for doc_id in dict.fromkeys(doc_ids):
        inv = _invoice(conn, doc_id)
        if inv["status"] != "posted":
            raise WorkflowError(f"{doc_id} is {inv['status']}; only posted invoices are paid")
        hold = conn.execute("SELECT control_id FROM holds WHERE doc_id = ? AND status = 'active' LIMIT 1",
                            (doc_id,)).fetchone()
        if hold:
            raise WorkflowError(f"{doc_id} has an active hold ({hold[0]}) and is excluded from payment")
        by_vendor.setdefault(inv["vendor_id"], []).append((doc_id, inv["total_cents"], inv["doc_type"]))
    acct = policy.accounting.accounts
    payments = []
    with transaction(conn):
        for vendor_id, docs in by_vendor.items():
            try:
                payment_id = record_payment(conn, vendor_id=vendor_id, documents=[(d, c) for d, c, _ in docs],
                                            payment_date=payment_date, actor=actor, ap_account=acct.ap,
                                            cash_account=acct.cash)
                for doc_id, _, doc_type in docs:
                    _set_status(conn, doc_id, "applied" if doc_type == "credit_note" else "paid")
            except (AccountingError, sqlite3.DatabaseError) as exc:
                raise WorkflowError(str(exc)) from exc
            audit(conn, actor, "pay", "payment", payment_id, {"vendor_id": vendor_id, "documents": [d for d, _, _ in docs],
                                                              "simulated": True})
            payments.append(payment_id)
    return payments


def reverse(conn: sqlite3.Connection, ref: Reference, doc_id: str, *, actor: Actor, reason: str) -> str:
    """Reverse a posted, unpaid invoice with an offsetting entry in an open period (POL-AP 11.6)."""
    _require(conn, actor, "reverse")
    if not reason.strip():
        raise WorkflowError("a reversal needs a reason")
    inv = _invoice(conn, doc_id)
    if inv["status"] != "posted":
        raise WorkflowError(f"{doc_id} is {inv['status']}; only a posted, unpaid document is reversed here")
    je = conn.execute("SELECT * FROM journal_entries WHERE doc_id = ? AND status = 'posted' AND source IN "
                      "('ap_invoice', 'ap_credit')", (doc_id,)).fetchone()
    when = posting_date(ref.as_of(), ref.periods())
    if when is None:
        raise WorkflowError("no open period for the reversal")
    with transaction(conn):
        try:
            new_id = reverse_entry(conn, je["je_id"], actor=actor, reason=reason, entry_date=when.posting_date)
            _set_status(conn, doc_id, "reversed")
        except (AccountingError, sqlite3.DatabaseError) as exc:
            raise WorkflowError(str(exc)) from exc
        audit(conn, actor, "reverse", "invoice", doc_id, {"je_id": je["je_id"], "reversal": new_id, "reason": reason})
    return new_id


def set_period(conn: sqlite3.Connection, period: str, *, status: str, actor: Actor, reason: str) -> None:
    _require(conn, actor, "close_period")
    if status not in ("open", "closed") or not reason.strip():
        raise WorkflowError("a period is opened or closed, with a reason")
    row = conn.execute("SELECT status FROM periods WHERE period = ?", (period,)).fetchone()
    if row is None:
        raise WorkflowError(f"no period {period}")
    if row["status"] == status:
        return
    with transaction(conn):
        conn.execute("UPDATE periods SET status = ? WHERE period = ?", (status, period))
        conn.execute("INSERT INTO period_events (period, action, actor_role, actor_name, reason, created_at) "
                     "VALUES (?, ?, ?, ?, ?, ?)", (period, "close" if status == "closed" else "reopen", actor.role,
                                                    actor.name, reason[:500], utc_now()))
        audit(conn, actor, f"period_{'close' if status == 'closed' else 'reopen'}", "period", period,
              {"reason": reason})
