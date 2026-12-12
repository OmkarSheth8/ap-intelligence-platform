# Workflow

## Stages

| # | Stage | What happens | Where |
|---|---|---|---|
| 1 | Upload | Size, type, magic bytes, macros, encryption, active content, page and batch limits | `extract/intake.py`, `extract/office.py`, `extract/pdf.py` |
| 2 | Extraction | The model returns printed facts only (strict JSON schema); recorded extractions replay for the samples | `extract/engine.py`, `providers/` |
| 3 | Verification | Each value is grounded on its page's text; arithmetic is recomputed; confidence HIGH / MEDIUM / LOW | `extract/grounding.py`, `arithmetic.py`, `confidence.py` |
| 4 | Normalization | Printed strings become `Decimal` amounts, dates, references and line facts | `workflow/facts.py` |
| 5 | Vendor identification | Name, alias, tax ID and remit address against the vendor master (found / ambiguous / not found) | `reference/lookups.py` |
| 6 | Classification | PO line → contract → vendor default → policy rule; a keyword suggestion always needs a person | `classify/coding.py` |
| 7 | Validation | 19 controls (see [CONTROLS.md](CONTROLS.md)) | `controls/checks.py` |
| 8 | Exceptions | A blocking control places a posting hold; corrections are recorded with reason and evidence, then revalidated | `workflow/lifecycle.py` |
| 9 | Approval | The approval matrix picks the required approver; segregation of duties and limits are enforced in the database | `workflow/lifecycle.py`, `db/schema.sql` |
| 10 | Journal entry | A draft entry is built at validation and rebuilt on revalidation | `accounting/journal.py` |
| 11 | Posting | Posting requires approval, no posting hold, a balanced entry and an open period | `accounting/journal.py`, triggers |
| 12 | Payment (simulated) | Only posted invoices without any hold, in full, to the bank account on file | `workflow/lifecycle.py`, triggers |
| 13 | Reporting | Statements, aging, reconciliations and drill-down read the posted ledger | `reporting/statements.py` |

## Statuses

```mermaid
stateDiagram-v2
    [*] --> received
    received --> extracted
    received --> extraction_failed
    received --> rejected
    extraction_failed --> extracted
    extraction_failed --> rejected
    extracted --> validated
    extracted --> exception
    extracted --> rejected
    validated --> pending_approval
    validated --> exception
    exception --> validated: corrected and revalidated
    exception --> pending_approval
    exception --> rejected
    exception --> duplicate
    pending_approval --> approved
    pending_approval --> exception
    pending_approval --> rejected
    approved --> posted
    approved --> exception
    posted --> paid
    posted --> applied: credit note
    posted --> reversed
    paid --> reversed
    rejected --> [*]
    duplicate --> [*]
```

This is the complete transition table (`invoice_status_transitions`); any other status change is refused by a
trigger, and a new document always starts as `received`. Credit notes follow the same path and are applied against their original invoice.

## Holds

| Hold | Placed by | Stops | Released by |
|---|---|---|---|
| **Posting hold** | Any blocking control (duplicate, unknown vendor, match failure, arithmetic or tax error, missing information, suspicious content, unsupported currency…) | Approval and posting | Correcting the cause and revalidating, or rejecting the invoice |
| **Payment hold** | Controls that block payment: CTL-05 (bank or remit-to change), CTL-04 (vendor not active) | Payment only; the invoice can still be approved and posted | Treasury, after verifying the change with the vendor through a known contact (simulated) |

The two holds are independent (POL-AP 15.3): releasing one never releases the other, approval never releases a
payment hold, and an unposted invoice can never be paid.

## Personas (simulated users)

| Persona | Can |
|---|---|
| AP Clerk | Upload, process, correct, request information, reject with reason |
| AP Manager | Approve PO-matched invoices up to $50,000, post, reject, run payments |
| Department Head | Approve non-PO invoices for the department up to $10,000 |
| Controller | Approve up to $25,000, post, reverse, open and close periods |
| CFO | Approve above the Controller's limit |
| Treasury | Verify bank details, release payment holds, run payments |

A higher authority may approve in place of a lower one. Nobody approves an invoice whose data they corrected.
