"""Plain-English wording for the pages: check titles, recommended actions, invoice filters and categories.

Control IDs, policy references and raw evidence are not shown on the pages, which speak in business terms. Nothing here decides anything: every outcome comes from the recorded control results.
"""

from __future__ import annotations

# control → (title when it passed, title when there is a problem)
CHECKS = {
    "CTL-01": ("Document readable and safe", "Document could not be read safely"),
    "CTL-02": ("Required information present", "Required information missing"),
    "CTL-03": ("Extracted data verified against the document", "Extracted data not fully verified"),
    "CTL-04": ("Vendor verified", "Vendor not recognized"),
    "CTL-05": ("Bank details match vendor records", "Bank details differ from vendor records"),
    "CTL-06": ("No duplicate found in this session", "Possible duplicate invoice"),
    "CTL-07": ("Amounts add up", "Amounts do not add up"),
    "CTL-08": ("Sales tax correct", "Sales tax incorrect"),
    "CTL-09": ("Purchase order valid", "Purchase order problem"),
    "CTL-10": ("Prices and quantities match the PO", "Price or quantity differs from the PO"),
    "CTL-11": ("Goods received", "Goods not fully received"),
    "CTL-12": ("Within the PO or contract budget", "Exceeds the remaining PO or contract balance"),
    "CTL-13": ("Purchase without PO permitted", "Purchase without PO not permitted"),
    "CTL-14": ("Approver identified", "No approver identified"),
    "CTL-15": ("Accounting period open", "Accounting period closed"),
    "CTL-16": ("Expense coding confirmed", "Expense coding needs confirmation"),
    "CTL-17": ("No suspicious content", "Unusual content to review"),
    "CTL-18": ("Currency supported", "Currency not supported"),
    "CTL-19": ("Payment terms match the vendor's terms", "Payment terms differ from the vendor's terms"),
}

NEXT_STEP = {"reject_duplicate": "Reject it as a duplicate.", "manual_review": "Review the document by hand.",
             "hold_suspicious_content": "Review the unusual content before anything else.",
             "hold_vendor": "Onboard the vendor first, or reject the invoice.",
             "reject_request_correction": "Reject it and ask the vendor for a corrected invoice.",
             "hold_currency": "Only US-dollar invoices are processed.",
             "hold_until_corrected": "Add the missing reference with Correct Information.",
             "hold_purchase_order": "Resolve the purchase order with Purchasing.",
             "hold_match_exception": "Resolve the difference with Purchasing.",
             "hold_balance_exceeded": "Increase the PO or contract, or reject the invoice.",
             "hold_needs_po_or_contract": "Obtain a PO or contract for this purchase.",
             "confirm_coding": "Confirm the account with Correct Information.",
             "hold_period": "Post in an open period.", "hold": "Resolve the problems listed."}

FIELDS = {"po_number": "Purchase order number", "contract_id": "Contract or engagement", "department": "Department",
          "vendor_id": "Vendor (among close matches)", "account": "GL account and department"}

FILTERS = {"All invoices": None, "Awaiting review": ("pending_approval", "approved"),
           "Exceptions": ("exception", "extraction_failed"), "Posted": ("posted",), "Paid": ("paid", "applied"),
           "Rejected": ("rejected", "duplicate")}


# A reference the session's reference data does not contain is missing information, not a confirmed error.
NOT_FOUND = {"CTL-04": "Vendor not found in the reference data",
             "CTL-09": "Purchase order not found in the reference data"}


# Problems whose recorded evidence names a more precise cause (control, evidence source) than the generic title.
BY_SOURCE = {("CTL-04", "session registration"): "Vendor registered in this session (not independently verified)",
             ("CTL-05", "session registration"): "Bank details not yet verified for a new vendor",
             ("CTL-06", "invoice register (printed vendor name)"): "Possible duplicate (vendor not yet identified)"}


def check_title(control_id: str, name: str, ok: bool, *, evidence: dict | None = None) -> str:
    good, bad = CHECKS.get(control_id, (name, name))
    if not ok and control_id in NOT_FOUND and _not_found(control_id, evidence or {}):
        return NOT_FOUND[control_id]
    if not ok and (control_id, (evidence or {}).get("source")) in BY_SOURCE:
        return BY_SOURCE[(control_id, evidence["source"])]
    return good if ok else bad


def _not_found(control_id: str, evidence: dict) -> bool:
    if control_id == "CTL-04":
        return evidence.get("expected") == "a vendor in the master"
    return evidence.get("actual") == "not found"


def category(account: str | None, name: str | None, *, grni: str) -> str:
    """The expense category of an invoice: the GL account it is coded to. Received inventory is coded to the
    goods-received clearing account, which is an inventory purchase in business terms."""
    if not account:
        return "Not yet classified"
    return "Inventory purchases" if account == grni else (name or account)


def next_action(status: str, *, payment_hold: bool) -> str:
    """The plain next step for a row of the records table."""
    return {"exception": "Resolve", "extraction_failed": "Resolve", "pending_approval": "Approve",
            "approved": "Post", "posted": "Verify bank details" if payment_hold else "Pay"}.get(status, "View")
