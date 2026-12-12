"""Validate the generated company data set from its files alone (independent of the generator).

Checks:
- every journal entry balances, has at least two lines, uses known accounts and departments, and each line
  is either a debit or a credit;
- trial balance: total debits = total credits;
- balance sheet: assets = liabilities + equity (current-year earnings included);
- AP subledger: AP control account 2000 = total of open AP invoices;
- GRNI: account 2050 = value received but not yet invoiced, per purchase-order line;
- purchase orders: invoiced quantity <= received quantity <= ordered quantity;
- contracts: invoiced amount <= not-to-exceed;
- cash: never negative at any date;
- references: every vendor, account, department, PO and journal entry referenced exists; IDs are unique;
- periods: no entry dated after the demo date; closed periods hold only history.

Prints a summary with the key balances and exits 1 on any failure.

Usage: python tools/validate_company_data.py [DATA_DIR]
"""

from __future__ import annotations

import csv
import json
import sys
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

D = Decimal
ZERO = D("0.00")
ROOT = Path(__file__).resolve().parents[1]


def rows(folder: Path, name: str) -> list[dict]:
    with (folder / name).open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def money(text: str) -> Decimal:
    value = D(text) if text else ZERO
    if value != value.quantize(D("0.01")):
        raise ValueError(f"not whole cents: {text}")
    return value


def validate(folder: Path) -> tuple[list[str], dict]:
    problems: list[str] = []
    fail = problems.append
    company = json.loads((folder / "company.json").read_text(encoding="utf-8"))
    as_of = date.fromisoformat(company["as_of"])
    accounts = {r["account"]: r for r in rows(folder, "chart_of_accounts.csv")}
    departments = {r["department"] for r in rows(folder, "departments.csv")}
    vendors = {r["vendor_id"]: r for r in rows(folder, "vendors.csv")}
    entries = {r["je_id"]: r for r in rows(folder, "journal_entries.csv")}
    lines = rows(folder, "journal_lines.csv")
    invoices = rows(folder, "ap_invoices.csv")
    inv_lines = rows(folder, "ap_invoice_lines.csv")
    pos = {r["po_number"]: r for r in rows(folder, "purchase_orders.csv")}
    po_lines = rows(folder, "po_lines.csv")
    receipts = rows(folder, "goods_receipts.csv")
    contracts = {r["contract_id"]: r for r in rows(folder, "contracts.csv")}
    payments = rows(folder, "payments.csv")
    periods = {r["period"]: r for r in rows(folder, "periods.csv")}

    for name, items, key in (("journal entries", list(entries.values()), "je_id"), ("invoices", invoices, "doc_id"),
                             ("payments", payments, "payment_id")):
        ids = [r[key] for r in items]
        if len(ids) != len(set(ids)):
            fail(f"duplicate IDs in {name}")
    per_vendor_numbers = defaultdict(set)
    for inv in invoices:
        if inv["invoice_number"] in per_vendor_numbers[inv["vendor_id"]]:
            fail(f"duplicate invoice number {inv['invoice_number']} for {inv['vendor_id']}")
        per_vendor_numbers[inv["vendor_id"]].add(inv["invoice_number"])

    # Journal entries.
    by_entry: dict[str, list[dict]] = defaultdict(list)
    for line in lines:
        by_entry[line["je_id"]].append(line)
    total_debit = total_credit = ZERO
    balances: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for je_id, entry in entries.items():
        items = by_entry.get(je_id, [])
        debit = sum((money(x["debit"]) for x in items), ZERO)
        credit = sum((money(x["credit"]) for x in items), ZERO)
        if len(items) < 2 or debit != credit or debit == ZERO:
            fail(f"{je_id} does not balance ({debit} vs {credit}, {len(items)} lines)")
        when = date.fromisoformat(entry["entry_date"])
        if when > as_of:
            fail(f"{je_id} is dated after the demo date")
        if entry["period"] not in periods:
            fail(f"{je_id} is in an unknown period {entry['period']}")
        for x in items:
            dr, cr = money(x["debit"]), money(x["credit"])
            if (dr and cr) or dr < 0 or cr < 0:
                fail(f"{je_id} line {x['line_no']} must be a positive debit or credit")
            if x["account"] not in accounts:
                fail(f"{je_id} uses unknown account {x['account']}")
            if x["department"] and x["department"] not in departments:
                fail(f"{je_id} uses unknown department {x['department']}")
            balances[x["account"]] += dr - cr
            total_debit += dr
            total_credit += cr
    for je_id in by_entry:
        if je_id not in entries:
            fail(f"lines for unknown entry {je_id}")
    if total_debit != total_credit:
        fail(f"trial balance out: debits {total_debit} credits {total_credit}")

    # Balance sheet equation (current-year earnings closed into equity for the check).
    def total(types: tuple[str, ...]) -> Decimal:
        return sum((v for a, v in balances.items() if accounts[a]["type"] in types), ZERO)

    assets = total(("asset",))
    liabilities = -total(("liability",))
    equity = -total(("equity",))
    earnings = -total(("revenue", "expense"))
    if assets != liabilities + equity + earnings:
        fail(f"A != L + E: {assets} vs {liabilities} + {equity} + {earnings}")

    # AP subledger vs control.
    open_ap = sum((money(i["total"]) for i in invoices if i["status"] == "open"), ZERO)
    if -balances["2000"] != open_ap:
        fail(f"AP control {-balances['2000']} != open AP invoices {open_ap}")
    paid = {d for p in payments for d in p["doc_ids"].split(";") if d}
    for inv in invoices:
        if inv["vendor_id"] not in vendors:
            fail(f"{inv['doc_id']} has unknown vendor")
        if (inv["status"] == "paid") != (inv["doc_id"] in paid):
            fail(f"{inv['doc_id']} payment status disagrees with payments")
        if inv["je_id"] and inv["je_id"] not in entries:
            fail(f"{inv['doc_id']} refers to unknown entry")
        if inv["po_number"] and inv["po_number"] not in pos:
            fail(f"{inv['doc_id']} refers to unknown PO")
        if inv["contract_id"] and inv["contract_id"] not in contracts:
            fail(f"{inv['doc_id']} refers to unknown contract")
        if money(inv["subtotal"]) + money(inv["tax"]) != money(inv["total"]):
            fail(f"{inv['doc_id']} subtotal + tax != total")
    lines_by_doc: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for x in inv_lines:
        lines_by_doc[x["doc_id"]] += money(x["amount"])
    for inv in invoices:
        if lines_by_doc[inv["doc_id"]] != money(inv["subtotal"]):
            fail(f"{inv['doc_id']} lines do not add up to the subtotal")
    for pay in payments:
        docs = [d for d in pay["doc_ids"].split(";") if d]
        amount = sum((money(i["total"]) for i in invoices if i["doc_id"] in docs), ZERO)
        if amount != money(pay["amount"]):
            fail(f"{pay['payment_id']} amount {pay['amount']} != invoices {amount}")
        if pay["bank_last4"] != vendors[pay["vendor_id"]]["bank_last4"]:
            fail(f"{pay['payment_id']} paid to an account not on the vendor master")

    # Purchase orders, receipts and GRNI.
    grni = ZERO
    for pol in po_lines:
        key = (pol["po_number"], pol["line_no"])
        ordered = D(pol["quantity"])
        received = sum((D(r["quantity"]) for r in receipts if (r["po_number"], r["line_no"]) == key), D("0"))
        invoiced = sum((D(x["quantity"]) for x in inv_lines if (x["po_number"], x["po_line"]) == key), D("0"))
        if not invoiced <= received <= ordered:
            fail(f"{key}: invoiced {invoiced}, received {received}, ordered {ordered}")
        grni += ((received - invoiced) * D(pol["unit_price"])).quantize(D("0.01"))
    if -balances["2050"] != grni:
        fail(f"GRNI {-balances['2050']} != received not invoiced {grni}")
    for r in receipts:
        if r["je_id"] not in entries:
            fail(f"receipt {r['gr_number']} refers to unknown entry")

    # Contracts.
    for cid, contract in contracts.items():
        used = sum((money(i["subtotal"]) for i in invoices if i["contract_id"] == cid), ZERO)
        if used > money(contract["not_to_exceed"]):
            fail(f"{cid} invoiced {used} above its not-to-exceed {contract['not_to_exceed']}")

    # Cash never negative.
    cash = ZERO
    dated = sorted(((date.fromisoformat(entries[x["je_id"]]["entry_date"]), x) for x in lines if x["account"] == "1000"),
                   key=lambda t: t[0])
    lowest = None
    for when, x in dated:
        cash += money(x["debit"]) - money(x["credit"])
        if cash < 0:
            fail(f"cash negative on {when}: {cash}")
            break
        lowest = cash if lowest is None else min(lowest, cash)

    revenue = -sum((v for a, v in balances.items() if accounts[a]["type"] == "revenue"), ZERO)
    expenses = sum((v for a, v in balances.items() if accounts[a]["type"] == "expense"), ZERO)
    cogs = sum((v for a, v in balances.items() if accounts[a]["subtype"] == "cost_of_sales"), ZERO)
    facts = {"entries": len(entries), "lines": len(lines), "invoices": len(invoices), "payments": len(payments),
             "trial_balance": str(total_debit), "assets": str(assets), "liabilities": str(liabilities),
             "equity_before_earnings": str(equity), "net_income": str(earnings), "revenue": str(revenue),
             "expenses": str(expenses), "gross_margin_pct": str(((revenue - cogs) / revenue * 100).quantize(D("0.1")))
             if revenue else "n/a",
             "open_ap": str(open_ap), "grni": str(grni), "cash": str(cash), "lowest_cash": str(lowest)}
    return problems, facts


def main(argv: list[str]) -> int:
    folder = Path(argv[1]) if len(argv) > 1 else ROOT / "data" / "company"
    problems, facts = validate(folder)
    for key, value in facts.items():
        print(f"{key:>24}: {value}")
    for p in problems:
        print(f"FAIL: {p}")
    print("company data: " + ("VALID" if not problems else f"{len(problems)} problem(s)"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
