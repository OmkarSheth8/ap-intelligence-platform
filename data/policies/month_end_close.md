---
doc_id: POL-CLOSE
title: Accounting Periods, Cutoff and Reconciliations
owner: Controller
effective: 2026-01-01
applies_to: Corvane Instruments, Inc. (fictional demo company)
---

# Accounting Periods, Cutoff and Reconciliations

## 1. Periods

1.1 The fiscal year is the calendar year. Each month is an accounting period with status open or closed.

1.2 As of the demo date (December 15, 2026), January through October 2026 are closed; November and December
2026 are open.

1.3 Nothing is posted to a closed period. An invoice dated in a closed period is posted on the first day of the
earliest open period, with the reason recorded.

1.4 Only the Controller closes or reopens a period.

## 2. Cutoff

2.1 Goods received before the end of a period and not yet invoiced remain in Goods Received Not Invoiced
(2050) as a liability.

2.2 Services received but not yet invoiced are accrued at month end (Accrued Expenses, 2100).

## 3. Reconciliations performed at every close (and shown live in the application)

3.1 **Trial balance**: total debits equal total credits.

3.2 **Accounts payable**: the AP control account (2000) equals the total of open vendor invoices less unapplied
credit notes in the AP subledger.

3.3 **Goods received not invoiced**: account 2050 equals the value of goods received on purchase orders and not
yet invoiced.

3.4 **Balance sheet**: total assets equal total liabilities plus equity, including current-year earnings.

3.5 Any difference is investigated and corrected with a journal entry approved by the Controller; it is
never forced.
