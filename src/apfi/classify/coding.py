"""Deterministic coding: the journal entry an invoice or credit note would post (POL-COD, POL-AP 11, POL-TAX).

Order of authority for each amount: the PO line (through GRNI at the PO price), the contract or engagement, the
vendor's default account, then a keyword suggestion that a person must confirm (POL-COD 1.4). The AI never
codes anything here; an AI suggestion, when one exists, is recorded separately and also needs confirmation.

The proposal always balances: debits equal the invoice total (plus any use tax, which is credited to use tax
payable), and the accounts payable line is credited with the total. Balance-sheet lines carry no department.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from apfi.controls.checks import Analysis, money, unit_price_of
from apfi.dates import months_covered, period_bounds
from apfi.money import MoneyError, allocate_proportional, quantize_cents
from apfi.policy import Policy
from apfi.reference.lookups import Reference

ZERO = Decimal("0")


@dataclass(frozen=True)
class ProposedLine:
    account: str
    department: str | None
    debit: Decimal
    credit: Decimal
    memo: str
    source: str

    def as_dict(self) -> dict:
        return {"account": self.account, "department": self.department, "debit": str(self.debit),
                "credit": str(self.credit), "memo": self.memo, "source": self.source}


@dataclass(frozen=True)
class LineCoding:
    """The coding stored with an extracted line (invoice_lines)."""

    index: int
    account: str | None
    department: str | None
    po_number: str | None = None
    po_line: int | None = None


@dataclass
class CodingPlan:
    lines: list[ProposedLine] = field(default_factory=list)
    line_coding: list[LineCoding] = field(default_factory=list)
    treatments: list[str] = field(default_factory=list)
    suggestions: list[dict] = field(default_factory=list)
    needs_confirmation: bool = False
    problems: list[str] = field(default_factory=list)
    waits_for_po: bool = False      # a purchase that requires a PO is coded from its PO line, never before

    @property
    def total_debits(self) -> Decimal:
        return sum((ln.debit for ln in self.lines), ZERO)

    @property
    def total_credits(self) -> Decimal:
        return sum((ln.credit for ln in self.lines), ZERO)

    @property
    def balanced(self) -> bool:
        return bool(self.lines) and self.total_debits == self.total_credits


@dataclass
class _Item:
    """One debit before tax and deduction allocation."""

    account: str
    department: str | None
    amount: Decimal
    memo: str
    source: str
    taxable: bool
    tax_account: str | None = None            # where tax on this item goes (GRNI items: the goods' account)


def suggest_by_keywords(policy: Policy, texts: list[str]) -> list[dict]:
    blob = " ".join(texts).lower()
    found = []
    for s in policy.coding.keyword_suggestions:
        hits = [k for k in s.keywords if k.lower() in blob]
        if hits:
            found.append({"account": s.account, "department": s.department, "source": "keyword",
                          "rationale": f"the description mentions {', '.join(repr(h) for h in hits)} "
                                       f"({policy.coding.ref})", "score": len(hits)})
    return sorted(found, key=lambda s: -s["score"])


def code_document(ref: Reference, policy: Policy, a: Analysis, confirmed: dict | None = None) -> CodingPlan | None:
    """The proposed journal entry for a bill, or None for anything that is not one."""
    if a.facts is None or not a.is_bill:
        return None
    plan = CodingPlan()
    f = a.facts
    if f.total is None:
        plan.problems.append("the total is not established")
        return plan
    accounts = ref.accounts()
    acct = policy.accounting.accounts
    confirmed = confirmed or {}

    def bs(account: str) -> bool:
        row = accounts.get(account)
        return row is not None and row["type"] in ("asset", "liability", "equity")

    def dept_for(account: str, department: str | None) -> str | None:
        return None if bs(account) else department

    if f.doc_type == "credit_note":
        return _code_credit(ref, policy, a, plan, bs, dept_for)

    # The account for amounts that no PO line covers.
    if confirmed.get("account"):
        base, base_dept, base_source = confirmed["account"], confirmed.get("department") or a.department, "confirmed"
        plan.treatments.append(f"coding confirmed by a person: {base}")
    elif a.contract and a.vendor and a.contract.vendor_id == a.vendor.vendor_id:
        base, base_dept, base_source = a.contract.account, a.contract.department, f"contract {a.contract.contract_id}"
    elif a.vendor:
        base, base_dept, base_source = a.vendor.default_account, a.department, "vendor default"
    else:
        plan.suggestions = suggest_by_keywords(policy, [ln.description for ln in f.lines])
        if not plan.suggestions:
            plan.problems.append("no rule or suggestion codes this invoice")
            return plan
        top = plan.suggestions[0]
        base, base_dept, base_source = top["account"], top["department"] or a.department, "suggestion"
        plan.needs_confirmation = True
    if base not in accounts:
        plan.problems.append(f"account {base} is not in the chart of accounts")
        return plan

    po_ok = bool(a.po and a.vendor and a.po.vendor_id == a.vendor.vendor_id and a.po.status == "open")
    if f.doc_type == "invoice" and a.vendor and not po_ok and (
            a.vendor.po_required or a.vendor.category in policy.po.required_categories):
        # Coding guide 1.1 / POL-AP 5.1: inventory and equipment are coded from the PO line and clear GRNI, which
        # the receipt already credited. Coding them to the vendor's default account would count the goods twice.
        plan.waits_for_po = True
        plan.problems.append("a purchase that requires a PO is coded from its PO line; the coding waits for a valid "
                             "PO (coding guide 1.1, POL-AP 5.1)")
        return plan
    taxable_categories = set(policy.tax.taxable_line_categories)
    items: list[_Item] = []
    deductions = ZERO
    tax_lines = ZERO
    receipt_unaccrued = False
    for m in a.line_matches:
        ln = m.line
        if ln.amount is None:
            plan.problems.append(f"line {ln.index + 1} has no readable amount")
            plan.line_coding.append(LineCoding(ln.index, None, None))
            continue
        if m.kind == "freight":
            plan.line_coding.append(LineCoding(ln.index, acct.freight_in, a.po.department if po_ok else a.department))
            continue
        if m.kind == "tax":
            tax_lines += ln.amount
            plan.line_coding.append(LineCoding(ln.index, None, None))
            continue
        if m.kind == "deduction":
            deductions += -abs(ln.amount)
            plan.line_coding.append(LineCoding(ln.index, base, dept_for(base, base_dept)))
            continue
        taxable = ln.category in taxable_categories
        if m.kind == "goods" and m.po_line and po_ok and ln.quantity is not None:
            pl = m.po_line
            at_po_price = quantize_cents(ln.quantity * pl.unit_price)
            if pl.accrued:              # the receipt credited GRNI, so the invoice clears it (POL-AP 11.4)
                goods, goods_dept, tax_account = acct.grni, None, pl.account
            else:                       # no receipt accrual in this ledger: the goods are recorded on the invoice
                goods, goods_dept, tax_account = pl.account, dept_for(pl.account, a.po.department), None
                receipt_unaccrued = True
            items.append(_Item(goods, goods_dept, at_po_price, f"{pl.item_code} x {ln.quantity} at PO price",
                               f"PO {a.po.po_number} line {pl.line_no}", taxable, tax_account))
            variance = ln.amount - at_po_price
            if variance:
                target = acct.ppv if pl.account in acct.inventory else pl.account
                items.append(_Item(target, dept_for(target, a.po.department), variance,
                                   f"price variance {pl.item_code}", "match tolerance (POL-AP 7.1)", False))
            plan.line_coding.append(LineCoding(ln.index, goods, goods_dept, a.po.po_number, pl.line_no))
            continue
        account, department, source = base, base_dept, base_source
        price = unit_price_of(ln)
        if (ln.category == "equipment" and price is not None and price >= policy.accounting.capitalization_threshold
                and base_source != "confirmed"):
            account = acct.fixed_asset_computer if a.vendor and a.vendor.category == "it_services" \
                else acct.fixed_asset_equipment
            source = f"capitalized ({policy.accounting.capitalization_ref})"
            plan.treatments.append(f"line {ln.index + 1} capitalized to {account}: unit cost {money(price)} is at "
                                   f"least {money(policy.accounting.capitalization_threshold)}")
        items.append(_Item(account, dept_for(account, department), ln.amount, ln.description[:80], source, taxable))
        plan.line_coding.append(LineCoding(ln.index, account, dept_for(account, department)))

    if a.freight > 0:
        freight_dept = a.po.department if po_ok else a.department
        items.append(_Item(acct.freight_in, freight_dept, a.freight, "freight", "coding guide (inbound freight)", False))
    if f.discount:
        deductions += -abs(f.discount)
    if f.other_charges:
        items.append(_Item(base, dept_for(base, base_dept), f.other_charges, "other charges", base_source, False))
    if not items:
        plan.problems.append("no billed amount could be coded")
        return plan

    charged = f.tax if f.tax is not None else tax_lines
    _allocate(items, deductions, lambda i: i.amount > 0 and i.source != "match tolerance (POL-AP 7.1)", "discount",
              plan)
    if charged:
        _allocate_tax(items, charged, "sales tax charged by the vendor", plan, bs)

    # Prepaid (POL-AP 11.3): a service or subscription of at least the threshold covering future months.
    if f.service_period and a.posting and f.total >= policy.accounting.prepaid_threshold and not po_ok:
        start, end = f.service_period
        _, period_end = period_bounds(a.posting.period)
        if end > period_end:
            moved: dict[str, str] = {}
            for item in items:
                if accounts.get(item.account) and accounts[item.account]["type"] == "expense":
                    software = item.account in acct.software_expense or (
                        a.vendor is not None and a.vendor.category == "software")
                    moved[item.account] = acct.prepaid_software if software else acct.prepaid_general
                    item.account, item.department = moved[item.account], None
                    item.source = f"prepaid ({policy.accounting.prepaid_ref})"
            if moved:
                months = months_covered(start, end)
                plan.treatments.append(f"prepaid: the service runs {start.isoformat()} to {end.isoformat()} "
                                       f"({months} months), beyond {a.posting.period}, and is expensed monthly over "
                                       f"that period")
                plan.line_coding = [LineCoding(c.index, moved[c.account], None, c.po_number, c.po_line)
                                    if c.account in moved else c for c in plan.line_coding]

    use_tax = a.tax.get("use_tax", ZERO)
    # A favourable variance (billed below the PO price) is a credit, never a negative debit.
    debit_lines = [ProposedLine(i.account, i.department, i.amount, ZERO, i.memo, i.source) if i.amount > 0 else
                   ProposedLine(i.account, i.department, ZERO, -i.amount, i.memo, i.source) for i in items if i.amount]
    if use_tax:
        use_items = [_Item(i.tax_account or i.account, None if (i.tax_account or bs(i.account)) else i.department,
                           i.amount, i.memo, i.source, i.taxable) for i in items if i.taxable and i.amount > 0]
        if use_items:
            portions = allocate_proportional(use_tax, [i.amount for i in use_items])
            for item, portion in zip(use_items, portions):
                if portion:
                    debit_lines.append(ProposedLine(item.account, item.department, portion, ZERO,
                                                    f"use tax on {item.memo}", "use tax (POL-TAX 4.1)"))
            debit_lines.append(ProposedLine(acct.use_tax_payable, None, ZERO, use_tax,
                                            f"use tax accrued at {a.tax['home_rate']:.2%}", "use tax (POL-TAX 4.1)"))
            plan.treatments.append(f"use tax of {money(use_tax)} accrued on taxable goods billed without tax")
    debit_lines.append(ProposedLine(acct.ap, None, ZERO, f.total, f"invoice {f.invoice_number}", "accounts payable"))
    plan.lines = _merge(debit_lines)

    debited = sum((i.amount for i in items), ZERO)
    if debited != f.total:
        plan.problems.append(f"the coded amounts {money(debited)} do not add up to the total {money(f.total)} "
                             f"(difference {money(f.total - debited)})")
    if po_ok and receipt_unaccrued:
        plan.treatments.insert(0, f"goods received on PO {a.po.po_number} are recorded at the PO price in their PO "
                                  f"line's account: the receipt has no accrual in this ledger, so there is no goods "
                                  f"received not invoiced ({acct.grni}) balance to clear")
    elif po_ok:
        plan.treatments.insert(0, f"goods received on PO {a.po.po_number} clear goods received not invoiced "
                                  f"({acct.grni}) at the PO price (POL-AP 11.4)")
    elif base_source.startswith("contract"):
        plan.treatments.insert(0, f"coded to the account and department of {base_source}")
    elif base_source == "vendor default":
        plan.treatments.insert(0, f"vendor default account {base}; department {base_dept} ({a.department_basis})")
    elif base_source == "suggestion":
        plan.treatments.insert(0, f"suggested {base} from the description; a person must confirm it")
    return plan


def _allocate(items: list[_Item], amount: Decimal, eligible, label: str, plan: CodingPlan) -> None:
    if not amount:
        return
    targets = [i for i in items if eligible(i)]
    if not targets:
        plan.problems.append(f"the {label} of {money(amount)} has nothing to apply to")
        return
    try:
        portions = allocate_proportional(amount, [i.amount for i in targets])
    except MoneyError as exc:
        plan.problems.append(f"the {label} cannot be allocated: {exc}")
        return
    for item, portion in zip(targets, portions):
        item.amount += portion
    plan.treatments.append(f"{label} of {money(amount)} allocated across the lines in proportion to their amounts")


def _allocate_tax(items: list[_Item], tax: Decimal, label: str, plan: CodingPlan, bs) -> None:
    """Vendor-charged tax is part of the cost of what was taxed (POL-TAX 3.3): taxable items, or all items when
    none is marked taxable. Tax on goods received through GRNI goes to the goods' own account."""
    targets = [i for i in items if i.taxable and i.amount > 0] or [i for i in items if i.amount > 0]
    if not targets:
        plan.problems.append(f"the tax of {money(tax)} has nothing to apply to")
        return
    portions = allocate_proportional(tax, [i.amount for i in targets])
    for item, portion in zip(targets, portions):
        if item.tax_account:
            items.append(_Item(item.tax_account, None, portion, f"sales tax on {item.memo}", "tax (POL-TAX 3.3)",
                               False))
        else:
            item.amount += portion
    plan.treatments.append(f"{label} ({money(tax)}) coded with the items taxed (POL-TAX 3.3)")


def _code_credit(ref: Reference, policy: Policy, a: Analysis, plan: CodingPlan, bs, dept_for) -> CodingPlan:
    """POL-AP 13.1: debit accounts payable and credit the account originally charged."""
    f = a.facts
    acct = policy.accounting.accounts
    original_lines = []
    if a.original_doc_id:
        original_lines = ref.conn.execute("SELECT * FROM invoice_lines WHERE doc_id = ? ORDER BY line_no",
                                          (a.original_doc_id,)).fetchall()
    fallback = (a.vendor.default_account, a.department) if a.vendor else (None, None)
    credits: list[ProposedLine] = []
    for m in a.line_matches:
        ln = m.line
        if ln.amount is None or m.kind == "tax":
            plan.line_coding.append(LineCoding(ln.index, None, None))
            continue
        amount = abs(ln.amount)
        match = next((o for o in original_lines if ln.item_code and o["item_code"]
                      and o["item_code"].upper() == ln.item_code.upper()), None)
        if match is None and len(original_lines) == 1:
            match = original_lines[0]
        if match is not None and match["account"]:
            account, department = match["account"], match["department"]
            if account == acct.grni and match["po_number"]:
                # Goods returned after they were received: the receipt put them in the goods' account.
                po_line = ref.conn.execute("SELECT account FROM po_lines WHERE po_number = ? AND line_no = ?",
                                           (match["po_number"], match["po_line"])).fetchone()
                account = po_line["account"] if po_line else account
            source = f"original invoice {a.original_doc_id}"
        else:
            account, department = fallback
            source = "vendor default"
        if account is None:
            plan.problems.append(f"credit line {ln.index + 1} cannot be coded")
            continue
        credits.append(ProposedLine(account, dept_for(account, department), ZERO, amount, ln.description[:80], source))
        plan.line_coding.append(LineCoding(ln.index, account, dept_for(account, department)))
    credited = sum((c.credit for c in credits), ZERO)
    remainder = abs(f.total) - credited
    if remainder and credits:
        # Credited tax (or a credit printed only as a total) follows the credited lines in proportion.
        portions = allocate_proportional(remainder, [c.credit for c in credits])
        credits = [ProposedLine(c.account, c.department, ZERO, c.credit + p, c.memo, c.source)
                   for c, p in zip(credits, portions)]
        plan.treatments.append(f"{money(remainder)} credited with the lines in proportion (credited tax)")
    if not credits:
        plan.problems.append("no credited amount could be coded")
        return plan
    plan.lines = _merge([ProposedLine(acct.ap, None, abs(f.total), ZERO, f"credit note {f.invoice_number}",
                                      "accounts payable"), *credits])
    plan.treatments.insert(0, "credit note: debit accounts payable, credit the accounts originally charged "
                              "(POL-AP 13.1)")
    if sum((c.credit for c in credits), ZERO) != abs(f.total):
        plan.problems.append("the credited amounts do not add up to the credit total")
    return plan


def _merge(lines: list[ProposedLine]) -> list[ProposedLine]:
    """One line per account, department and side; amounts summed, memos joined."""
    merged: dict[tuple, ProposedLine] = {}
    for ln in lines:
        side = "D" if ln.debit else "C"
        key = (ln.account, ln.department, side)
        if key in merged:
            old = merged[key]
            memo = old.memo if ln.memo in old.memo else f"{old.memo}; {ln.memo}"
            source = old.source if ln.source in old.source else f"{old.source}; {ln.source}"
            merged[key] = ProposedLine(ln.account, ln.department, old.debit + ln.debit, old.credit + ln.credit,
                                       memo[:240], source[:240])
        else:
            merged[key] = ln
    out = [ln for ln in merged.values() if ln.debit or ln.credit]
    return sorted(out, key=lambda ln: (0 if ln.debit else 1, ln.account, ln.department or ""))
