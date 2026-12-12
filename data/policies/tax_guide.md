---
doc_id: POL-TAX
title: Sales and Use Tax on Purchases (demo rules)
owner: Controller
effective: 2026-01-01
applies_to: Corvane Instruments, Inc. (fictional demo company)
---

# Sales and Use Tax on Purchases

These are simplified demonstration rules for a fictional jurisdiction. The rate is a demo rate, not a real
one, and nothing here is tax advice.

## 1. Rates

| Jurisdiction | Code | Rate |
|---|---|---|
| Alder Falls, Colorado (combined state and local, fictional) | ALF | 7.30% |
| Manufacturing inputs with an exemption certificate on file | EXEMPT-MFG | 0% |

## 2. What is taxable

2.1 Tangible goods delivered to Corvane are taxable at the ALF rate, except raw materials and components
incorporated into products for resale (exempt; the certificate is on file with the vendor).

2.2 Services, software subscriptions, rent, utilities and freight billed separately are not taxable under
these demo rules.

## 3. Checking vendor-charged tax

3.1 When an invoice charges sales tax, the printed rate (if any) must equal the jurisdiction rate, and the tax
amount must equal the rate times the taxable amount within $0.02.

3.2 An invoice with the wrong rate or amount is rejected and a corrected invoice requested (POL-AP 4.3).

3.3 Vendor-charged sales tax is part of the cost of what was bought and is coded with it.

## 4. Use tax

4.1 When a vendor (typically out of state) bills taxable goods without charging tax, Corvane accrues use tax
at the ALF rate: debit the account charged with the goods, credit Use Tax Payable (2210). Use tax is remitted
with the quarterly return.
