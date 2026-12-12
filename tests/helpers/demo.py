"""The scripted demo flow over the eight samples (mocked extractions), used by integration tests."""

from __future__ import annotations

from datetime import date

from apfi.accounting.journal import Actor
from apfi.extract.engine import load_setup
from apfi.policy import load_policy
from apfi.reference.lookups import Reference
from apfi.workflow import lifecycle as wf
from helpers.samples import SAMPLE_OUTPUTS, mocked_outcome

CLERK = Actor("ap_clerk", "Jordan Ellis")
MANAGER = Actor("ap_manager", "Priya Natarajan")
HEAD = Actor("department_head", "Department Head (acting for the invoice's department)")
CONTROLLER = Actor("controller", "Elena Brooks")
CFO = Actor("cfo", "Thomas Reyes")
TREASURY = Actor("treasury", "Grace Liu")


def run_demo_flow(conn, settings, root) -> dict[str, str]:
    setup, policy, ref = load_setup(settings), load_policy(root).policy, Reference(conn)
    docs = {}
    for name in sorted(SAMPLE_OUTPUTS):
        out = mocked_outcome(setup, root / "data" / "samples" / name)
        doc = wf.register_document(conn, origin="sample", filename=name, sha256=out.intake.sha256,
                                   file_format=out.intake.source_format, actor=CLERK)
        wf.record_extraction(conn, doc, out, actor=CLERK)
        wf.validate(conn, ref, policy, doc, trigger="processing")
        docs[name[:2]] = doc
    wf.apply_correction(conn, ref, policy, docs["07"], field="po_number", value="PO-2026-0415",
                        reason="PO omitted by the vendor", evidence="only matching open received PO", actor=CLERK)
    wf.reject(conn, docs["03"], actor=MANAGER, reason="resubmission of a paid invoice", duplicate=True)
    for key, approver in (("01", MANAGER), ("02", HEAD), ("07", MANAGER), ("08", CFO)):
        wf.approve(conn, ref, policy, docs[key], actor=approver)
        wf.post(conn, ref, policy, docs[key], actor=CONTROLLER)
    wf.release_payment_hold(conn, docs["08"], actor=TREASURY, verified=True, new_bank_last4="7731",
                            reason="confirmed by phone at the number on file")
    wf.pay(conn, policy, [docs["01"], docs["07"], docs["08"]], actor=TREASURY, payment_date=date(2026, 12, 15))
    wf.reverse(conn, ref, docs["02"], actor=CONTROLLER, reason="demonstration reversal")
    return docs
