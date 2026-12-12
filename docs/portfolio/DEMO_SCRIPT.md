# Three-minute demo walkthrough

For a screen recording or a live demo. Offline mode works throughout: no API key is needed, and the samples
replay recorded AI extractions. Start from a fresh session, or click **Reset demo** in the sidebar.

| Time | Step | Do | Say |
|---|---|---|---|
| 0:00–0:20 | **1. Load the samples** | Dashboard → **Go to Invoice Processing** → **Process selected invoices** (all eight, as AP Clerk). | "Eight invoices for a fictional manufacturer, in PDF, Word and Excel, each built to exercise a control. Every visitor gets private books." |
| 0:20–0:50 | **2. Extraction and classification** | In *Documents in this session*, select **DOC-S-0001** → tabs *Extracted data* and *Accounting*. | "The model reads printed facts only, and every value is checked against the document text and arithmetic. The coding (inventory through GRNI, from the PO line) is decided by rules, not by the AI." |
| 0:50–1:25 | **3. Validation and exceptions** | Click **Resolve exceptions** → **DOC-S-0007** (missing PO): add PO-2026-0415 with a reason → revalidate. Point at DOC-S-0003 (duplicate) and DOC-S-0005 (unknown vendor). | "19 deterministic controls. The clerk's correction is audited and revalidated: the three-way match now passes. Duplicates are matched on transaction identity, not file hash." |
| 1:25–1:55 | **4. Approval and posting** | Switch persona to **CFO** → Approval Center → approve DOC-S-0008. Switch to **Controller** → post it. | "Approvers come from the matrix by amount and department; nobody approves their own correction. Posting creates a balanced entry: here prepaid software, because the subscription covers future months. Sample 8 changed its bank details, so it stays on payment hold until Treasury verifies by call-back." |
| 1:55–2:20 | **5. Ledger and statements** | Accounting → *Journal entries* (filter *This session only*) → Financial Statements → *Reconciliations*. | "Double-entry rules are enforced by database triggers: no unbalanced or edited postings, corrections only by reversal. All four reconciliations hold: AP control equals the subledger, GRNI, trial balance, and assets equal liabilities plus equity." |
| 2:20–2:45 | **6. RAG with citations** | AI Financial Assistant → *Why is DOC-S-0005 on hold?* → open *Sources*. Then type *approve DOC-S-0001*. | "Answers come from read-only tools and retrieved policy passages, each with its source; amounts not in the sources are flagged. Action requests are refused before any model call." |
| 2:45–3:00 | **7. Evaluation and safeguards** | Evaluation & Performance → the results table; Audit & Controls. | "Everything is measured against expectations fixed before the first run, and the differences are reported, not hidden. 664 tests and 41 deliberate breaks of the safeguards, all caught." |

**Persona reference.** AP Clerk: process, correct. Department Head, AP Manager, CFO: approve within their
authority. AP Manager also posts and runs payments. Controller: approve, post, reverse, close periods. Treasury:
verify bank changes, release payment holds, run payments.

**If something differs.** The PO for sample 7 is listed in the correction form's choices; it is the open Halvorsen
Precision Components PO received on GR-2026-0314. If live AI is on, the assistant answer is phrased by the model and may read
differently from the offline answer; the sources are the same.
