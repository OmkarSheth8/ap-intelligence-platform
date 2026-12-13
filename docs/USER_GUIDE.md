# User guide

## Getting around

Five pages, in the sidebar. Below them: **Sample invoices** (download the eight samples), **Reset demo**, **About /
Source code** (a two-minute guide and the source link), the AI status (live or offline) and the synthetic-data
notice. Figures are as of December 15, 2026.

| Page | What it is for |
|---|---|
| Dashboard | Invoices processed, awaiting review, flagged, outstanding payables; recent invoices; expenses by category; payables by age |
| Process Invoices | Upload PDF, Word or Excel invoices, or try a sample; see the original document beside what was extracted and classified, the validation in plain English, and the decision: Approve & Post, Correct Information, Request Review, Reject Invoice |
| Invoice Records | Every invoice in the books, with search and filters (awaiting review, exceptions, posted, paid, rejected; vendor; category). Selecting one shows the same view as Process Invoices, its approval history and its vendor, and the actions its status allows: approve and post, record a payment, confirm a bank-detail change, reverse a posting |
| Accounting & Reports | "Accounting records reconciled" (details in an expander), then journal entries, general ledger and trial balance, AP subledger, balance sheet, income statement and AP aging, each with a CSV download |
| AI Assistant | Questions about invoices, discrepancies, amounts owed and policy, answered from the records with sources. Read-only |

## Who approves

There is no login. Each action is taken by the simulated person whose role may take it, and the page names them:
the AP Clerk processes, corrects, requests reviews and rejects; the approver comes from the approval matrix by
amount and purchase type (AP Manager, Department Head, Controller or CFO); posting is done by someone else with
posting rights; Treasury confirms bank-detail changes and records payments; the Controller reverses postings. The
workflow checks every role's permission, approval limit and segregation of duties underneath (the person who
corrected an invoice never approves it) and shows any refusal as it is.

## Two-minute demo

1. **Dashboard → Try Sample Invoices.** A valid invoice is read and validated: document on the left, extracted
   fields, expense category and GL account on the right, then the checks ("Vendor verified", "No duplicate invoice
   found").
2. **Approve & Post.** "Invoice successfully recorded." and the journal entry (Account, Debit, Credit).
3. **View Accounting Records.** The entry is in the books, and the records still reconcile.
4. **Process Invoices → Try a problem invoice.** The unit price is above the purchase order: the page shows the
   expected and invoiced figures, the $450.00 variance and the recommended action, and Approve & Post stays off.

More to try: **All 8 samples**, then sample 7 (PO number missing): **Correct Information** with the PO from the
list, and it moves to approval; sample 3: **Reject Invoice** as a duplicate; sample 8: approved by the CFO and
posted, but paid only after **Verify Bank Details** (Invoice Records). Then ask the assistant "Why is DOC-S-0005 on
hold?", and ask it to approve something: it refuses.

Control IDs, policy references, evidence and the audit trail are under **Technical details** on every invoice.
Measured evaluation results and test evidence are in the repository ([EVALUATION.md](EVALUATION.md),
[../TEST_RESULTS.md](../TEST_RESULTS.md)).

## Uploading your own invoices

Use synthetic or non-confidential documents only. Accepted: PDF with a text layer, Word (.docx) and Excel (.xlsx)
without macros, up to 5 MB and 10 pages each, 10 files at a time. An upload that is not in the recorded set needs
live AI; when live AI is off or a limit is reached, the page says so and nothing is registered.
