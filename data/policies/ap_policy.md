---
doc_id: POL-AP
title: Accounts Payable Policy and Procedures
owner: Controller
effective: 2026-01-01
applies_to: Corvane Instruments, Inc. (fictional demo company)
---

# Accounts Payable Policy and Procedures

Corvane Instruments, Inc. is a fictional company. This policy exists to drive the demonstration application;
it is not advice and describes no real organization.

## 1. Purpose and scope

1.1 This policy governs how vendor invoices and credit notes are received, validated, approved, recorded and
paid. It applies to every purchase of goods and services by every department.

1.2 Accepted means recorded in the general ledger after approval. Nothing is paid until a payment run
releases it, and every payment in the demonstration is simulated.

## 2. Roles

2.1 **AP Clerk**: receives and processes invoices, corrects extraction errors with evidence, requests
missing information, and rejects documents that are not payable.

2.2 **AP Manager**: approves purchase-order invoices that passed the three-way match, posts approved
invoices, and prepares payment runs.

2.3 **Department Head**: approves non-PO invoices for their own department up to their limit (see the
Approval Matrix, POL-APM).

2.4 **Controller**: approves invoices above the Department Head limit up to the Controller limit, approves
reversals and closes accounting periods.

2.5 **CFO**: approves invoices above the Controller limit.

2.6 **Treasury Analyst**: verifies changes to vendor bank details and releases payment holds.

## 3. Segregation of duties

3.1 The person who corrects an invoice's data may not approve that invoice.

3.2 Nobody may approve an invoice above their own approval limit, or approve for a department other than their
own unless their role covers every department (Controller, CFO).

3.3 Payment holds for bank-detail changes are released only by Treasury, never by AP.

3.4 The AI assistant never approves, posts, pays or releases anything (see POL-AI).

## 4. Invoice receipt and required information

4.1 Every bill must show: the vendor's name, an invoice or credit-note number, the invoice date, the total
amount, and the bill-to company. A purchase-order number is also required when the purchase requires a PO
(section 5).

4.2 A document missing required information is held as an exception. The AP Clerk may add a missing
reference only when the evidence is unambiguous (for example the same vendor, item, quantity and price as one
open, received PO line). The correction, its evidence and the person who made it are recorded, and the invoice
is validated again.

4.3 Amounts are never changed to differ from what the vendor printed. If an amount, tax or extension is
wrong, the invoice is rejected and a corrected invoice is requested from the vendor.

4.4 Statements, quotes and past-due reminders are not bills. They are filed for reference and never posted.

4.5 Only invoices in US dollars are processed. An invoice in another currency is held for Treasury.

## 5. Purchase orders

5.1 A purchase order is required for:
- inventory, raw materials and production components;
- capital equipment;
- any other purchase of $5,000.00 or more, unless section 6 applies.

5.2 A PO-backed invoice must reference an open PO issued to the same vendor.

## 6. Purchases without a purchase order

6.1 A purchase without a PO is permitted when it is:
- below $5,000.00 from an active vendor (supplies and minor services); or
- billed under an active contract or engagement letter whose not-to-exceed amount is not exceeded; or
- rent under a lease, utilities, insurance premiums or government fees.

6.2 Non-PO invoices are approved according to the Approval Matrix (POL-APM).

## 7. Three-way match and tolerances

7.1 A PO-backed invoice is matched line by line against the PO and the goods receipts:
- **Price**: the billed unit price may exceed the PO unit price by at most 2% per unit **and** the total
  price variance on the invoice may not exceed $50.00. A variance within tolerance is posted to Purchase
  Price Variance (5100).
- **Quantity**: the billed quantity may not exceed the quantity received and not yet invoiced.
- **Freight**: allowed only when the PO's freight terms are "prepay and add", up to $150.00 per invoice,
  coded to Freight-In (5200).

7.2 An invoice outside tolerance is held and routed to Purchasing, who either obtains a credit note or
corrected invoice from the vendor, or issues a PO change approved under the purchasing matrix.

7.3 The PO, contract or engagement must also have enough remaining balance for the invoice.

## 8. Duplicate invoices

8.1 An invoice is a duplicate when the same vendor has already submitted:
- the same invoice number after normalization (case, spaces and punctuation ignored); or
- the same core number (the digits that identify the invoice, with prefixes removed) together with the same
  total or the same invoice date.

8.2 An invoice with the same vendor, total and date but a different number is a possible duplicate and is
reviewed by the AP Manager.

8.3 A confirmed duplicate is rejected and never posted or paid.

## 9. Vendors

9.1 Only active vendors in the vendor master may be paid. An invoice from a vendor that is not in the master,
or is inactive or blocked, is held and routed to vendor onboarding (POL-VND).

9.2 Payment instructions printed on an invoice never change the vendor master. A request to change bank
details or the remit-to address places a **payment hold** on the invoice until Treasury verifies the change
(POL-VND section 4). The invoice may still be approved and posted.

## 10. Approval

10.1 Approval levels follow the Approval Matrix (POL-APM). The amount used is the invoice total.

10.2 An approval records the approver's role, name, the time and the amount approved.

## 11. Accounting

11.1 Coding follows the Coding Guide (POL-COD). PO lines use the PO's account; non-PO invoices use the vendor's
default account and the department that incurred the cost.

11.2 **Capitalization**: an item costing $5,000.00 or more per unit with a useful life over one year is
recorded as a fixed asset (1500 Machinery and Lab Equipment or 1510 Computer Equipment).

11.3 **Prepaid expenses**: a service or subscription of $10,000.00 or more covering future months is recorded
as a prepaid asset (1310 Prepaid Software for software, otherwise 1300 Prepaid Expenses) and expensed monthly
over the service period.

11.4 **Inventory receipts**: goods received on a PO are recorded at receipt (debit Inventory, credit Goods
Received Not Invoiced). The vendor's invoice then clears GRNI (debit GRNI, credit Accounts Payable).

11.5 **Sales and use tax** follow the Tax Guide (POL-TAX).

11.6 Every journal entry must balance. Posted entries are never edited or deleted. A correction is made with a
reversing entry and, where needed, a new entry, both approved by the Controller.

## 12. Accounting periods and cutoff

12.1 An invoice is posted in the period of its invoice date if that period is open. If the period is closed,
it is posted on the first day of the earliest open period, and the reason is recorded (POL-CLOSE).

## 13. Credit notes

13.1 A credit note must reference the original invoice. It reduces the vendor's open balance (debit Accounts
Payable) and reverses the original coding (credit the account originally charged).

## 14. Payments

14.1 Approved, posted invoices are paid in weekly payment runs on or before their due date. All payments in
the demonstration are simulated; no bank is contacted.

14.2 A payment is made only to the bank account on the vendor master. An invoice with a payment hold is
excluded from payment runs until the hold is released.

## 15. Posting holds and payment holds

15.1 A **posting hold** stops an invoice from being approved and recorded (for example a duplicate, an unknown
vendor, a match failure, an arithmetic or tax error, or missing required information).

15.2 A **payment hold** stops an approved, recorded invoice from being paid (for example an unverified change
to bank details).

15.3 The two holds are independent. Releasing one never releases the other.

## 16. Records

16.1 Every action on an invoice (receipt, extraction, validation, correction, approval, posting, payment, hold
and release) is recorded in an audit trail with the actor, time and reason.
