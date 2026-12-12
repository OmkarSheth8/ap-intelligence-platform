# Configuration

Two strict YAML files; unknown keys are errors.

## `config/settings.yaml`: application, AI and limits

| Section | Contents |
|---|---|
| `app` | Product name, demo as-of date (2026-12-15), company profile file, public source-code link (`source_url`: empty or a plain https address; shown in the sidebar and About page, as AGPL-3.0 section 13 requires of a network service) |
| `paths` | Company data, policies, samples, recorded extractions, embeddings |
| `extraction` | Prompt and schema version, intake limits (5 MB, 10 pages, 10 files per batch, minimum text per page), arithmetic tolerances, planning estimates, reference formats |
| `ai` | Provider, response storage off, timeout, retries (transient errors only), models (extraction, reasoning, embedding), output-token limits, prices per million tokens with their date and source, the API-key variable name |
| `assistant` | Prompt file and version, question, record and answer length limits, passages per question, retrieval mode (`hybrid`, `vector` or `lexical`; hybrid selected by measurement, DEC-047) |
| `public` | Live AI switch, the operator opt-in and provider-limit variable names (below), **daily budget across all visitors (USD 1.00)**, per-session limits (5 live extractions, 10 assistant questions, 20 explanations, 10 uploads), minimum seconds between AI requests (3), requests per minute per server (30), workspace time-to-live (120 minutes) |
| `development` | Lifetime development budget (USD 3.00) and the variable that points to its spending ledger |

## `config/policy.yaml`: accounting parameters

Every parameter carries the policy section it implements, so a reviewer can trace a threshold to its source:

| Parameter | Value | Policy |
|---|---|---|
| Unit-price tolerance over the PO | 2% per unit and USD 50.00 per invoice | POL-AP 7.1 |
| Freight allowance (PO terms "prepay and add") | USD 150.00 per invoice | POL-AP 7.1 |
| PO required | inventory and equipment, and any purchase of USD 5,000.00 or more | POL-AP 5.1 |
| Non-PO threshold and exempt categories | below USD 5,000.00; utilities, insurance | POL-AP 6.1 |
| Duplicate: agreeing signals for a shared core number | 1 (invoice date or total) | POL-AP 8.1 |
| Tax amount tolerance; taxable line categories | USD 0.02; product, equipment | POL-TAX 2–3 |
| Capitalization threshold | USD 5,000.00 per unit | POL-AP 11.2 |
| Prepaid threshold | USD 10,000.00 covering future months | POL-AP 11.3 |
| Accounts (AP, GRNI, PPV, freight, prepaid, use tax, cash) | 2000, 2050, 5100, 5200, 1310/1300, 2210, 1000 | POL-COD |
| Keyword coding suggestions | e.g. freight → 5200 OPS (always confirmed by a person) | POL-COD 1.4 |

The approval matrix, personas, vendors, POs, contracts and tax rates are data (`data/company/*.csv`), not
configuration.

## Secrets and environment variables

| Variable | Purpose |
|---|---|
| `OPENAI_API_KEY` | The API key (environment variable, Streamlit secret, or a gitignored `.env`). Only its presence is ever reported. |
| `APFI_DOTENV_PATH` | Read the key from another local `.env` file (never copied into the repository) |
| `APFI_DEV_SPEND_LEDGER` | The development spending ledger used by `record`, `build_embeddings.py` and `evaluate.py --live` |
| `APFI_HOME` | Another project root (tests and tools) |
| `APFI_LIVE_AI` | Must be `on` for a deployment to use live AI at all, even with a key present (DEC-049) |
| `APFI_PROVIDER_HARD_LIMIT_USD` | The enforced monthly limit set on the provider project, as a number above 0 and at most `public.max_provider_limit_usd` (USD 100). The operator states it; the app cannot verify it with the provider. Without a valid value, live AI stays off. |
