"""One invoice, end to end: the original document, what was extracted and how it was classified, the validation
in plain English, and the decisions its status and the controls permit. Upload Invoices shows it in full under
View Details; Invoice Records shows the compact ``summary`` of each invoice in a batch.

Every action goes through ``apfi.services.Session``; the workflow checks permission, approval limit, segregation
of duties and holds again underneath, and a refusal is shown as it is. Nothing here decides an outcome.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import streamlit as st

from app import nav, plain, state, ui
from apfi.accounting.journal import Actor
from apfi.classify.recommend import eligible_accounts
from apfi.reference.lookups import Reference
from apfi.ui_support import format as fmt
from apfi.ui_support import queries
from apfi.workflow.lifecycle import CORRECTABLE, NO_ACCOUNT_ON_FILE, REVIEWABLE, WorkflowError

SOURCES = {"recorded": "Read by AI: a recorded extraction, replayed at no cost",
           "fresh_ai": "Read by AI just now (live)", "session_cache": "Read earlier in this session"}


# ------------------------------------------------------------------------------------------- loading


def load(doc_id: str) -> tuple[dict, dict] | None:
    """The invoice's full record and a summary (status, total, holds, required approver, failing checks)."""
    with state.session().reader() as conn:
        detail = queries.document_detail(conn, doc_id)
        if detail is None:
            return None
        names = queries.account_names(conn)
    inv = detail["invoice"]
    controls = detail["controls"]
    route = next((c["route"] for c in controls if c["control_id"] == "CTL-14" and c["outcome"] == "pass"), None)
    active = {h["kind"] for h in detail["holds"] if h["status"] == "active"}
    doc = {"doc_id": doc_id, "status": inv["status"], "origin": inv["origin"],
           "total": None if inv["total_cents"] is None else Decimal(inv["total_cents"]) / 100,
           "approver": route, "vendor_id": inv["vendor_id"], "posting_hold": "posting" in active,
           "payment_hold": "payment" in active,
           "failing": [c["control_id"] for c in controls if c["outcome"] == "fail" and c["blocks_posting"]]}
    detail["account_names"] = names
    return doc, detail


# ------------------------------------------------------------------------------------------- document


def document_bytes(detail: dict) -> tuple[bytes | None, str]:
    """The original file of a document of this session (a demo sample or the visitor's own upload)."""
    inv = detail["invoice"]
    env, s = state.environment(), state.session()
    if inv["origin"] == "sample":
        folder = env.loaded.path(env.loaded.settings.paths.samples_dir)
        path = folder / inv["filename"]
        if path.parent == folder and path.is_file():
            return path.read_bytes(), inv["file_format"] or "pdf"
    elif inv["origin"] == "upload":
        path = s.upload_path(inv["doc_id"])
        if path is not None:
            return path.read_bytes(), inv["file_format"] or "pdf"
    return None, inv["file_format"] or ""


def preview(detail: dict) -> None:
    data, kind = document_bytes(detail)
    if data is None:
        st.caption("The original file is not available for this invoice.")
        return
    if kind == "pdf":
        from apfi.extract.pdf import page_count, render_page_png

        try:
            pages = page_count(data)
            for page in range(1, min(pages, 3) + 1):
                st.image(render_page_png(data, page, zoom=1.3), width="stretch",
                         caption=f"Page {page} of {pages}" if pages > 1 else None)
        except Exception:  # noqa: BLE001 - an unreadable file shows no preview
            st.caption("No preview: the file could not be rendered.")
    else:
        from apfi.extract.engine import intake_limits
        from apfi.extract.intake import intake_bytes

        intake = intake_bytes(detail["invoice"]["filename"], data, intake_limits(state.environment().loaded))
        if intake.ok:
            st.caption(f"{kind.upper()} file, shown as text")
            for page in intake.pages[:3]:
                st.code(page.text, language=None, wrap_lines=True)
        else:
            st.caption(ui.md(f"No preview: {intake.detail}"))


# ------------------------------------------------------------------------------------------- extraction


def _grni() -> str:
    return state.session().policy.accounting.accounts.grni


def category_of(detail: dict) -> str:
    lines = [ln for ln in detail["lines"] if ln["account"]]
    if not lines:
        return plain.category(None, None, grni=_grni())
    main = max(lines, key=lambda ln: abs(ln["amount_cents"] or 0))
    return plain.category(main["account"], detail["account_names"].get(main["account"]), grni=_grni())


def extracted(detail: dict) -> None:
    inv = detail["invoice"]
    names = detail["account_names"]
    accounts = list(dict.fromkeys(ln["account"] for ln in detail["lines"] if ln["account"]))
    departments = list(dict.fromkeys(ln["department"] for ln in detail["lines"] if ln["department"]))
    vendor = detail["vendor"] or (f"{inv['vendor_name_printed']} (not found in the reference vendor list)"
                                  if inv["vendor_name_printed"] else None)
    ui.fields([
        ("Vendor", vendor, ""), ("Invoice number", inv["invoice_number"], ""),
        ("Invoice date", fmt.day(inv["invoice_date"]) if inv["invoice_date"] else None, ""),
        ("Due date", fmt.day(inv["due_date"]) if inv["due_date"] else None, ""),
        ("Purchase order", inv["po_number"] or ("None (contract " + inv["contract_id"] + ")" if inv["contract_id"]
                                                else "None"), ""),
        ("Subtotal", fmt.usd_cents(inv["subtotal_cents"]) if inv["subtotal_cents"] is not None else None, "money"),
        ("Tax", fmt.usd_cents(inv["tax_cents"]) if inv["tax_cents"] is not None else "$0.00", "money"),
        ("Total", fmt.usd_cents(inv["total_cents"]) if inv["total_cents"] is not None else None, "money"),
        ("Expense category", category_of(detail), ""),
        ("GL account", ", ".join(f"{a} {names.get(a, '')}".strip() for a in accounts) or None, ""),
        ("Department", ", ".join(departments) or inv["department"] or "Not applicable", ""),
    ])
    conf = (detail["verification"] or {}).get("confidence") or {}
    if conf and conf.get("level") != "HIGH":
        with st.container(border=True):
            st.markdown(ui.md(f":material/warning: **Extraction confidence {str(conf.get('level')).lower()}:** "
                              "some values could not be fully verified against the document."))
            for reason in conf.get("reasons", [])[:3]:
                st.caption(ui.md(f"• {reason}"))
    if detail["lines"]:
        ui.table([{"Description": ln["description"], "Qty": ln["quantity"] or "",
                   "Unit price": fmt.usd(Decimal(ln["unit_price"])) if ln["unit_price"] else "",
                   "Amount": fmt.usd_cents(ln["amount_cents"]),
                   "GL account": f"{ln['account']} {names.get(ln['account'], '')}" if ln["account"] else "Not coded"}
                  for ln in detail["lines"]])
    source = (detail["extraction"] or {}).get("source")
    if source:
        st.caption(SOURCES.get(source, source) + ". Values are checked against the document's own text and "
                   "arithmetic; accounting codes come from fixed rules or a person's confirmed choice, never "
                   "directly from the AI.")


# ------------------------------------------------------------------------------------------- validation


def _problem(detail: dict, c: dict) -> None:
    blocks = ("Blocks posting", "red") if c["blocks_posting"] else ("Blocks payment", "orange") \
        if c["blocks_payment"] else ("Needs review", "orange")
    with st.container(border=True):
        top = st.columns([5, 2])
        top[0].markdown(ui.md(f"**{plain.check_title(c['control_id'], c['name'], ok=False, evidence=c['evidence'])}**"))
        with top[1]:
            st.badge(blocks[0], icon=":material/block:" if blocks[1] == "red" else ":material/visibility:",
                     color=blocks[1])
        st.write(ui.md(c["explanation"]))
        ev = c["evidence"] or {}
        if ev.get("expected") or ev.get("actual"):
            st.caption(ui.md(f"**Expected:** {ev.get('expected', '—')}  \n**On the invoice:** {ev.get('actual', '—')}"))
        action = c["resolution"] or "Review the evidence and resolve it before the invoice is posted."
        st.markdown(ui.md(f":material/lightbulb: **Recommended action:** {action}"))
        explain_button(detail["invoice"]["doc_id"], c["control_id"])


def validation(detail: dict) -> None:
    results = [c for c in detail["controls"] if c["outcome"] != "not_applicable"]
    if not results:
        st.caption("Not validated: the file could not be read, or it is not an invoice.")
        return
    problems = [c for c in results if c["outcome"] in ("fail", "review")]
    problems.sort(key=lambda c: (not c["blocks_posting"], not c["blocks_payment"]))
    if not problems:
        st.success(f"All {len(results)} checks passed.", icon=":material/check_circle:")
    for c in problems:
        _problem(detail, c)
    ui.passed([plain.check_title(c["control_id"], c["name"], ok=True) for c in results if c["outcome"] == "pass"])


def explain_button(doc_id: str, control_id: str) -> None:
    key = f"explain_{doc_id}_{control_id}"
    live_ai = state.ai_runtime().live
    label = "Explain with AI" if live_ai else "Explain (from the records, no AI)"
    if st.button(label, key=key, icon=":material/smart_toy:" if live_ai else ":material/article:", type="tertiary",
                 help=None if live_ai else "Live AI is off: the explanation is assembled from the check's evidence "
                                           "and the policy, with the same sources."):
        live, why = state.live_check("ai_explanations")
        with st.spinner("Explaining…"), state.session().reader() as conn:
            answer = state.assistant().explain(doc_id, control_id, conn, live=live)
        if live:
            state.usage().record("ai_explanations")
        state.log_ai("explanation", answer)
        st.session_state[key + "_answer"] = (answer, why)
    if key + "_answer" in st.session_state:
        answer, why = st.session_state[key + "_answer"]
        st.caption(":material/bolt: Live AI explanation" if answer.mode == "live" else
                   f":material/cloud_off: Explained from the records, without AI ({why})")
        st.markdown(ui.md(answer.text))
        if answer.sources:
            st.caption(ui.md("Sources: " + "; ".join(s.citation for s in answer.sources)))


# ------------------------------------------------------------------------------------------- accounting


def journal_table(lines: list[dict]) -> None:
    rows = [{"Account": f"{ln['account']} {ln['account_name']}", "Department": ln["department"] or "",
             "Debit": fmt.usd(ln["debit"]) if ln["debit"] else "",
             "Credit": fmt.usd(ln["credit"]) if ln["credit"] else ""} for ln in lines]
    debit = sum((ln["debit"] or 0 for ln in lines), Decimal("0"))
    credit = sum((ln["credit"] or 0 for ln in lines), Decimal("0"))
    rows.append({"Account": "Total", "Department": "", "Debit": fmt.usd(debit), "Credit": fmt.usd(credit)})
    ui.table(rows)


def entry(detail: dict, status: str) -> dict | None:
    wanted = ("posted",) if status != "draft" else ("draft",)
    found = [e for e in detail["entries"] if e["status"] in wanted and e["doc_id"] == detail["invoice"]["doc_id"]]
    return found[-1] if found else None


def history(detail: dict) -> None:
    rows = []
    for a in detail["audit"]:
        if a["action"] in ("approve", "post", "reject", "reject_duplicate", "correct", "request_review",
                           "release_payment_hold", "reverse", "pay"):
            note = a["detail"].get("note") or a["detail"].get("reason") or a["detail"].get("comment") or ""
            if a["action"] == "correct":
                note = f"{plain.FIELDS.get(a['detail'].get('field'), a['detail'].get('field'))}: " \
                       f"{a['detail'].get('old') or '—'} → {a['detail'].get('new')} ({a['detail'].get('reason')})"
            rows.append({"When": fmt.when(a["at"]), "Who": f"{ui.role_label(a['actor_role'])} · {a['actor_name']}",
                         "What": a["action"].replace("_", " ").capitalize(), "Note": note})
    if rows:
        ui.table(rows)
    else:
        st.caption("No approvals, corrections or review requests yet.")


def vendor_card(doc: dict) -> None:
    if not doc["vendor_id"]:
        st.caption("This vendor is not in the vendor records.")
        return
    with state.session().reader() as conn:
        v = queries.vendor_detail(conn, doc["vendor_id"])["vendor"]
    ui.fields([("Vendor ID", v.get("vendor_id"), ""), ("Status", str(v.get("status") or "").capitalize(), ""),
               ("Payment terms", v.get("terms_text"), ""), ("Bank account ending", v.get("bank_last4"), ""),
               ("Category", str(v.get("category") or "").replace("_", " ").capitalize(), ""),
               ("PO required", "Yes" if v.get("po_required") else "No", "")])


# ------------------------------------------------------------------------------------------- actions


def _who(p: dict | None) -> str:
    if not p:
        return "nobody"
    role = ui.role_label(p["role"])
    return p["name"] if p["name"].startswith(role) else f"{role} ({p['name']})"


def _act(fn, success: str, icon: str) -> bool:
    try:
        fn()
    except WorkflowError as exc:
        ui.action_error(exc)
        return False
    st.toast(success, icon=icon)
    return True


def _approve_and_post(doc: dict) -> None:
    s = state.session()
    approver = state.approver_for(doc)
    poster = state.poster_for(approver["role"] if approver else None)

    def go() -> None:
        if doc["status"] == "pending_approval":
            if approver is None:
                raise WorkflowError("no one in the approval matrix has the authority for this amount")
            s.approve(doc["doc_id"], actor=Actor(approver["role"], approver["name"]))
        if poster is None:
            raise WorkflowError("no one may post")
        s.post(doc["doc_id"], actor=Actor(poster["role"], poster["name"]))

    if _act(go, "Invoice successfully recorded.", ":material/account_balance:"):
        st.rerun()


def _default_field(doc: dict) -> str:
    failing = set(doc["failing"])
    for controls, field in (({"CTL-02", "CTL-09"}, "po_number"), ({"CTL-13", "CTL-12"}, "contract_id"),
                            ({"CTL-16"}, "account"), ({"CTL-04"}, "vendor_id")):
        if failing & controls:
            return field
    return "po_number"


def _options(doc: dict, field: str) -> list[str]:
    with state.session().reader() as conn:
        ref = Reference(conn)
        if field == "department":
            return sorted(ref.departments())
        if field == "account":
            return sorted(f"{a}" for a in ref.accounts())
        if not doc.get("vendor_id"):
            return []
        detail = queries.vendor_detail(conn, doc["vendor_id"])
    if field == "po_number":
        return [p["po_number"] for p in detail["purchase_orders"] if p["status"] == "open"]
    if field == "contract_id":
        return [c["contract_id"] for c in detail["contracts"] if c["status"] == "active"]
    return []


def _correct(doc: dict) -> None:
    doc_id = doc["doc_id"]
    fields = list(CORRECTABLE)
    field = st.selectbox("What to correct", fields, index=fields.index(_default_field(doc)),
                         format_func=plain.FIELDS.get, key=f"fix_field_{doc_id}")
    options = _options(doc, field)
    department = None
    value = (st.selectbox("Correct value", options, key=f"fix_value_{doc_id}_{field}") if options else
             st.text_input("Correct value", key=f"fix_text_{doc_id}_{field}"))
    if field == "account":
        department = st.selectbox("Department", _options(doc, "department"), key=f"fix_dept_{doc_id}")
    reason = st.text_input("Reason", key=f"fix_reason_{doc_id}", placeholder="e.g. PO omitted by the vendor")
    evidence = st.text_input("Evidence", key=f"fix_evidence_{doc_id}",
                             placeholder="e.g. the only open PO for these items; quantities and prices match")
    st.caption("Amounts are never changed. The invoice is validated again, and whoever corrects it cannot "
               "approve it.")
    if st.button("Apply correction", type="primary", key=f"fix_go_{doc_id}", icon=":material/edit:"):
        if _act(lambda: state.session().correct(doc_id, field=field, value=str(value or ""), reason=reason,
                                                evidence=evidence, actor=state.clerk(), department=department),
                "Corrected and validated again", ":material/check:"):
            st.rerun()


def _review(doc: dict, problem: str) -> None:
    doc_id = doc["doc_id"]
    note = st.text_area("What should be looked at", key=f"review_note_{doc_id}", height=80,
                        value=f"Please review: {problem}" if problem else "")
    st.caption("The request is recorded in the invoice's history. The invoice stays where the checks put it until "
               "someone with the authority acts on it.")
    if st.button("Send for review", type="primary", key=f"review_go_{doc_id}", icon=":material/send:"):
        if _act(lambda: state.session().request_review(doc_id, actor=state.clerk(), note=note),
                "Review requested", ":material/send:"):
            st.rerun()


def _reject(doc: dict) -> None:
    doc_id = doc["doc_id"]
    is_dup = "CTL-06" in doc["failing"]
    arithmetic = bool({"CTL-07", "CTL-08"} & set(doc["failing"]))
    default = ("Resubmission of an invoice already processed" if is_dup else
               "Amounts or tax incorrect; corrected invoice requested from the vendor" if arithmetic else "")
    reason = st.text_input("Reason", key=f"rej_reason_{doc_id}", value=default)
    duplicate = st.checkbox("Confirmed duplicate", value=is_dup, key=f"rej_dup_{doc_id}", disabled=not is_dup)
    if st.button("Reject invoice", type="primary", key=f"rej_go_{doc_id}", icon=":material/cancel:"):
        if _act(lambda: state.session().reject(doc_id, actor=state.clerk(), reason=reason, duplicate=duplicate),
                "Invoice rejected", ":material/cancel:"):
            st.rerun()


def _verify_bank(doc: dict) -> None:
    doc_id = doc["doc_id"]
    treasury = state.holder_of("release_payment_hold")
    with state.session().reader() as conn:
        vendor = queries.vendor_detail(conn, doc["vendor_id"])["vendor"] if doc["vendor_id"] else {}
    new_vendor = vendor.get("bank_last4") == NO_ACCOUNT_ON_FILE
    st.caption(ui.md(f"A vendor registered in this session, with no bank account on file. {_who(treasury)} confirms "
                     "its bank details with the vendor through an independently sourced contact (never one printed "
                     "on the invoice); until then the invoice is not paid." if new_vendor else
                     f"A request to pay a new bank account. {_who(treasury)} confirms it with the vendor through "
                     "the contact details already on file; until then the invoice is not paid."))
    reason = st.text_input("How it was checked", key=f"ver_reason_{doc_id}",
                           placeholder="e.g. confirmed by phone at the number on file")
    last4 = st.text_input("New account ending (if confirmed)", max_chars=4, key=f"ver_last4_{doc_id}")
    actor = Actor(treasury["role"], treasury["name"]) if treasury else state.clerk()
    c1, c2 = st.columns(2)
    if c1.button("Confirmed: update and release", type="primary", key=f"ver_yes_{doc_id}"):
        if _act(lambda: state.session().release_payment_hold(doc_id, actor=actor, verified=True, reason=reason,
                                                              new_bank_last4=last4 or None),
                "Bank details confirmed; payment released", ":material/verified_user:"):
            st.rerun()
    if not new_vendor and c2.button("Not confirmed: pay the account on file", key=f"ver_no_{doc_id}"):
        if _act(lambda: state.session().release_payment_hold(doc_id, actor=actor, verified=False, reason=reason),
                "Released to the account on file", ":material/gpp_bad:"):
            st.rerun()


def _new_vendor(doc: dict, detail: dict) -> bool:
    """An invoice whose printed vendor matches nothing in the vendor records, and can be registered now."""
    return (doc["status"] in ("exception", "pending_approval") and not doc["vendor_id"]
            and "CTL-04" in doc["failing"] and bool(detail["invoice"]["vendor_name_printed"]))


def _default_terms(inv: dict) -> int:
    if inv["invoice_date"] and inv["due_date"]:
        days = (date.fromisoformat(inv["due_date"]) - date.fromisoformat(inv["invoice_date"])).days
        if 0 <= days <= 120:
            return days
    return 30


def _recommend(doc_id: str, key: str, accounts: list[str], departments: list[str]) -> None:
    rt = state.ai_runtime()
    live, why = state.live_check("ai_explanations")
    with st.spinner("Recommending an account…" if live else "Looking for a suggestion…"):
        rec = state.session().recommend_account(doc_id, provider=rt.provider, guard=rt.guard, live=live)
    if live:
        state.usage().record("ai_explanations")
    state.log_ai("account recommendation", rec)
    st.session_state[key] = (rec, why)
    if rec.account in accounts:                     # pre-fill the choices; the person still decides
        st.session_state[f"reg_account_{doc_id}"] = rec.account
    if rec.department in departments:
        st.session_state[f"reg_dept_{doc_id}"] = rec.department


def _register(doc: dict, detail: dict) -> None:
    doc_id, inv = doc["doc_id"], detail["invoice"]
    printed = inv["vendor_name_printed"]
    s = state.session()
    with s.reader() as conn:
        ref = Reference(conn)
        names = eligible_accounts(ref, s.policy)
        departments = sorted(ref.departments())
    accounts = list(names)
    key = f"reg_rec_{doc_id}"
    live_ai = state.ai_runtime().live
    if st.button("Recommend GL account with AI" if live_ai else "Suggest a GL account (no AI)",
                 key=f"reg_ai_{doc_id}", icon=":material/smart_toy:" if live_ai else ":material/article:",
                 type="tertiary"):
        _recommend(doc_id, key, accounts, departments)
    if key in st.session_state:
        rec, why = st.session_state[key]
        if rec.source == "ai":
            st.caption(ui.md(f":material/bolt: **AI recommendation** ({rec.confidence} confidence): {rec.account} "
                             f"{rec.account_name}" + (f", department {rec.department}" if rec.department else "")
                             + f". {rec.rationale} A recommendation only: check it against the invoice."))
        elif rec.source == "keyword":
            st.caption(ui.md(f":material/article: **Keyword suggestion** (no AI): {rec.account} {rec.account_name}. "
                             f"{rec.rationale}" + ("" if why == "live" else f" Live AI: {state.plain_reason(why)}")))
        else:
            st.caption(ui.md(f":material/info: {rec.rationale}"
                             + ("" if why == "live" else f" Live AI: {state.plain_reason(why)}")))
        for note in rec.notes:
            st.caption(ui.md(f"• {note}."))
    name = st.text_input("Legal name (as printed on the invoice)", value=printed, key=f"reg_name_{doc_id}")
    account = st.selectbox("Default GL account", accounts, index=None, key=f"reg_account_{doc_id}",
                           format_func=lambda a: f"{a} {names[a]}", placeholder="Choose an account")
    c1, c2 = st.columns(2)
    department = c1.selectbox("Department", departments, index=None, key=f"reg_dept_{doc_id}",
                              placeholder="Choose a department")
    terms = c2.number_input("Payment terms (days)", min_value=0, max_value=120, step=1,
                            value=_default_terms(inv), key=f"reg_terms_{doc_id}")
    reason = st.text_input("Reason", key=f"reg_reason_{doc_id}",
                           placeholder="e.g. new advisory firm engaged by Finance")
    approver = next((p for p in state.personas() if p["role"] == "controller"), None) or state.holder_of("approve")
    clerk = state.clerk()
    st.caption(ui.md(f"Requested by {ui.role_label(clerk.role)} ({clerk.name}), approved by {_who(approver)}: a "
                     "simulated sign-off. The vendor is registered for this session only and marked **not "
                     "independently verified**, with no bank account on file: its invoices can be approved and "
                     "posted, but are not paid until Treasury verifies the bank details with the vendor."))
    if st.button("Register vendor", type="primary", key=f"reg_go_{doc_id}", icon=":material/person_add:",
                 disabled=not (account and department)):
        actor = Actor(approver["role"], approver["name"]) if approver else clerk
        if _act(lambda: s.register_vendor(doc_id, legal_name=name, account=account, department=department,
                                          terms_days=int(terms), reason=reason, requested_by=clerk,
                                          approved_by=actor),
                "Vendor registered; its invoices were validated again", ":material/person_add:"):
            st.session_state.pop(key, None)
            st.rerun()


def _reverse(doc: dict) -> None:
    doc_id = doc["doc_id"]
    controller = state.holder_of("reverse")
    reason = st.text_input("Reason", key=f"rev_reason_{doc_id}")
    st.caption(ui.md(f"A posted entry is never edited: {_who(controller)} records a reversing entry."))
    if st.button("Reverse posting", key=f"rev_go_{doc_id}", icon=":material/undo:"):
        actor = Actor(controller["role"], controller["name"]) if controller else state.clerk()
        if _act(lambda: state.session().reverse(doc_id, actor=actor, reason=reason), "Posting reversed",
                ":material/undo:"):
            st.rerun()


def _pay(doc: dict) -> None:
    payer = state.holder_of("run_payments")
    actor = Actor(payer["role"], payer["name"]) if payer else state.clerk()
    if _act(lambda: state.session().pay([doc["doc_id"]], actor=actor), "Payment recorded (simulated)",
            ":material/payments:"):
        st.rerun()


def _hold_note(doc: dict) -> str:
    """Why an invoice that may be approved is not paid yet, by the control that holds its payment."""
    if "CTL-04" in doc["failing"]:
        return "It is not paid until its vendor is identified and verified."
    return ("It can be approved and posted, but it will not be paid until the bank details are confirmed with the "
            "vendor.")


def decisions(doc: dict, detail: dict) -> None:
    """Review and post: only the actions the invoice's status and checks permit."""
    status, doc_id = doc["status"], doc["doc_id"]
    problems = [c for c in detail["controls"] if c["outcome"] in ("fail", "review")]
    blocking = [c for c in problems if c["blocks_posting"]]
    first_problem = plain.check_title(problems[0]["control_id"], problems[0]["name"], ok=False) if problems else ""
    if status in REVIEWABLE or status == "extraction_failed":
        if blocking:
            titles = ", ".join(plain.check_title(c["control_id"], c["name"], ok=False, evidence=c["evidence"])
                               for c in blocking)
            st.error(ui.md(f"**Cannot be posted yet:** {titles}. See the recommended action below."),
                     icon=":material/block:")
        if _new_vendor(doc, detail):
            with st.container(border=True):
                st.markdown(ui.md(f":material/storefront: **New vendor:** {detail['invoice']['vendor_name_printed']} "
                                  "is not in the vendor records. This is missing reference information, not an "
                                  "error on the invoice. Review it and register the vendor for this session."))
                with st.popover("Review and Register Vendor", icon=":material/person_add:"):
                    _register(doc, detail)
        approver = state.approver_for(doc) if status == "pending_approval" else None
        poster = state.poster_for(approver["role"] if approver else None)
        can_post = not blocking and ((status == "pending_approval" and approver is not None) or status == "approved")
        cols = st.columns(4)
        if cols[0].button("Approve & Post" if status != "approved" else "Post", type="primary",
                          key=f"approve_post_{doc_id}", icon=":material/check_circle:", disabled=not can_post,
                          width="stretch",
                          help=None if can_post else "An invoice with an unresolved problem is never posted."):
            _approve_and_post(doc)
        with cols[1].popover("Correct Information", icon=":material/edit:", width="stretch",
                             disabled=status not in ("exception", "pending_approval")):
            _correct(doc)
        with cols[2].popover("Request Review", icon=":material/rate_review:", width="stretch",
                             disabled=status not in REVIEWABLE):
            _review(doc, first_problem)
        with cols[3].popover("Reject Invoice", icon=":material/cancel:", width="stretch",
                             disabled=status == "approved"):
            _reject(doc)
        if status == "pending_approval":
            st.caption(ui.md(
                f"Approval by {_who(approver)}, posting by {_who(poster)}. Simulated sign-off: the workflow checks "
                "each person's authority, approval limit and segregation of duties."
                if approver else "No one in the approval matrix has the authority for this amount."))
        if doc["payment_hold"] and status in REVIEWABLE:
            st.caption(":material/money_off: " + _hold_note(doc))
    elif status in ("posted", "paid", "applied"):
        posted = entry(detail, "posted")
        st.success("Invoice successfully recorded." + (" Paid (simulated)." if status != "posted" else ""),
                   icon=":material/check_circle:")
        if posted:
            st.caption(ui.md(f"Journal entry {posted['je_id']} · {fmt.day(posted['entry_date'])} · posted by "
                             f"{ui.role_label(posted['posted_by_role'])} ({posted['posted_by_name']})"))
            journal_table(posted["lines"])
        cols = st.columns(4)
        if cols[0].button("View Accounting Records", key=f"view_acc_{doc_id}", icon=":material/account_balance:",
                          width="stretch"):
            nav.go("reports")
        if status == "posted":
            if doc["payment_hold"]:
                with cols[1].popover("Verify Bank Details", icon=":material/verified_user:", width="stretch"):
                    _verify_bank(doc)
            elif cols[1].button("Record Payment", key=f"pay_{doc_id}", icon=":material/payments:", width="stretch",
                                help="Simulated: records the payment and its entry; nothing reaches a bank."):
                _pay(doc)
            with cols[2].popover("Reverse Posting", icon=":material/undo:", width="stretch"):
                _reverse(doc)
            if doc["payment_hold"]:
                st.caption(":material/money_off: Payment is on hold until the bank details are confirmed with the "
                           "vendor.")
    else:
        reason = next((a["detail"].get("reason") for a in detail["audit"] if a["action"].startswith(("reject",
                                                                                                      "reverse"))), "")
        st.info(ui.md(f"**{ui.status_text(status)}.**" + (f" Reason: {reason}" if reason else "")),
                icon=":material/info:")


# ------------------------------------------------------------------------------------------- the whole view


def show(doc_id: str, *, key: str) -> None:
    loaded = load(doc_id)
    if loaded is None:
        ui.empty(f"No invoice {doc_id} in this session.")
        return
    doc, detail = loaded
    inv = detail["invoice"]
    head = st.columns([5, 2])
    vendor = detail["vendor"] or inv["vendor_name_printed"] or "Unidentified vendor"
    head[0].subheader(ui.md(f"{inv['invoice_number'] or doc_id} · {vendor}"), anchor=False)
    head[0].caption(ui.md(f"{fmt.usd_cents(inv['total_cents'])} · {inv['filename']}"))
    with head[1]:
        ui.status_badge(inv["status"])
        if doc["payment_hold"]:
            st.badge("Payment on hold", icon=":material/money_off:", color="orange")
    ui.stepper(inv["status"], payment_hold=doc["payment_hold"])
    decisions(doc, detail)
    left, right = st.columns([1, 1.15], gap="large")
    with left:
        st.markdown("**Original document**")
        with st.container(height=640, border=True, key=f"{key}_doc"):
            preview(detail)
    with right:
        st.markdown("**Extracted and classified**")
        extracted(detail)
        draft = entry(detail, "draft")
        if draft and inv["status"] in REVIEWABLE:
            with st.expander("Proposed journal entry", icon=":material/account_balance:"):
                journal_table(draft["lines"])
                st.caption("Posted only after approval.")
        with st.expander("Vendor details", icon=":material/storefront:"):
            vendor_card(doc)
        with st.expander("Approval history", icon=":material/history:"):
            history(detail)
    st.markdown("**Validation**")
    validation(detail)


def summary(doc_id: str) -> None:
    """A compact read-only view for the processing history: extracted values, problems and the posted entry."""
    loaded = load(doc_id)
    if loaded is None:
        return
    doc, detail = loaded
    extracted(detail)
    problems = [c for c in detail["controls"] if c["outcome"] in ("fail", "review")]
    if not detail["controls"]:
        st.caption("Not validated: the file could not be read, or it is not an invoice.")
    elif not problems:
        st.caption(":material/check_circle: Every check passed.")
    for c in problems:
        effect = ("blocks posting" if c["blocks_posting"] else "blocks payment" if c["blocks_payment"]
                  else "to review")
        st.markdown(ui.md(f":material/error: **{plain.check_title(c['control_id'], c['name'], ok=False, evidence=c['evidence'])}** "
                          f"({effect}): {c['explanation']}"))
    posted = entry(detail, "posted")
    if posted:
        st.caption(ui.md(f"Journal entry {posted['je_id']} · {fmt.day(posted['entry_date'])}"))
        journal_table(posted["lines"])
    elif doc["status"] in REVIEWABLE:
        st.caption("Not posted: nothing is in the accounting records for this invoice yet.")
