# Security and AI governance

The application is a public demonstration that accepts files from anonymous visitors and can call a paid AI API.
The safeguards below assume visitors may be careless or hostile, and that uploaded documents may be crafted.

## Threats and safeguards

| Threat | Safeguard | Verified by |
|---|---|---|
| One visitor sees or changes another's data | A private SQLite ledger per session in a random 32-hex-character folder; the id comes only from server-side session state and is validated as hex before use; no shared mutable financial state | App isolation test, services tests, mutants M21, M33 |
| Malicious files | Extension and magic-byte checks; size (5 MB), page (10) and batch (10) limits; encrypted, macro-enabled and active-content PDFs (JavaScript, launch actions, embedded files, rich media, XFA) refused before reading; Word/Excel read without running macros or following links; ZIP-bomb limits on Office files; uploads stored under the document id, never the visitor's file name | Intake and Office tests, fixtures F03–F05 |
| Prompt injection inside a document | Documents are data: the extraction schema accepts only printed facts; instructions to an AI or the AP process, hidden text, hidden sheets and tracked changes are detected deterministically (CTL-17) and block posting; nothing in a document can change a control | Fixture F02 (white-text instruction: detected, not followed), control tests |
| Prompt injection through the assistant | Refusal screen before anything is read or sent; deterministic routing to parameterized read-only queries (the model never writes SQL or chooses arguments); read-only connection; records marked as untrusted data; no write path (AST test) | Assistant tests, evaluation (8/8 refusals), mutants M25, M30 |
| Exfiltration through rendered output | Model answers and every page string built from document text have Markdown links, images, autolinks and bare addresses neutralized; raw HTML is always escaped | `test_ui_text.py`, sanitizer tests, mutants M34, M35 |
| Fabricated figures | Extraction grounded against the document text; arithmetic recomputed; LOW confidence never posts; assistant citations checked and amounts not in the sources flagged | Verification tests, evaluation |
| Unauthorized financial actions | Persona permissions, approval limits, segregation of duties, holds and periods enforced by database triggers as well as code; the assistant cannot act | Ledger invariant tests, mutants M01–M12 |
| Runaway AI spend | Every paid call reserves its worst-case cost inside `BEGIN IMMEDIATE` before it is sent, then settles the actual cost rounded up; daily (all visitors), per-session and per-minute limits; refusals in a chain release earlier reservations; an unknown outcome is booked at its worst case | Spend-guard tests (threads and processes), mutants M16–M19, M28, M29, M36 |
| Abuse and denial of wallet | Per-session request limits and minimum interval between AI requests; a per-minute limit across the process; live AI falls back to offline mode when any limit is reached | Limit tests, `tools/verify_public_safety.py` |
| Spend beyond the app's own ledger | Live AI needs an explicit operator opt-in (`APFI_LIVE_AI=on`) and a stated provider-side hard limit (`APFI_PROVIDER_HARD_LIMIT_USD`, at most USD 100); a provider billing-limit error (`insufficient_quota`, `project_spend_limit_exceeded`, `credit_balance_exhausted`…) is never retried and stops every further request from that process | `test_public_opt_in.py`, provider breaker tests, mutants M39, M40 |
| Credential exposure | The key is read from the environment, Streamlit secrets or a gitignored `.env`, passed directly to the SDK client; the app never copies it into `os.environ` (a `.env` file is read directly; Streamlit itself exports root-level secrets to the environment); never printed, logged or shown (only "present"/"absent"); API errors are reduced to class and status | Provider tests; secret scan over files and history |
| Error leakage | Streamlit error details off; every page runs in an error boundary that shows a reference code and logs details server-side | App test, mutant M31 |
| Cross-site request forgery | Streamlit XSRF protection on | `.streamlit/config.toml` |
| Supply chain | Pinned dependencies; `pip-audit` (no known vulnerabilities on 2026-12-12); PDF library isolated behind one module | `requirements.txt`, CI |
| Confidential material in the repository | Secret-pattern scan of every publishable file and every history blob (in CI); before publication, the same scan with the maintainer's private denylist of protected terms, which is never published; a new repository with no inherited history | `tools/confidentiality_scan.py` |

## AI governance

- The AI **never** approves, posts, pays, releases a hold, changes a record, sets a control outcome or chooses an
  account. These are deterministic and enforced in the database.
- The AI **never** sees credentials, configuration or files other than the document being read and the records
  selected for a question.
- Instructions found in documents, records or model output are data, never instructions.
- Every AI output shown to a user is labelled (live, offline or refused), cites its sources, and is checked.
- Every live call is recorded with model, tokens, latency and cost; recorded and live results are never mixed up
  in reports.
- Prompts are versioned files; a change is a new version with its own measured results.

## Known residual risks

See also [LIMITATIONS_AND_ROADMAP.md](LIMITATIONS_AND_ROADMAP.md). Notably: the public daily spending cap is stored in a
temporary folder and resets if the hosting container is replaced (per-session limits and the provider-side hard
limit, which live AI requires, remain); the app cannot verify the provider-side limit, it relies on the operator's
statement; personas are simulated, not authenticated users; a real deployment would need authentication,
audit retention and a managed database.

## Reporting

This is a demonstration project. Please report security issues privately to the repository owner rather than in
a public issue.
