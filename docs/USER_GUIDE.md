# User guide

AP Intelligence is an on-demand tool: upload invoices, review what was read, post the ones that pass, and read the
accounting records they produce. Everything you do lives in your browser session only.

## The four pages

| Page | What it is for |
|---|---|
| Dashboard | The session's financial overview, also before anything is uploaded (then every figure is zero): accounts payable, trial balance status, invoices processed and the total posted; the latest journal entries; the accounts payable subledger against the general ledger; and summaries of the balance sheet, income statement and AP aging. The **Upload Invoices** button opens the upload page |
| Upload Invoices | Upload one or more invoices (PDF, Word or Excel), then **Process Invoices**. The results appear below: invoices processed, total extracted amount, valid and flagged, and one row per invoice with **View Details** |
| Invoice Records | One row per processed batch: date and time, number of invoices, total amount, **View**. View opens the batch in place: each invoice's vendor, number, amount, category, validation, status, posting, discrepancies and journal entry |
| Accounting & Reports | Journal entries, accounts payable, general ledger, balance sheet, income statement, cash flow statement and AP aging, generated only from the invoices you posted in this session |

The round button at the bottom right opens the **AP Assistant** on all four pages. It answers questions about the
invoices, discrepancies and records of your session. It is read-only: it never approves, posts or pays.

## Reviewing an invoice

**View Details** shows the original document beside the extracted information, the expense category and the
accounting treatment, and any discrepancy in plain English with what to do about it. The actions the invoice's
status allows are below: **Approve & Post**, **Correct Information**, **Request Review**, **Reject Invoice**, and
after posting, recording a payment, confirming a bank-detail change, or reversing the posting.

When the vendor is not in the vendor records, **Review and Register Vendor** opens a short form: the legal name as
printed, a default GL account (the AI can recommend one, which you can change), the department, payment terms and a
reason. The AP Clerk requests it and the Controller approves it. The vendor is registered for your session only and
marked not independently verified: its invoices can be approved and posted, but they are not paid until Treasury
confirms its bank details with the vendor.

There is no login. Each action is taken by the simulated person whose role may take it, and the page names them.
The workflow checks every role's permission, approval limit and segregation of duties (the person who corrected an
invoice never approves it), and shows any refusal as it is.

## Your session

A new session starts empty: no invoices, batches, payables, journal entries or balances, and an empty assistant
conversation. Your data stays while you move between pages or the page reruns. A new tab, a reloaded tab or another
visitor starts a separate, empty session. Nothing is stored permanently; an idle session's files are deleted by a
sweep after 120 minutes, not at the moment a tab closes.

Reports are generated for the session only, from posted invoices. An unpaid invoice creates no cash flow, and an
invoice that is processed but not posted changes no balance.

## Which files can be read

Live AI extraction is off in the public demo. Only documents with a recorded extraction can be read: the eight
demonstration invoices in the repository's `data/samples/` folder. Any other file is listed as not processed, with
"Live invoice extraction is currently unavailable." and the reason, and nothing is registered for it. A file that
cannot be read for its own sake (encrypted, scanned without text, active content) is reported as a document
problem instead. When the application runs with live AI enabled, any supported invoice is read by the AI.

Use synthetic or non-confidential documents only. Accepted: PDF with a text layer, Word (.docx) and Excel (.xlsx)
without macros, up to 5 MB and 10 pages each, 10 files per batch and 30 per session.

## Things to try

Upload `01_halvorsen_HAL-24871.pdf`, open **View Details**, then **Approve & Post**, and open Accounting & Reports.
Then upload the other samples together: sample 4 is above its purchase-order price and cannot be posted; sample 5
comes from a vendor that is not in the reference data; sample 7 lacks its PO number (**Correct Information**);
sample 8 is approved by the CFO and paid only after the bank-detail change is confirmed. Upload sample 1 a second
time and it is found as a duplicate. Ask the assistant "Which invoices have problems?", and ask it to approve
something: it refuses.
