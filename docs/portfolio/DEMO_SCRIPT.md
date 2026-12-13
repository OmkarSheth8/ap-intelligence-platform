# Two-minute demo walkthrough

For a screen recording or a live demo. Open the app in a new tab, so the session is empty. No API key is needed:
the eight files in `data/samples/` replay recorded AI extractions.

| Time | Do | Say |
|---|---|---|
| 0:00–0:15 | Point at the Dashboard, all zeros, then **Upload Invoices** → upload `01_halvorsen_HAL-24871.pdf` → **Process Invoices**. | "An on-demand accounts payable tool. Every session starts with empty books." |
| 0:15–0:45 | **View Details**: the document, the extracted fields, category and treatment, then the checks. | "AI reads the printed facts, and every value is checked against the document. The coding comes from rules, and the checks are deterministic: vendor, duplicate, PO price, receipt." |
| 0:45–1:05 | **Approve & Post**, then the Dashboard and Accounting & Reports. | "The approver comes from the approval matrix and someone else posts; the workflow enforces both. A balanced entry, and the records reconcile." |
| 1:05–1:35 | Back on Upload Invoices, upload samples 4, 5 and 7 together. Open sample 4. | "The unit price is above the PO beyond tolerance. The page says what to do, and posting stays blocked." |
| 1:35–2:00 | Invoice Records → **View** on a batch. Then the round button → *Which invoices have problems?* → *approve the first invoice*. | "Each batch is kept for the session. The assistant reads and explains from the session's records; it refuses to approve, post or pay." |

**If there is time.** Sample 7: **Correct Information** with the PO from the list, then Approve & Post (the clerk who
corrected it cannot approve it). Sample 8: approved by the CFO, posted, and paid only after Treasury confirms the
bank change; the payment then appears in the cash flow statement.
