---
doc_id: POL-COD
title: Expense Coding Guide
owner: Controller
effective: 2026-01-01
applies_to: Corvane Instruments, Inc. (fictional demo company)
---

# Expense Coding Guide

## 1. How an invoice is coded

1.1 **PO-backed lines** use the account on the PO line. Inventory receipts clear Goods Received Not Invoiced
(2050); capital equipment clears GRNI to the fixed-asset account recorded at receipt.

1.2 **Contract or engagement invoices** use the account and department on the contract.

1.3 **Other non-PO invoices** use the vendor's default account. The department is the one printed on the
invoice (cost center), or else the vendor's default department.

1.4 When the account cannot be determined from the rules above, the application may suggest one, but a person
must confirm it before the invoice is approved. A suggestion is never applied on its own.

## 2. Accounts by category

| Category | Account | Typical department |
|---|---|---|
| Raw materials and components (PO) | 1200 Inventory - Raw Materials (through 2050 GRNI) | Manufacturing Operations |
| Inbound freight | 5200 Freight-In | Manufacturing Operations |
| Price variance within tolerance | 5100 Purchase Price Variance | Manufacturing Operations |
| Lab and test equipment of $5,000 or more | 1500 Machinery & Lab Equipment | Engineering & R&D |
| Computers of $5,000 or more | 1510 Computer Equipment | Information Technology |
| Rent | 6100 Rent | Facilities |
| Utilities | 6150 Utilities | Facilities |
| Software subscriptions (monthly or under $10,000) | 6200 Software Subscriptions | Information Technology |
| Software subscriptions for future months of $10,000 or more | 1310 Prepaid Software | Information Technology |
| Cloud hosting, managed IT services | 6250 IT Services & Hosting | Information Technology |
| Legal services | 6300 Legal Fees | Legal |
| Audit and accounting services | 6310 Audit & Accounting Fees | Finance & Accounting |
| Consulting and staffing | 6320 Consulting Fees | department served |
| Marketing, events, advertising | 6400 Marketing & Advertising | Sales & Marketing |
| Travel | 6500 Travel | department of the traveler |
| Office supplies | 6600 Office Supplies | department ordering |
| Laboratory consumables | 6650 Lab Supplies | Engineering & R&D |
| Repairs, janitorial, building maintenance | 6700 Repairs & Maintenance | Facilities |
| Insurance premiums for future months | 1300 Prepaid Expenses | Finance & Accounting |
| Calibration and testing services | 6950 Calibration & Testing Services | Engineering & R&D |

## 3. Departments and cost centers

| Department | Code | Cost center |
|---|---|---|
| Executive | EXE | CC-100 |
| Finance & Accounting | FIN | CC-200 |
| Legal | LEG | CC-300 |
| Engineering & R&D | ENG | CC-400 |
| Manufacturing Operations | OPS | CC-500 |
| Sales & Marketing | SAL | CC-600 |
| Information Technology | ITS | CC-700 |
| Facilities | FAC | CC-800 |
| Human Resources | HRS | CC-900 |

Balance-sheet lines (assets, liabilities) carry no department.
