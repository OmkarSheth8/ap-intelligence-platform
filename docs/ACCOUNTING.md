# Accounting

All amounts are `Decimal` in Python and integer cents in the database; rounding is explicit. The chart of accounts
has 44 accounts; departments (9) and cost centers are entry dimensions on expense lines.

## Entries the engine proposes

| Situation | Entry | Policy |
|---|---|---|
| Goods received on a PO (at receipt) | Dr Inventory or the PO line's account / Cr 2050 Goods Received Not Invoiced | POL-AP 11.4 |
| Vendor invoice for received PO goods | Dr 2050 GRNI at the PO price; Dr 5100 Purchase Price Variance for a variance within tolerance / Cr 2000 Accounts Payable | POL-AP 7.1, 11.4 |
| Freight allowed by the PO's terms | Dr 5200 Freight-In | POL-AP 7.1 |
| Non-PO expense | Dr the vendor's default (or contract) expense account and department / Cr 2000 | POL-AP 11.1, POL-COD |
| Equipment of $5,000.00 or more per unit | Dr 1500 Machinery & Lab Equipment or 1510 Computer Equipment / Cr 2000 | POL-AP 11.2 |
| Service or subscription of $10,000.00 or more covering future months | Dr 1310 Prepaid Software or 1300 Prepaid Expenses / Cr 2000 | POL-AP 11.3 |
| Vendor-charged sales tax | Included in the cost of the taxed lines | POL-TAX 3 |
| Taxable goods billed without tax | Dr the goods' account / Cr 2210 Use Tax Payable (at the jurisdiction rate) | POL-TAX 4 |
| Credit note | Dr 2000 Accounts Payable / Cr the account originally charged (credited tax follows the lines) | POL-AP 13.1 |
| Payment (simulated) | Dr 2000 Accounts Payable / Cr 1000 Cash - Operating | POL-AP 14 |
| Correction of a posted entry | A reversing entry (and, where needed, a new entry); nothing posted is ever edited | POL-AP 11.6 |

Price tolerance (POL-AP 7.1): the billed unit price may exceed the PO price by at most 2% per unit **and** the total
variance on the invoice may not exceed $50.00. Both thresholds and the freight allowance ($150.00) are in
`config/policy.yaml` with their policy references.

## Periods

The fiscal year is calendar 2026. As of the demo date (December 15, 2026) January–October are closed and
November–December are open. An invoice is posted in the period of its invoice date if that period is open;
otherwise on the first day of the earliest open period (POL-CLOSE 1.3, CTL-15). The Controller can close and
reopen periods; every change is a recorded period event.

## Invariants enforced by the database

| Invariant | Enforcement |
|---|---|
| Every posted entry balances (debits = credits) and has at least two lines | Trigger on posting |
| Nothing posts into a closed period, and an entry's date lies inside its period | Triggers |
| Posted entries and their lines are never changed or deleted | Triggers |
| One posted entry per document; one reversal per entry | Unique indexes |
| An invoice is posted only when approved and free of posting holds | Trigger on the status change |
| An invoice is approved only with a recorded approval by a role with the authority and limit, never by the person who corrected it | Triggers on approvals |
| A payment is made only for posted invoices without any active hold, in full, to the vendor's bank account on file | Triggers on payment allocations |
| Status changes follow the transition table | Trigger |
| The audit log, approvals, corrections, control results, extractions, vendor changes, period events and LLM calls are append-only; personas and the approval matrix never change; master data is never deleted | Triggers |
| A hold can only be released, never edited or deleted; only Treasury releases a payment hold; one active hold per document, kind and control | Triggers, partial unique index |
| A vendor's bank details or status change only together with a recorded vendor change | Trigger |

These are tested directly with SQL in `tests/unit/test_ledger_invariants.py`, and `tools/mutation_check.py`
confirms each one is caught when disabled.

## Reconciliations (shown live on the Financial Statements and Dashboard pages)

| Reconciliation | Ledger | Subledger |
|---|---|---|
| Trial balance | Total debits | Total credits |
| Accounts payable | 2000 Accounts Payable balance | Open invoices less open credits (AP subledger) |
| GRNI | 2050 GRNI balance | Goods received and not yet invoiced, at PO price |
| Balance sheet | Assets | Liabilities + equity, including current-year earnings |

The seeded history, the processing of every sample and fixture, and the scripted demo flow (correct, reject,
approve, post, release a payment hold, pay, reverse) all keep the four reconciliations in balance; this is
asserted by the integration tests and measured by the evaluation.

## Reports and drill-down

Balance sheet, income statement (revenue, cost of sales, gross profit, operating expenses, operating income,
other), trial balance, AP aging (current, 1–30, 31–60, 61–90, over 90 days), AP pipeline (pending, approved,
posted, paid, rejected kept distinct), vendor and department analysis. Every account balance opens to its posted
journal lines, and every line names its entry and source document.
