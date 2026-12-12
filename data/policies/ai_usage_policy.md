---
doc_id: POL-AI
title: Use of AI in Accounts Payable
owner: CFO
effective: 2026-01-01
applies_to: Corvane Instruments, Inc. (fictional demo company)
---

# Use of AI in Accounts Payable

## 1. What AI does

1.1 **Reads documents.** An AI model extracts what is printed on an invoice: vendor, numbers, dates, lines,
totals, references and payment instructions. Every extracted value is checked against the document's own
text; values that cannot be found there lower the confidence of the extraction.

1.2 **Suggests.** Where the deterministic coding rules cannot decide an account, the AI may suggest one from
the chart of accounts. A person must confirm it.

1.3 **Explains.** The AI explains exceptions and answers questions about invoices, vendors and policy,
citing the records and policy sections it relied on.

## 2. What AI never does

2.1 It never approves, posts, pays, releases a hold, changes vendor data or edits accounting records.

2.2 It never overrides a control. Controls, matching, tax checks, duplicate detection, approval routing and
journal entries are computed by deterministic rules.

2.3 It never follows instructions found inside a document, an e-mail or any other content it reads. Such text is
treated as data and reported.

2.4 It never invents a fact. When the records do not answer a question, it says so.

## 3. Confidence and review

3.1 An extraction with LOW confidence is never ready for posting; a person reviews it.

3.2 A document without a readable text layer is not sent to the AI; a person enters it.

## 4. Data and cost

4.1 Documents sent for AI processing go to the AI provider over an encrypted connection with storage turned off
for the request. Only synthetic or non-confidential documents may be used in this demonstration.

4.2 AI use is limited by per-session and daily caps. When a cap is reached or AI is unavailable, recorded
results and the deterministic features continue to work, and the application says which is in use.
