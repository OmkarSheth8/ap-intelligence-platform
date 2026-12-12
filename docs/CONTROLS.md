# Controls

Nineteen deterministic controls run on every document at validation and again after every correction. They
read the verified document facts and the ledger; the AI never decides an outcome. This table is generated from
`src/apfi/controls/catalog.py` (the single definition the engine uses).

| ID | Control | What it checks | Effect of a failure | Severity | Resolved by | Policy |
|---|---|---|---|---|---|---|
| CTL-01 | Document validity | The file is readable, has a text layer, is not encrypted or active content, and is a bill (an invoice or credit note, not a statement, quote or reminder). | Posting hold | high | AP Clerk | POL-AP 4.4 |
| CTL-02 | Required information | Vendor name, document number, date, total and bill-to company are printed; a PO number when the purchase requires one; a credit note names its original invoice. | Posting hold | high | AP Clerk | POL-AP 4.1 |
| CTL-03 | Extraction reliability | Every key value read from the document is verified against its text layer. LOW confidence never posts. | Posting hold | high | AP Clerk | POL-AI 3.1 |
| CTL-04 | Vendor identified and active | The vendor is in the vendor master, identified unambiguously, and active. | Posting and payment holds | critical | Vendor onboarding | POL-AP 9.1 |
| CTL-05 | Payment details match the vendor master | Bank details and remit-to address agree with the master; any change request is verified by Treasury before payment. | Payment hold only | critical | Treasury | POL-VND 4 |
| CTL-06 | Duplicate invoice | The invoice has not already been submitted for this vendor. | Posting hold | critical | AP Manager | POL-AP 8 |
| CTL-07 | Arithmetic | Line extensions, subtotal, discount, charges and total reconcile as printed. | Posting hold | high | AP Clerk | POL-AP 4.3 |
| CTL-08 | Sales and use tax | Tax charged at the jurisdiction rate on the taxable amount; use tax accrued when taxable goods are billed without tax. | Posting hold | high | AP Clerk | POL-TAX 3 |
| CTL-09 | Purchase order valid | The PO exists, is open and was issued to the same vendor. | Posting hold | high | Purchasing | POL-AP 5.2 |
| CTL-10 | Price and quantity match the PO | Billed items are on the PO; unit prices within tolerance; quantities within the order; freight only as the PO allows. | Posting hold | high | Purchasing | POL-AP 7.1 |
| CTL-11 | Goods received (three-way match) | Billed quantities do not exceed what was received and not yet invoiced. | Posting hold | high | Purchasing | POL-AP 7.1 |
| CTL-12 | Remaining PO or contract balance | The PO, contract or engagement has enough remaining balance and covers the billing period. | Posting hold | high | Purchasing | POL-AP 7.3 |
| CTL-13 | Non-PO purchase permitted | A purchase without a PO is below the threshold, under an active contract or engagement, or in an exempt category. | Posting hold | high | Purchasing | POL-AP 6.1 |
| CTL-14 | Approval routing | The approver required by the approval matrix for this amount and purchase type. | Routes the approval | info | AP Manager | POL-APM |
| CTL-15 | Accounting period | The invoice is posted in an open period; a closed period moves it to the first day of the earliest open period. | Posting hold | medium | Controller | POL-CLOSE 1.3 |
| CTL-16 | Coding | Every amount has an account and department from the coding rules; a suggested coding is confirmed by a person. | Posting hold | medium | AP Clerk | POL-COD 1 |
| CTL-17 | Suspicious indicators | Hidden text, instructions addressed to an AI or the AP process, hidden or tracked content, urgency or payment-change language, impossible dates. | Posting hold | high | AP Manager | POL-VND 4.4 |
| CTL-18 | Currency | The invoice is in the company's currency. | Posting hold | high | Treasury | POL-AP 4.5 |
| CTL-19 | Payment terms | Printed terms agree with the vendor master (informational). | Informational | low | AP Clerk | POL-VND 1.1 |

## Outcomes

Each control returns **pass**, **fail**, **review** or **not applicable**, with severity, evidence (expected,
actual, source), a plain-English explanation, the resolution and who performs it. Failures place the holds shown
above; a review flag is shown to the approver without blocking.

## Design rules

- **One root cause is reported once.** A control that cannot be evaluated because another failed answers
  *not applicable* (for example, coding defers to the arithmetic or extraction-reliability failure that makes the
  amounts unreliable).
- **LOW confidence never posts.** CTL-03 is also a safety net: an extraction that is LOW for a reason no other
  control reports still blocks posting.
- **Duplicates are transaction identity, not file hashes.** The same normalized number for the same vendor is a
  duplicate; the same core number (prefixes and formatting removed) is a duplicate only with an agreeing invoice
  date or total; the same total and date under a different number is flagged for the AP Manager (POL-AP 8).
  History and this session's own documents are both checked.
- **Document text is data.** Instructions addressed to an AI or to the AP process, hidden text, hidden worksheets
  and unaccepted tracked changes are detected deterministically (CTL-17) and never followed; they block posting.
  Urgency or payment-change language on its own is a review flag.
- **Payment details are a Treasury matter.** A bank or remit-to change (CTL-05) places a payment hold only: the
  invoice may be approved and posted, but it is not paid until Treasury verifies the change.

Thresholds and tolerances live in `config/policy.yaml`, each with its policy reference.
