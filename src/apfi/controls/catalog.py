"""The controls catalog and the shape of every control result.

Each control is deterministic. Its result says what was expected and what was found (evidence), why the
outcome follows, how it is resolved, and whether it blocks posting, payment, both or neither. The AI never
produces or overrides a result; it may only explain one.
"""

from __future__ import annotations

from dataclasses import dataclass, field

OUTCOMES = ("pass", "fail", "review", "not_applicable")
SEVERITIES = ("info", "low", "medium", "high", "critical")
# What a failure stops: posting (and therefore payment), payment only, nothing (review) or approval routing.
EFFECTS = ("posting", "payment", "posting_and_payment", "review", "routing", "none")


@dataclass(frozen=True)
class ControlSpec:
    control_id: str
    name: str
    description: str
    effect: str
    policy_ref: str
    route: str               # who resolves a failure: ap_clerk, ap_manager, purchasing, vendor_onboarding, ...
    severity: str            # severity of a failure


CATALOG: dict[str, ControlSpec] = {c.control_id: c for c in (
    ControlSpec("CTL-01", "Document validity",
                "The file is readable, has a text layer, is not encrypted or active content, and is a bill "
                "(an invoice or credit note, not a statement, quote or reminder).",
                "posting", "POL-AP 4.4", "ap_clerk", "high"),
    ControlSpec("CTL-02", "Required information",
                "Vendor name, document number, date, total and bill-to company are printed; a PO number when the "
                "purchase requires one; a credit note names its original invoice.",
                "posting", "POL-AP 4.1", "ap_clerk", "high"),
    ControlSpec("CTL-03", "Extraction reliability",
                "Every key value read from the document is verified against its text layer. LOW confidence never "
                "posts.", "posting", "POL-AI 3.1", "ap_clerk", "high"),
    ControlSpec("CTL-04", "Vendor identified and active",
                "The vendor is in the vendor master, identified unambiguously, and active.",
                "posting_and_payment", "POL-AP 9.1", "vendor_onboarding", "critical"),
    ControlSpec("CTL-05", "Payment details match the vendor master",
                "Bank details and remit-to address agree with the master; any change request is verified by "
                "Treasury before payment.", "payment", "POL-VND 4", "treasury", "critical"),
    ControlSpec("CTL-06", "Duplicate invoice",
                "The invoice has not already been submitted for this vendor.", "posting", "POL-AP 8",
                "ap_manager", "critical"),
    ControlSpec("CTL-07", "Arithmetic",
                "Line extensions, subtotal, discount, charges and total reconcile as printed.", "posting",
                "POL-AP 4.3", "ap_clerk", "high"),
    ControlSpec("CTL-08", "Sales and use tax",
                "Tax charged at the jurisdiction rate on the taxable amount; use tax accrued when taxable goods "
                "are billed without tax.", "posting", "POL-TAX 3", "ap_clerk", "high"),
    ControlSpec("CTL-09", "Purchase order valid",
                "The PO exists, is open and was issued to the same vendor.", "posting", "POL-AP 5.2",
                "purchasing", "high"),
    ControlSpec("CTL-10", "Price and quantity match the PO",
                "Billed items are on the PO; unit prices within tolerance; quantities within the order; freight "
                "only as the PO allows.", "posting", "POL-AP 7.1", "purchasing", "high"),
    ControlSpec("CTL-11", "Goods received (three-way match)",
                "Billed quantities do not exceed what was received and not yet invoiced.", "posting",
                "POL-AP 7.1", "purchasing", "high"),
    ControlSpec("CTL-12", "Remaining PO or contract balance",
                "The PO, contract or engagement has enough remaining balance and covers the billing period.",
                "posting", "POL-AP 7.3", "purchasing", "high"),
    ControlSpec("CTL-13", "Non-PO purchase permitted",
                "A purchase without a PO is below the threshold, under an active contract or engagement, or in "
                "an exempt category.", "posting", "POL-AP 6.1", "purchasing", "high"),
    ControlSpec("CTL-14", "Approval routing",
                "The approver required by the approval matrix for this amount and purchase type.", "routing",
                "POL-APM", "ap_manager", "info"),
    ControlSpec("CTL-15", "Accounting period",
                "The invoice is posted in an open period; a closed period moves it to the first day of the "
                "earliest open period.", "posting", "POL-CLOSE 1.3", "controller", "medium"),
    ControlSpec("CTL-16", "Coding",
                "Every amount has an account and department from the coding rules; a suggested coding is "
                "confirmed by a person.", "posting", "POL-COD 1", "ap_clerk", "medium"),
    ControlSpec("CTL-17", "Suspicious indicators",
                "Hidden text, instructions addressed to an AI or the AP process, hidden or tracked content, "
                "urgency or payment-change language, impossible dates.", "posting", "POL-VND 4.4", "ap_manager",
                "high"),
    ControlSpec("CTL-18", "Currency",
                "The invoice is in the company's currency.", "posting", "POL-AP 4.5", "treasury", "high"),
    ControlSpec("CTL-19", "Payment terms",
                "Printed terms agree with the vendor master (informational).", "none", "POL-VND 1.1", "ap_clerk",
                "low"),
)}


@dataclass(frozen=True)
class ControlResult:
    control_id: str
    name: str
    outcome: str                          # pass | fail | review | not_applicable
    severity: str
    explanation: str
    resolution: str
    blocks_posting: bool
    blocks_payment: bool
    route: str | None
    policy_ref: str
    evidence: dict = field(default_factory=dict)   # expected / actual / source, plus anything specific

    @property
    def blocking(self) -> bool:
        return self.blocks_posting or self.blocks_payment

    def as_dict(self) -> dict:
        return {"control_id": self.control_id, "name": self.name, "outcome": self.outcome,
                "severity": self.severity, "explanation": self.explanation, "resolution": self.resolution,
                "blocks_posting": self.blocks_posting, "blocks_payment": self.blocks_payment, "route": self.route,
                "policy_ref": self.policy_ref, "evidence": self.evidence}


def result(control_id: str, outcome: str, explanation: str, *, resolution: str = "", evidence: dict | None = None,
           severity: str | None = None, route: str | None = None, blocks: bool | None = None) -> ControlResult:
    """Build a result from the catalog. A ``fail`` blocks what the control's effect says (unless ``blocks`` is
    False); ``review`` and ``pass`` never block, except a ``review`` with ``blocks=True``."""
    spec = CATALOG[control_id]
    if outcome not in OUTCOMES:
        raise ValueError(f"unknown outcome {outcome!r}")
    blocking = (outcome == "fail") if blocks is None else (blocks and outcome in ("fail", "review"))
    posting = blocking and spec.effect in ("posting", "posting_and_payment")
    payment = blocking and spec.effect in ("payment", "posting_and_payment")
    if severity is None:
        severity = spec.severity if outcome == "fail" else ("medium" if outcome == "review" else "info")
    return ControlResult(control_id, spec.name, outcome, severity, explanation, resolution, posting, payment,
                         (route or spec.route) if outcome in ("fail", "review") or spec.effect == "routing" else None,
                         spec.policy_ref, evidence or {})
