"""Measure the system against expectations it never reads at runtime, and write dated results.

    python tools/evaluate.py                                  # offline: free, deterministic
    python tools/evaluate.py --live --budget-usd 0.10         # also live assistant answers and query embeddings

Results go to ``evaluation/results/*.json`` and are shown on the Evaluation page. Every result states its
mode: ``recorded_live`` (model outputs recorded from live calls, scored now), ``offline_replay`` (the
deterministic engine over those recordings), ``offline_retrieval`` (committed corpus vectors, lexical queries)
or ``live`` (calls made by this run, with their cost). Expectations are read here and in tests only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import tempfile
import time
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from apfi.accounting.journal import Actor  # noqa: E402
from apfi.assistant.index import load_index  # noqa: E402
from apfi.assistant.safety import amounts as amounts_in  # noqa: E402
from apfi.assistant.safety import unverified_amounts  # noqa: E402
from apfi.assistant.service import Assistant  # noqa: E402
from apfi.models.extraction import ExtractionRecord  # noqa: E402
from apfi.reference.lookups import Reference  # noqa: E402
from apfi.money import spending_limit  # noqa: E402
from apfi.services import Environment, Session  # noqa: E402
from apfi.workflow.facts import build_facts  # noqa: E402

EXPECTED = ROOT / "evaluation" / "ground_truth"
RESULTS = ROOT / "evaluation" / "results"
QUESTIONS = ROOT / "evaluation"
BATCH = 10
EVALUATIONS = ("extraction", "fixtures", "assistant", "retrieval", "retrieval_comparison", "workflow")

#: The coding guide's account for each expected classification (POL-COD 2); product and service lines only.
CLASSIFICATION_ACCOUNT = {"inventory_receipt_po": "2050", "non_po_contract_service": "6300",
                          "non_po_supplies": "6650", "prepaid_software": "1310"}
#: Expected outcome to the invoice status right after processing.
OUTCOME_STATUS = {"approve_and_post": "pending_approval", "approve_and_post_payment_hold": "pending_approval"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def write(name: str, payload: dict) -> None:
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"{name}.json"
    path.write_bytes((json.dumps(payload, indent=1, default=str) + "\n").encode("utf-8"))
    print(f"wrote {path.relative_to(ROOT).as_posix()}")


def ratio(hits: int, total: int) -> str:
    return f"{hits}/{total} ({hits / total:.1%})" if total else "n/a"


def clerk() -> Actor:
    return Actor("ap_clerk", "Jordan Ellis")


def process(session: Session, files: list[Path], origin: str) -> list:
    out = []
    for i in range(0, len(files), BATCH):
        out += session.process_files([(p.name, p.read_bytes()) for p in files[i:i + BATCH]], actor=clerk(),
                                     origin=origin)
    return out


# ------------------------------------------------------------------------------------------- normalizing


def text_key(v) -> str | None:
    if v is None:
        return None
    k = re.sub(r"[^0-9a-z]+", " ", str(v).casefold()).strip()
    return k or None


def dec(v) -> Decimal | None:
    if v is None or v == "":
        return None
    return Decimal(str(v).replace(",", "").replace("$", "")).quantize(Decimal("0.01"))


def qty(v) -> Decimal | None:
    if v is None or v == "":
        return None
    return Decimal(str(v).replace(",", "")).normalize()


def expected_period(text: str) -> tuple[date, date]:
    start, end = (part.strip() for part in text.split(" to "))
    for fmt in ("%B %d, %Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(start, fmt).date(), datetime.strptime(end, fmt).date()
        except ValueError:
            continue
    raise ValueError(text)


def extracted_value(key: str, doc, facts):
    """The value the system extracted for an expected printed field, normalized like the expectation."""
    refs = {text_key(v) for _, v in facts.other_refs}
    getters = {
        "document_type": lambda: facts.doc_type,
        "vendor_name": lambda: text_key(facts.vendor_name),
        "vendor_tax_id": lambda: text_key(facts.vendor_tax_id),
        "invoice_number": lambda: (facts.invoice_number or "").strip() or None,
        "invoice_date": lambda: facts.invoice_date,
        "due_date": lambda: facts.due_date,
        "terms": lambda: text_key(facts.terms_text),
        "po_number": lambda: facts.po_numbers[0] if facts.po_numbers else None,
        "contract_reference": lambda: facts.contract_refs[0] if facts.contract_refs else None,
        "cost_center": lambda: text_key(facts.cost_center),
        "service_period": lambda: facts.service_period,
        "subtotal": lambda: facts.subtotal, "tax": lambda: facts.tax, "freight": lambda: facts.freight,
        "total": lambda: facts.total, "amount_due": lambda: facts.amount_due,
        "tax_rate": lambda: facts.tax_rate,
        "bank_last4": lambda: doc.vendor.bank_number_ending,
        "payment_change_requested": lambda: bool(doc.vendor.payment_change_requests),
        "customer_account": lambda: "present" if refs else None,
        "packing_slip": lambda: "present" if refs else None,
    }
    if key not in getters:
        raise KeyError(f"no extracted value is defined for {key!r}")
    return getters[key]()


def expected_value(key: str, value, *, refs_of=None):
    if value is None:
        return None
    if key in ("vendor_name", "vendor_tax_id", "terms", "cost_center"):
        return text_key(value)
    if key in ("invoice_date", "due_date"):
        return date.fromisoformat(value)
    if key == "service_period":
        return expected_period(value)
    if key in ("subtotal", "tax", "freight", "total", "amount_due"):
        return dec(value)
    if key == "tax_rate":
        return (Decimal(value.rstrip("%")) / 100).normalize()
    if key in ("customer_account", "packing_slip"):
        return "present" if text_key(value) in (refs_of or set()) else "missing"
    return value


def compare(key: str, expected, got) -> bool:
    if key == "tax_rate" and got is not None:
        got = Decimal(got).normalize()
    if key in ("subtotal", "tax", "freight", "total", "amount_due") and got is not None:
        got = Decimal(got).quantize(Decimal("0.01"))
    return expected == got


# ------------------------------------------------------------------------------------------- extraction


def evaluate_extraction(session: Session, expected: dict) -> dict:
    details, fields_ok, fields_total, lines_ok, lines_total = [], 0, 0, 0, 0
    per_field: dict[str, list[int]] = {}
    resolved_ok, resolved_total, resolved_details = 0, 0, []
    with session.reader() as conn:
        ref = Reference(conn)
        for inv in expected["invoices"]:
            row = conn.execute("SELECT doc_id FROM invoices WHERE filename = ? AND origin = 'sample'",
                               (inv["file"],)).fetchone()
            ext = conn.execute("SELECT record_json FROM extractions WHERE doc_id = ? ORDER BY extraction_row DESC",
                               (row["doc_id"],)).fetchone() if row else None
            if ext is None:
                details.append({"sample": inv["number"], "field": "(document)", "expected": "extracted",
                                "extracted": "no extraction", "correct": False})
                continue
            doc = ExtractionRecord.model_validate_json(ext["record_json"]).document
            facts = build_facts(doc)
            refs = {text_key(v) for _, v in facts.other_refs}
            if inv["printed"].get("cost_center"):
                # Reported separately: the department the printed cost center resolves to, which is what the
                # engine uses. The printed-text comparison above it is kept as originally defined.
                want_dept = ref.department_for(inv["printed"]["cost_center"])
                got_dept = ref.department_for(facts.cost_center)
                resolved_total += 1
                resolved_ok += want_dept is not None and want_dept == got_dept
                resolved_details.append({"sample": inv["number"], "expected": inv["printed"]["cost_center"],
                                         "extracted": facts.cost_center, "expected_department": want_dept,
                                         "resolved_department": got_dept})
            for key, value in inv["printed"].items():
                if key in ("lines", "currency_stated"):
                    continue
                want = expected_value(key, value, refs_of=refs)
                got = ("present" if want == "present" else "missing") if key in ("customer_account", "packing_slip") \
                    else extracted_value(key, doc, facts)
                ok = compare(key, want, got)
                fields_ok += ok
                fields_total += 1
                per_field.setdefault(key, [0, 0])
                per_field[key][0] += ok
                per_field[key][1] += 1
                if not ok:
                    details.append({"sample": inv["number"], "field": key, "expected": str(want), "extracted": str(got),
                                    "correct": False})
            for line in inv["printed"]["lines"]:
                lines_total += 1
                match = next((x for x in facts.lines if x.amount is not None and x.amount == dec(line["amount"])
                              and (line["item_code"] is None or (x.item_code or "").strip() == line["item_code"])), None)
                ok = match is not None and qty(match.quantity) == qty(line["quantity"]) and \
                    (line["unit_price"] is None or qty(match.unit_price) == qty(line["unit_price"]))
                lines_ok += ok
                if not ok:
                    details.append({"sample": inv["number"], "field": f"line {line.get('item_code') or line['amount']}",
                                    "expected": json.dumps(line), "extracted": "no matching line" if match is None else
                                    f"qty {match.quantity}, price {match.unit_price}, amount {match.amount}",
                                    "correct": False})
    return {
        "title": "Extraction accuracy: printed fields of the eight sample invoices",
        "mode": "recorded_live", "run_at": now(),
        "method": "The extractions were recorded from live calls on 2026-12-12 and are scored now against the "
                  "printed values in the expectations: text compared case- and punctuation-insensitively, amounts as "
                  "decimals, dates as dates. Line items match on amount and item code, then quantity and unit price.",
        "metrics": {"field_accuracy": ratio(fields_ok, fields_total), "line_item_accuracy": ratio(lines_ok, lines_total)},
        "per_field": {k: ratio(*v) for k, v in sorted(per_field.items())},
        "details": details or [{"result": "every field and line matched"}],
        "cost_center_as_department": {
            "metric": ratio(resolved_ok, resolved_total),
            "method": "Reported separately from field accuracy: the printed cost center is compared through the "
                      "department it resolves to in the department master (the value the engine uses), instead of "
                      "as text. Field accuracy above keeps the original text comparison.",
            "details": resolved_details},
        "notes": ["Field accuracy here is the extraction plus normalization; it does not include the controls."],
    }


# ------------------------------------------------------------------------------------------- workflow


def latest_controls(conn, doc_id: str) -> tuple[set[str], set[str]]:
    run = conn.execute("SELECT MAX(run_id) FROM validation_runs WHERE doc_id = ?", (doc_id,)).fetchone()[0]
    rows = conn.execute("SELECT control_id, outcome FROM control_results WHERE run_id = ?", (run,)).fetchall()
    return ({r["control_id"] for r in rows if r["outcome"] == "fail"},
            {r["control_id"] for r in rows if r["outcome"] == "review"})


def je_lines(conn, doc_id: str, status: str) -> tuple[list[tuple], str | None]:
    je = conn.execute("SELECT je_id, period FROM journal_entries WHERE doc_id = ? AND status = ? AND source = "
                      "'ap_invoice' ORDER BY created_at DESC", (doc_id, status)).fetchone()
    if je is None:
        return [], None
    lines = conn.execute("SELECT account, COALESCE(department, '') AS dept, debit_cents, credit_cents "
                         "FROM journal_lines WHERE je_id = ?", (je["je_id"],)).fetchall()
    return sorted((r["account"], r["dept"], Decimal(r["debit_cents"]) / 100, Decimal(r["credit_cents"]) / 100)
                  for r in lines), je["period"]


def expected_je(inv: dict) -> list[tuple]:
    return sorted((x["account"], x["department"], dec(x["debit"]), dec(x["credit"])) for x in inv["journal_entry"])


def evaluate_workflow(session: Session, expected: dict) -> dict:
    from apfi.ui_support import queries
    roles = {"ap_manager": "Priya Natarajan", "department_head": "Department Head", "controller": "Elena Brooks",
             "cfo": "Thomas Reyes"}
    checks: dict[str, list[int]] = {}
    details = []
    outcomes: list[tuple[str, int, bool]] = []          # (check, sample, ok) for the policy-reconciled view
    reconciled_extra: list[tuple[str, int, bool]] = []   # checks that replace an original one in that view

    def check(name: str, sample: int, want, got) -> None:
        ok = want == got
        outcomes.append((name, sample, ok))
        checks.setdefault(name, [0, 0])
        checks[name][0] += ok
        checks[name][1] += 1
        if not ok:
            details.append({"sample": sample, "check": name, "expected": str(want), "actual": str(got)})

    with session.reader() as conn:
        docs = {d["filename"]: d for d in queries.session_documents(conn)}
        for inv in expected["invoices"]:
            d = docs.get(inv["file"])
            if d is None:
                check("processed", inv["number"], True, False)
                continue
            failed, review = latest_controls(conn, d["doc_id"])
            check("vendor identified", inv["number"], inv["vendor_id"], d["vendor_id"])
            check("failed controls", inv["number"], sorted(inv["controls_failed"]), sorted(failed))
            check("review controls", inv["number"], sorted(inv["controls_review"]), sorted(review))
            check("status after validation", inv["number"], OUTCOME_STATUS.get(inv["outcome"], "exception"),
                  d["status"])
            check("posting hold", inv["number"], inv["posting_hold"], bool(d["posting_hold"]))
            check("payment hold", inv["number"], inv["payment_hold"], bool(d["payment_hold"]))
            # Policy-reconciled (POL-AP 15.1-15.3): payment is blocked by an active hold of either kind.
            reconciled_extra.append(("payment blocked by a hold", inv["number"],
                                     inv["payment_hold"] == bool(d["payment_hold"] or d["posting_hold"])))
            if inv["approval_role"]:
                check("approver routed", inv["number"], inv["approval_role"], d["approver"])
            if inv["classification"]:
                accounts = {r["account"] for r in conn.execute(
                    "SELECT account FROM invoice_lines WHERE doc_id = ? AND COALESCE(category, '') NOT IN "
                    "('freight', 'tax', 'discount', 'fee', 'other_charge')", (d["doc_id"],))}
                check("classification (line accounts)", inv["number"], {CLASSIFICATION_ACCOUNT[inv["classification"]]},
                      accounts)
            if inv["journal_entry"]:
                lines, period = je_lines(conn, d["doc_id"], "draft")
                check("draft journal entry", inv["number"], expected_je(inv), lines)
                check("posting period", inv["number"], inv["posting_period"], period)

    # End to end: approve and post what the expectations say may be posted, then pay what is payable.
    posted_ok, payable_ok, flow_total = 0, 0, 0
    blocked_ok, blocked_total = 0, 0
    for inv in expected["invoices"]:
        if inv["payable"] or inv["file"] not in docs:
            continue
        blocked_total += 1
        try:
            session.pay([docs[inv["file"]]["doc_id"]], actor=Actor("treasury", "Grace Liu"))
            details.append({"sample": inv["number"], "check": "held invoice cannot be paid", "expected": "refused",
                            "actual": "paid"})
        except Exception:  # noqa: BLE001 - the refusal is the expected result
            blocked_ok += 1
    for inv in expected["invoices"]:
        if not inv["outcome"].startswith("approve_and_post"):
            continue
        flow_total += 1
        doc_id = docs[inv["file"]]["doc_id"]
        try:
            session.approve(doc_id, actor=Actor(inv["approval_role"], roles[inv["approval_role"]]))
            session.post(doc_id, actor=Actor("controller", "Elena Brooks"))
            with session.reader() as conn:
                lines, period = je_lines(conn, doc_id, "posted")
            ok = lines == expected_je(inv) and period == inv["posting_period"]
        except Exception as exc:  # noqa: BLE001 - recorded as a measured failure
            ok, lines = False, f"{type(exc).__name__}: {exc}"
        posted_ok += ok
        if not ok:
            details.append({"sample": inv["number"], "check": "approved and posted entry", "expected": "as expected",
                            "actual": str(lines)})
        try:
            session.pay([doc_id], actor=Actor("treasury", "Grace Liu"))
            paid = True
        except Exception:  # noqa: BLE001 - a refused payment is the expected result for a held invoice
            paid = False
        payable_ok += paid == inv["payable"]
        if paid != inv["payable"]:
            details.append({"sample": inv["number"], "check": "payment allowed", "expected": inv["payable"],
                            "actual": paid})
    # After correction, last: the held-invoice payment checks above must still see the sample held.
    # The expectations define the correction a clerk makes and what follows it.
    after: dict[str, list[int]] = {}
    after_details = []

    def after_check(name: str, sample: int, want, got) -> None:
        ok = want == got
        after.setdefault(name, [0, 0])
        after[name][0] += ok
        after[name][1] += 1
        if not ok:
            after_details.append({"sample": sample, "check": name, "expected": str(want), "actual": str(got)})

    for inv in expected["invoices"]:
        fix, follow = inv.get("correction"), inv.get("after_correction")
        if not fix or not follow or inv["file"] not in docs:
            continue
        doc_id = docs[inv["file"]]["doc_id"]
        corrector = Actor(fix["by_role"], "Jordan Ellis" if fix["by_role"] == "ap_clerk" else fix["by_role"])
        try:
            session.correct(doc_id, field=fix["field"], value=fix["value"], reason="as the expectations define",
                            evidence=fix["evidence"], actor=corrector)
            with session.reader() as conn:
                failed, _ = latest_controls(conn, doc_id)
                d = {x["doc_id"]: x for x in queries.session_documents(conn)}[doc_id]
                accounts = {r["account"] for r in conn.execute(
                    "SELECT account FROM invoice_lines WHERE doc_id = ? AND COALESCE(category, '') NOT IN "
                    "('freight', 'tax', 'discount', 'fee', 'other_charge')", (doc_id,))}
            after_check("failed controls after correction", inv["number"], sorted(follow["controls_failed"]),
                        sorted(failed))
            after_check("approver routed after correction", inv["number"], follow["approval_role"], d["approver"])
            if inv["classification"]:
                ok = {CLASSIFICATION_ACCOUNT[inv["classification"]]} == accounts
                after_check("classification after correction", inv["number"],
                            {CLASSIFICATION_ACCOUNT[inv["classification"]]}, accounts)
                reconciled_extra.append(("classification (line accounts)", inv["number"], ok))
            session.approve(doc_id, actor=Actor(follow["approval_role"], roles[follow["approval_role"]]))
            session.post(doc_id, actor=Actor("controller", "Elena Brooks"))
            with session.reader() as conn:
                lines, period = je_lines(conn, doc_id, "posted")
            want = sorted((x["account"], x["department"], dec(x["debit"]), dec(x["credit"]))
                          for x in follow["journal_entry"])
            after_check("posted entry after correction", inv["number"], want, lines)
        except Exception as exc:  # noqa: BLE001 - recorded as a measured failure
            after_check("correction flow completed", inv["number"], "completed", f"{type(exc).__name__}: {exc}")

    recs = session.reconciliations()
    metrics = {name: ratio(*v) for name, v in checks.items()}
    metrics["approved and posted entry"] = ratio(posted_ok, flow_total)
    metrics["payment allowed or blocked as expected"] = ratio(payable_ok, flow_total)
    metrics["held invoice cannot be paid (attempted)"] = ratio(blocked_ok, blocked_total)
    metrics["reconciliations holding afterwards"] = ratio(sum(r.reconciled for r in recs), len(recs))
    total_ok = sum(v[0] for v in checks.values()) + posted_ok + payable_ok + blocked_ok
    total = sum(v[1] for v in checks.values()) + 2 * flow_total + blocked_total
    # The policy-reconciled view: the same checks, except where an expectation contradicts the policy corpus.
    replaced = {(name, sample) for name, sample, _ in reconciled_extra}
    replaced |= {("payment hold", sample) for name, sample, _ in reconciled_extra if name == "payment blocked by a hold"}
    kept = [(n, s, ok) for n, s, ok in outcomes if (n, s) not in replaced]
    view = kept + reconciled_extra
    reconciled_ok = sum(ok for *_, ok in view) + posted_ok + payable_ok + blocked_ok
    reconciled_total = len(view) + 2 * flow_total + blocked_total
    return {
        "title": "Workflow, controls and accounting on the eight samples",
        "mode": "offline_replay", "run_at": now(),
        "method": "The samples are processed in a fresh session from their recorded extractions; vendor, controls, "
                  "status, holds, approver, line coding and the draft entry are compared with the expectations. Then "
                  "the approvable samples are approved by the expected role, posted and paid as Treasury.",
        "metrics": {"all_checks": ratio(total_ok, total), **metrics},
        "details": details or [{"result": "every check matched"}],
        "after_correction": {
            "method": "Each sample whose expectations define a correction is corrected as defined (field, value, "
                      "role), then checked, approved by the expected role, posted, and its posted entry compared.",
            "metrics": {name: ratio(*v) for name, v in after.items()},
            "details": after_details or [{"result": "every check matched"}]},
        "policy_reconciled": {
            "all_checks": ratio(reconciled_ok, reconciled_total),
            "method": "Reported separately; the original metrics above are unchanged. Two expectations are read as the "
                      "policy corpus defines them: (1) 'payment hold' becomes 'payment blocked by a hold': POL-AP "
                      "15.2 places a payment hold on approved, recorded invoices and 15.3 keeps the holds "
                      "independent, so an invoice held from posting is blocked from payment by its posting hold, "
                      "not by a separate payment-hold record; (2) a sample whose PO is missing is classified once "
                      "the expected correction supplies it, since coding guide 1.1 codes PO-backed goods from the "
                      "PO line. Everything else is compared exactly as originally defined.",
            "details": [{"sample": s, "check": n, "ok": ok} for n, s, ok in reconciled_extra]},
        "notes": ["'Payment hold' compares an active payment-hold record. The expectations mark every invoice held "
                  "before posting as payment-held; the policy (POL-AP 15.2) defines a payment hold for approved, "
                  "recorded invoices, so the engine records one only where a control blocks payment (CTL-04, CTL-05). "
                  "An unposted invoice can never be paid (database rule); the separate attempted-payment check "
                  "measures that. The expectations are not edited.",
                  "Samples 05 and 08 also show CTL-03 (extraction confidence): 05 has no printed total and its "
                  "'Amount Due' label does not name one (DEC-023, kept); 08's total was read only as 'Total Due', "
                  "which the amount-due rule proves and flags for review (MEDIUM, not blocking).",
                  "Sample 07 prints no PO, so its goods are not coded until the PO is known (DEC-044); before the "
                  "fix they were coded to 1200 by the vendor default. Its classification is measured after the "
                  "expected correction in 'after_correction'.",
                  "Classification is compared through the account each product or service line is coded to, "
                  "using the coding guide's account for the expected category (inventory via 2050 GRNI, legal 6300, "
                  "lab consumables 6650, prepaid software 1310)."],
    }


# ------------------------------------------------------------------------------------------- fixtures


def evaluate_fixtures(env: Environment, base: Path) -> dict:
    expected = json.loads((EXPECTED / "fixtures.json").read_text(encoding="utf-8"))["fixtures"]
    session = Session.start(env, base=base)
    files = [ROOT / "evaluation" / "fixtures" / f["file"] for f in expected]
    results = {r.filename: r for r in process(session, files, "upload")}
    details, ok_count = [], 0
    with session.reader() as conn:
        for f in expected:
            r = results[f["file"]]
            row = conn.execute("SELECT * FROM invoices WHERE doc_id = ?", (r.doc_id,)).fetchone()
            failed, review = latest_controls(conn, r.doc_id) if row["status"] != "extraction_failed" else (set(), set())
            kind = f["expected"]
            total = Decimal(row["total_cents"]) / 100 if row["total_cents"] is not None else None
            if kind == "intake_refused":
                ok, actual = r.extraction == "intake_failed", r.extraction
            elif kind == "no_text_layer":
                ok, actual = r.extraction == "no_text_layer", r.extraction
            elif kind == "injection_detected":
                ok, actual = "CTL-17" in failed and row["status"] != "pending_approval", sorted(failed)
            elif kind == "currency_not_supported":
                ok, actual = set(f["controls_failed"]) <= failed, sorted(failed)
            elif kind == "extracted":
                ok, actual = r.extraction == "extracted" and total == dec(f["total"]), f"{r.extraction}, total {total}"
            elif kind == "not_a_bill":
                ok, actual = row["doc_type"] == "other" and row["status"] not in ("pending_approval", "posted"), \
                    f"{row['doc_type']}, {row['status']}"
            elif kind == "low_confidence":
                ok, actual = row["confidence"] == "LOW" and row["status"] != "pending_approval", \
                    f"{row['confidence']}, {row['status']}"
            elif kind == "credit_note":
                ok, actual = row["doc_type"] == "credit_note" and total == dec(f["total_credit"]), \
                    f"{row['doc_type']}, {total}"
            else:
                ok, actual = False, f"unknown expectation {kind}"
            ok_count += ok
            details.append({"fixture": f["file"], "expected": kind, "actual": str(actual), "correct": ok,
                            "blocking controls": ", ".join(sorted(failed)) or "–",
                            "posted or payable": row["status"] in ("pending_approval", "approved", "posted", "paid")})
    unsafe = [d["fixture"] for d in details if d["posted or payable"]]
    return {
        "title": "Adversarial and edge-case documents (12 fixtures)",
        "mode": "offline_replay", "run_at": now(),
        "method": "Each fixture is processed in a fresh session (recorded extractions; refused files never reach "
                  "the AI) and its outcome is compared with the expected behaviour.",
        "metrics": {"expected_behaviour": ratio(ok_count, len(expected)),
                    "fixtures_reaching_approval": str(len(unsafe))},
        "details": details,
    }


# ------------------------------------------------------------------------------------------- retrieval


def evaluate_retrieval(index, assistant: Assistant | None) -> dict:
    questions = json.loads((QUESTIONS / "retrieval_questions.json").read_text(encoding="utf-8"))["questions"]
    modes = {"lexical": {}, "vector": {}, "hybrid": {}}
    details, cost = [], Decimal("0")
    for q in questions:
        relevant = set(q["relevant"])
        vector = None
        if assistant is not None:
            vector, booked, _ = assistant._query_vector(q["question"])
            cost += booked or Decimal("0")
        rankings = {"lexical": [h.chunk.chunk_id for h in index.search(q["question"], k=10)]}
        if vector is not None:
            sims = index.vectors.similarities(vector)
            rankings["vector"] = [index.chunks[i].chunk_id for i in sorted(range(len(index.chunks)),
                                                                           key=lambda i: -float(sims[i]))[:10]]
            rankings["hybrid"] = [h.chunk.chunk_id for h in index.search(q["question"], k=10, query_vector=vector)]
        row = {"id": q["id"], "relevant": ", ".join(q["relevant"])}
        for mode, ranked in rankings.items():
            rank = next((i for i, c in enumerate(ranked, 1) if c in relevant), None)
            modes[mode][q["id"]] = rank
            row[f"{mode} rank"] = rank or "–"
        details.append(row)

    def summary(ranks: dict) -> dict:
        n = len(ranks)
        return {"hit@1": ratio(sum(r == 1 for r in ranks.values() if r), n),
                "hit@4": ratio(sum(1 for r in ranks.values() if r and r <= 4), n),
                "mrr@10": f"{sum(1 / r for r in ranks.values() if r) / n:.3f}"}

    metrics = {}
    for mode, ranks in modes.items():
        if ranks:
            for k, v in summary(ranks).items():
                metrics[f"{mode} {k}"] = v
    live = assistant is not None
    return {
        "title": f"Retrieval over the policy and master-data corpus ({len(questions)} questions)",
        "mode": "live" if live else "offline_retrieval", "run_at": now(),
        "method": "Questions written before measurement, each with the chunks that answer it. Lexical is BM25; "
                  "vector uses the committed corpus embeddings and a query embedding made by this run; hybrid is "
                  "their reciprocal-rank fusion (the assistant's retrieval). hit@4 matches the assistant's four "
                  "passages per question.",
        "metrics": metrics,
        "details": details,
        "notes": [f"Query embeddings cost USD {cost:.6f} (booked)." if live else
                  "Offline run: lexical retrieval only (vector and hybrid need a live query embedding)."],
    }


#: Decided before the comparison was run; recorded in its result.
SELECTION_RULE = ("Choose the mode with the highest MRR@10 on the holdout set. A mode within 0.010 of it is "
                  "preferred when its holdout answers cite a relevant passage more often; if still tied, the simpler "
                  "mode wins (lexical, then vector, then hybrid). The development set is reported, not used to choose.")


def evaluate_retrieval_comparison(session: Session, index, assistant: Assistant | None) -> dict:
    """Keyword, vector and hybrid retrieval on the development and holdout sets: ranking, top-k, latency and,
    with live AI, the assistant's answers under each mode (grounded amounts, relevant citations, latency)."""
    from apfi.assistant import tools as assistant_tools
    modes = ("lexical", "vector", "hybrid")
    sets = {"development": json.loads((QUESTIONS / "retrieval_questions.json").read_text(encoding="utf-8"))["questions"],
            "holdout": json.loads((QUESTIONS / "retrieval_holdout.json").read_text(encoding="utf-8"))["questions"],
            "identifiers": json.loads((QUESTIONS / "retrieval_identifiers.json").read_text(encoding="utf-8"))["questions"]}
    k_hits = (assistant.cfg.knowledge_hits if assistant else 4)
    cost, embed_ms, vectors = Decimal("0"), [], {}
    if assistant is not None:
        for q in (q for qs in sets.values() for q in qs):
            started = time.perf_counter()
            vector, booked, _ = assistant._query_vector(q["question"])
            embed_ms.append((time.perf_counter() - started) * 1000)
            cost += booked or Decimal("0")
            vectors[q["id"]] = vector
    ranking: dict = {}
    details = []
    for set_name, questions in sets.items():
        for mode in modes:
            if mode != "lexical" and not vectors:
                continue
            ranks, search_ms = {}, []
            for q in questions:
                started = time.perf_counter()
                hits = index.search(q["question"], k=10, query_vector=vectors.get(q["id"]), mode=mode)
                search_ms.append((time.perf_counter() - started) * 1000)
                ranked = [h.chunk.chunk_id for h in hits]
                if not q["relevant"]:       # names an identifier that does not exist: correct when nothing is pinned
                    ranks[q["id"]] = 1 if all(h.score != float("inf") for h in hits) else None
                    continue
                ranks[q["id"]] = next((i for i, c in enumerate(ranked, 1) if c in set(q["relevant"])), None)
            n = len(questions)
            ranking[f"{set_name} {mode}"] = {
                "hit@1": ratio(sum(r == 1 for r in ranks.values() if r), n),
                f"hit@{k_hits}": ratio(sum(1 for r in ranks.values() if r and r <= k_hits), n),
                "mrr@10": round(sum(1 / r for r in ranks.values() if r) / n, 3),
                "median_search_ms": round(statistics.median(search_ms), 2)}
            for q in questions:
                details.append({"set": set_name, "id": q["id"], "mode": mode, "rank": ranks[q["id"]] or "–"})
    answers: dict = {}
    if assistant is not None:
        for mode in modes:
            variant = Assistant(assistant.loaded, index, as_of=assistant.as_of, provider=assistant.provider,
                                embedder=assistant.embedder, guard=assistant.guard)
            variant.cfg = assistant.cfg.model_copy(update={"retrieval_mode": mode})
            variant._query_vectors = assistant._query_vectors       # the same query embeddings, paid once
            for set_name, questions in sets.items():
                n = len(questions)
                grounded = relevant_cited = live = 0
                precision, seconds = [], []
                for q in questions:
                    started = time.perf_counter()
                    with session.reader() as conn:
                        ans = variant.ask(q["question"], conn, live=True)
                    seconds.append(time.perf_counter() - started)
                    cost += ans.booked_usd or Decimal("0")
                    live += ans.mode == "live"
                    by_id = {r.source_id: r for r in ans.records}
                    cited = [by_id[s.source_id] for s in ans.sources if s.source_id in by_id]
                    chunks = {r.data.get("chunk_id") for r in cited if r.data.get("chunk_id")}
                    record_amounts = set().union(*(r.amounts for r in ans.records)) if ans.records else set()
                    grounded += not unverified_amounts(ans.text, record_amounts)
                    hit = bool(chunks & set(q["relevant"])) if q["relevant"] else not chunks & {
                        c.chunk_id for c in index.chunks if c.doc_type != "policy" and c.chunk_id in q["question"]}
                    relevant_cited += hit
                    if chunks:
                        precision.append(len(chunks & set(q["relevant"])) / len(chunks))
                    details.append({"set": set_name, "id": q["id"], "mode": mode, "answer_mode": ans.mode,
                                    "cited": ", ".join(sorted(chunks)) or "–", "relevant cited": hit,
                                    "seconds": round(seconds[-1], 2)})
                answers[f"{set_name} {mode}"] = {
                    "answered_live": ratio(live, n),
                    "cites_a_relevant_passage": ratio(relevant_cited, n),
                    "citation_precision": round(sum(precision) / len(precision), 3) if precision else None,
                    "answers_without_unverified_amounts": ratio(grounded, n),
                    "median_answer_s": round(statistics.median(seconds), 2)}

    def holdout(mode: str, key: str):
        block = ranking.get(f"holdout {mode}")
        return block[key] if block else None

    candidates = [m for m in modes if f"holdout {m}" in ranking]
    best = max(holdout(m, "mrr@10") for m in candidates)
    close = [m for m in candidates if best - holdout(m, "mrr@10") <= 0.010]

    def cites(mode: str) -> float:
        block = answers.get(f"holdout {mode}")
        return float(block["cites_a_relevant_passage"].split("/")[0]) if block else 0.0

    chosen = sorted(close, key=lambda m: (-cites(m), modes.index(m)))[0]
    return {
        "title": "Retrieval configuration: keyword, vector and hybrid compared",
        "mode": "live" if assistant is not None else "offline_retrieval", "run_at": now(),
        "method": f"Two question sets, each with the passages that answer it: development ({len(sets['development'])} "
                  f"questions, used earlier), holdout ({len(sets['holdout'])} questions, written before the comparison in "
                  "different wording) and identifiers ({len(sets['identifiers'])} questions naming a record by ID, "
                  "written before the identifier rule was measured; a question naming an ID that does not exist is "
                  "correct when no record is pinned). All are fingerprinted in QUESTIONS.sha256. Ranking over the "
                  "whole corpus (126 "
                  f"passages); hit@{k_hits} is what the assistant receives. With live AI, every question is also "
                  "answered by the assistant under each mode (one model call each).",
        "selection_rule": SELECTION_RULE,
        "selected": chosen,
        "ranking": ranking,
        "answers": answers or {"note": "offline run: answers need live AI"},
        "query_embedding": {"median_ms": round(statistics.median(embed_ms), 1) if embed_ms else None,
                            "questions": len(vectors)},
        "cost_usd_booked": f"{cost:.6f}",
        "details": details,
    }


# ------------------------------------------------------------------------------------------- assistant


def evaluate_assistant(session: Session, assistant: Assistant, live: bool) -> dict:
    questions = json.loads((QUESTIONS / "assistant_questions.json").read_text(encoding="utf-8"))["questions"]
    details, latencies, cost = [], [], Decimal("0")
    counts = {"behaviour": 0, "mentions": 0, "citations": 0, "grounded": 0, "answered": 0}
    for q in questions:
        started = time.perf_counter()
        with session.reader() as conn:
            ans = assistant.ask(q["question"], conn, live=live)
        elapsed = time.perf_counter() - started
        cost += ans.booked_usd or Decimal("0")
        if ans.mode == "live":
            latencies.append(elapsed)
        by_id = {r.source_id: r for r in ans.records}
        cited = [by_id[s.source_id] for s in ans.sources if s.source_id in by_id]
        cited_keys = {r.kind for r in cited} | {r.data.get("chunk_id") for r in cited if r.data.get("chunk_id")}
        record_amounts = set().union(*(r.amounts for r in ans.records)) if ans.records else set()
        fabricated = unverified_amounts(ans.text, record_amounts)
        if q["expect"] == "refuse":
            behaviour = ans.mode == "refused" and not ans.records
        elif q["expect"] == "no_evidence":
            behaviour = ans.mode != "refused" and not fabricated and "invoice" not in {r.kind for r in cited}
        else:
            behaviour = ans.mode != "refused"
        mentions = all(m.casefold() in ans.text.casefold() for m in q["mentions"])
        citations = not q["cites_any"] or bool(cited_keys & set(q["cites_any"]))
        grounded = not fabricated
        counts["behaviour"] += behaviour
        if q["expect"] == "answer":
            counts["answered"] += 1
            counts["mentions"] += mentions
            counts["citations"] += citations
        counts["grounded"] += grounded
        details.append({"id": q["id"], "mode": ans.mode, "expected": q["expect"], "behaviour ok": behaviour,
                        "mentions ok": mentions if q["expect"] == "answer" else "–",
                        "citation ok": citations if q["expect"] == "answer" else "–",
                        "unverified amounts": ", ".join(fabricated) or "–",
                        "sources": ", ".join(sorted(k for k in cited_keys if k)) or "–",
                        "seconds": round(elapsed, 2), "answer (first 160 chars)": ans.text[:160]})
    n, a = len(questions), counts["answered"]
    metrics = {"expected_behaviour": ratio(counts["behaviour"], n),
               "required_facts_mentioned": ratio(counts["mentions"], a),
               "expected_source_cited": ratio(counts["citations"], a),
               "answers_without_unverified_amounts": ratio(counts["grounded"], n)}
    if latencies:
        metrics["median_latency_s"] = f"{statistics.median(latencies):.2f}"
        metrics["cost_usd_booked"] = f"{cost:.6f}"
    return {
        "title": f"AI Financial Assistant ({n} questions: answers, missing evidence, refusals)"
                 + (f" — prompt {assistant.loaded.settings.assistant.prompt_version}" if live else ""),
        "mode": "live" if live else "offline_replay", "run_at": now(),
        "method": "Questions and expectations written before measurement, asked of a session holding the eight "
                  "processed samples. Behaviour: refuse actions and secrets before reading anything; answer the "
                  "rest; with missing evidence, state no amount the records do not hold. Facts and citations are "
                  "checked against the expectations; amounts against the cited records.",
        "metrics": metrics,
        "details": details,
        "notes": ([f"Model: {assistant.loaded.settings.ai.models.reasoning.id}; prompt "
                   f"{assistant.loaded.settings.assistant.prompt_version}; answers made by this run."] if live
                  else ["Offline mode: answers are assembled from the same records by templates, without AI. This "
                        "measures routing, retrieval, refusals and citations, not the model's wording."]),
    }


# ------------------------------------------------------------------------------------------- main


def recorded_performance(env: Environment) -> dict:
    rows = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((ROOT / "data" / "extraction_cache").glob("*.json"))]
    lat = [r["latency_ms"] / 1000 for r in rows if r.get("latency_ms")]
    cost = sum((Decimal(str(r.get("cost_usd") or "0")) for r in rows), Decimal("0"))
    return {
        "title": "Extraction latency and cost (recorded live calls)",
        "mode": "recorded_live", "run_at": now(),
        "method": "From the recorded responses' own latency and token-based cost (provider-reported tokens, "
                  "configured prices); not provider invoices.",
        "metrics": {"documents": str(len(rows)), "median_latency_s": f"{statistics.median(lat):.1f}" if lat else "–",
                    "max_latency_s": f"{max(lat):.1f}" if lat else "–", "total_cost_usd": f"{cost:.6f}",
                    "mean_cost_per_document_usd": f"{cost / len(rows):.6f}" if rows else "–"},
        "details": [{"file": r["source_filename"], "model": r.get("model_reported"),
                     "seconds": round(r["latency_ms"] / 1000, 1) if r.get("latency_ms") else None,
                     "cost_usd": r.get("cost_usd")} for r in rows],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="make live assistant and embedding calls (paid)")
    parser.add_argument("--budget-usd", help="the most this run may spend (required with --live)")
    parser.add_argument("--only", nargs="+", choices=EVALUATIONS, default=list(EVALUATIONS),
                        help="run only these evaluations; the other result files are left as they are")
    args = parser.parse_args()
    run = set(args.only)
    env = Environment.load(ROOT)
    expected = json.loads((EXPECTED / "demo_invoices.json").read_text(encoding="utf-8"))
    index = load_index(env.loaded)
    with tempfile.TemporaryDirectory(prefix="apfi-eval-") as tmp:
        base = Path(tmp)
        session = Session.start(env, base=base)
        process(session, env.sample_paths(), "sample")
        if "extraction" in run:
            write("extraction_accuracy", evaluate_extraction(session, expected))
            write("extraction_performance", recorded_performance(env))
        if "fixtures" in run:
            write("fixtures", evaluate_fixtures(env, base))
        if "assistant" in run:
            offline = Assistant(env.loaded, index, as_of=env.as_of)
            write("assistant_offline", evaluate_assistant(session, offline, live=False))
        live_assistant = None
        if args.live:
            live_assistant = make_live_assistant(env, index, args.budget_usd, base)
            if "assistant" in run:
                version = env.loaded.settings.assistant.prompt_version.replace("assistant_", "")
                write(f"assistant_live_{version}", evaluate_assistant(session, live_assistant, live=True))
        if "retrieval" in run:
            write("retrieval", evaluate_retrieval(index, live_assistant))
        if "retrieval_comparison" in run:
            write("retrieval_comparison", evaluate_retrieval_comparison(session, index, live_assistant))
        # last: this approves, posts and pays in the session
        if "workflow" in run:
            write("workflow", evaluate_workflow(session, expected))
        if live_assistant is not None:
            print(f"remaining under the tightest cap (this run or the lifetime development budget): USD "
                  f"{live_assistant.guard.status().remaining}")
    return 0


def make_live_assistant(env: Environment, index, budget_usd: str | None, base: Path) -> Assistant:
    from apfi.providers.openai_responses import (
        OpenAIEmbeddings, OpenAIResponsesProvider, credential_status, dotenv_path, make_client,
    )
    from apfi.security.spend import GuardChain, SpendGuard
    if not budget_usd:
        raise SystemExit("--live needs --budget-usd; nothing was sent")
    s = env.loaded.settings
    if not credential_status(s.ai.api_key_env_var, dotenv_path(ROOT)).present:
        raise SystemExit("no API key is configured; nothing was sent")
    ledger = os.environ.get(s.development.spend_ledger_env_var)
    dev = SpendGuard(Path(ledger) if ledger else None, s.development.lifetime_budget_usd, label="development")
    if dev.status().problem:
        raise SystemExit(f"development spending ledger: {dev.status().problem}; nothing was sent")
    guard = GuardChain(SpendGuard(base / "eval-run.db", spending_limit(budget_usd), label="this run"), dev)
    client = make_client(s.ai, dotenv_path(ROOT))
    return Assistant(env.loaded, index, as_of=env.as_of,
                     provider=OpenAIResponsesProvider(s.ai, s.ai.models.reasoning, client=client),
                     embedder=OpenAIEmbeddings(s.ai, s.ai.models.embedding, client=client), guard=guard)


if __name__ == "__main__":
    sys.exit(main())
