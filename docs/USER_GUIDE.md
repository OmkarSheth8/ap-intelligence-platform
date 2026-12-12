# User guide

## Getting around

The sidebar shows the product, the fictional company, **Acting as** (the simulated persona whose permissions
apply), the AI status (live or offline, with what is left in your session), **Reset demo**, and how long your
private session is kept. Every page shows the synthetic-data notice and the as-of date (December 15, 2026).

| Page | What it is for |
|---|---|
| Dashboard | Open AP, amounts due soon, documents by status, your persona's work queue, aging, reconciliations |
| Invoice Processing | Process the sample invoices (free) or upload your own synthetic PDF, Word or Excel invoices; see each document's stage, controls, extracted data, accounting, preview and audit trail |
| Exception Management | Documents on posting hold: what failed, why, and how to fix it; corrections with a reason, revalidation, rejection (including as a duplicate) |
| Approval Center | The approval matrix; approve or reject as the required persona; post approved invoices |
| Vendor Management | Treasury's verification queue for bank-detail changes; the vendor master with each vendor's invoices and balance |
| Accounting | Journal entries, general-ledger drill-down, trial balance, simulated payments, reversals, periods |
| Financial Statements | Balance sheet, income statement, AP aging, liabilities, vendor and department analysis, reconciliations |
| AI Financial Assistant | Questions about invoices, holds, entries, reports and policies, answered with sources |
| Audit & Controls | The control catalog, results by document, holds register, audit trail |
| Evaluation & Performance | Measured evaluation results, recorded extraction performance, this session's AI usage |
| About & Demo Guide | What the platform is, the guided walkthrough, data and AI disclosures, limitations |

## Guided demo (about 10 minutes)

1. **AP Clerk → Invoice Processing.** Process the eight samples. Open a few: each shows its stage, the controls
   and the evidence behind them.
2. **AP Clerk → Exception Management.** Open sample 7 (PO number missing). Choose the PO from the list of open POs,
   give a reason and revalidate: the three-way match passes and it moves to approval. Reject sample 3 as a
   duplicate of the paid invoice.
3. **AP Manager, Department Head, CFO → Approval Center.** Switch persona in the sidebar. Each invoice shows its
   required approver; sample 8 ($36,000 software) needs the CFO. The clerk who corrected sample 7 cannot approve it.
4. **Controller → Approval Center.** Post the approved invoices: GRNI for received inventory, Prepaid Software for
   the annual subscription, Legal Fees for outside counsel.
5. **Treasury → Vendor Management.** Sample 8 changed its bank details, so it is on payment hold although it posted.
   Record the (simulated) call-back verification to release the hold.
6. **Treasury → Accounting.** Run a simulated payment. As Controller, reverse an entry: corrections are always new
   reversing entries.
7. **Financial Statements.** The statements and aging reflect every posting; the four reconciliations hold.
8. **AI Financial Assistant.** Ask "Why is DOC-S-0005 on hold?" or "Which invoices are on payment hold?". Then ask
   it to approve or pay something: it refuses.

## Uploading your own invoices

Use synthetic or non-confidential documents only. Accepted: PDF with a text layer, Word (.docx) and Excel (.xlsx)
without macros, up to 5 MB and 10 pages each, 10 files at a time. An upload that is not in the recorded set needs
live AI; when live AI is off or a limit is reached, the page says so and nothing is registered.
