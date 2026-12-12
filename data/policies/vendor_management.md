---
doc_id: POL-VND
title: Vendor Management and Bank-Detail Verification
owner: Controller
effective: 2026-01-01
applies_to: Corvane Instruments, Inc. (fictional demo company)
---

# Vendor Management

## 1. Vendor master

1.1 Every vendor has a vendor ID, legal name, known trade names, tax ID, status, category, default account and
department, payment terms, remit-to address and the last four digits of its verified bank account.

1.2 Vendor statuses:
- **active**: invoices may be processed and paid;
- **inactive**: no new invoices are accepted until the vendor is reactivated;
- **blocked**: no invoices are processed or paid; the Controller decides any exception.

## 2. Onboarding a new vendor

2.1 An invoice from a vendor that is not in the master is held. Before any invoice is processed, the
requesting department and AP complete onboarding:
- a completed vendor form and tax form;
- a business justification from the requesting department;
- bank details verified by Treasury (section 4);
- a check against the blocked-vendor list.

2.2 Onboarding never happens from the invoice alone. Contact details printed on an invoice from an unknown
vendor are not used for verification.

## 3. Identifying the vendor on an invoice

3.1 The vendor is identified by its legal name or a known trade name, its tax ID, or its remit-to address. A name
that matches no vendor, or matches more than one, is treated as unidentified until a person confirms it.

## 4. Changes to bank details and remit-to address

4.1 Requests to change where payments are sent are a common fraud pattern. Any invoice or message asking to pay
a different bank account, or a different remit-to address, results in a **payment hold**.

4.2 Treasury verifies the request by calling the vendor at the phone number already on file (never a number
or address printed on the request), and records who confirmed it and when.

4.3 Only after verification does Treasury update the vendor master and release the payment hold. If the change
cannot be verified, the invoice is paid to the account on file or not at all.

4.4 Wording that pressures for urgent payment ("pay today", "account will be suspended") is a warning sign
and is reported to the AP Manager.
