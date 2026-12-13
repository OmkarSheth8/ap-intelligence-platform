# Limitations and roadmap

## Limitations

- **A demonstration, not a system of record.** One fictional legal entity, US dollars only, a 44-account chart of
  accounts, a two-row tax table and no bank, ERP or e-mail connections. Approvals, postings and payments are
  simulated.
- **Simulated users.** Each action is a simulated sign-off by the role that may take it; there is no
  authentication, so one visitor plays every role. Segregation of duties is enforced between roles, not between
  real people.
- **Not in the app.** Closing and reopening periods, the vendor master list, the control matrix across documents
  and the measured evaluation results are not pages (the five-page redesign, DEC-054). Period control and every
  safeguard remain in the backend and its tests; the evaluation evidence is in `evaluation/results/` and
  [EVALUATION.md](EVALUATION.md).
- **Phones.** Every page fits a 390 px screen without sideways scrolling, but on Process Invoices the invoice
  comes after the upload area, so it needs scrolling.
- **The assistant cannot rank spending by category.** It has no read-only tool for spend by account; asked about
  categories, it answers from the coding policy. Spend by category is on the Dashboard.
- **No OCR.** Image-only documents are refused for extraction and routed to a person, rather than read.
- **Measured on a small set.** Extraction, workflow and assistant results come from 8 designed samples, 11
  fixtures, 32 retrieval questions and 24 assistant questions. They show the system behaves as designed on those
  documents; they are not a statistical accuracy estimate for arbitrary invoices.
- **One server process.** The per-minute limiter and the daily spending cap are per process; the daily ledger
  survives a restart on the same storage but starts again at zero if the container is replaced (per-session
  limits and the provider-side hard limit, which live AI requires, remain).
- **An invoice that prints only "Amount Due".** The conservative confidence rule (DEC-023) does not accept a label
  that does not name a total, so such an invoice is held at LOW confidence. There is no "confirm the total"
  action yet; it can only be rejected and resubmitted (DEC-046).
- **A frozen extraction prompt.** `extract_v1` does not say whether "Total Due" is a total or an amount due; the
  model chose amount due on one sample, which is flagged for review rather than blocked.
- **Single model provider** (OpenAI) behind an adapter; another provider needs a new adapter.
- **Retrieval measured on small sets** (32 development, 26 holdout, 8 identifier questions). Hybrid was selected
  on the holdout set, but vector-only ranks better on the development set; the difference is within what these
  sets can resolve.

## Roadmap

| Area | Next step |
|---|---|
| Data | PostgreSQL with one schema per tenant (or row-level security) and pgvector; triggers ported to PL/pgSQL |
| Identity | Real authentication (OIDC) mapped to roles; approvals signed by named users |
| Integrations | Export of posted entries to an ERP (CSV/JSON/API), e-mail intake with sender verification, bank-file (NACHA/ISO 20022) generation for approved payment runs |
| AI | An `extract_v2` prompt that names "Total Due", a reviewed "confirm the total" action for Amount-Due-only invoices, OCR for scanned invoices, a second provider adapter, retrieval tuning (weighted fusion, reranking) measured against the fixed question set, more evaluation documents |
| Accounting | Multi-currency with revaluation, multiple entities and intercompany, amortization schedules for prepaids, accruals for received-not-invoiced services |
| Operations | Shared storage for limits and the daily cap across processes, structured logs and metrics, retention policies |
