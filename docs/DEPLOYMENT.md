# Deployment

The app is designed for **Streamlit Community Cloud** (free tier): one Python process, no database server, no
other paid infrastructure. It works without an API key (offline mode).

## Streamlit Community Cloud

1. Push the repository to GitHub.
2. In Streamlit Community Cloud, create an app from the repository with main file `streamlit_app.py` and
   Python 3.12. Dependencies come from `requirements.txt`; settings from `.streamlit/config.toml`.
3. **Offline demo (no cost):** add no secrets. Samples replay recorded extractions; the assistant answers from
   the records without AI.
4. **Live AI (optional, needs the owner's authorization).** Live AI turns on only when **all three** secrets are
   present; otherwise the app runs offline. The provider-side limit is the only control that holds when the app's
   own ledger is lost (container replacement), so it is mandatory:
   - Create a **dedicated OpenAI project** used by nothing else, and a key in that project.
   - Put a hard ceiling on that project. Either set a **monthly project spend limit with "Enforce a hard limit"
     turned on** (requests are then refused with `project_spend_limit_exceeded`), or fund the organization with
     **prepaid credit and auto-recharge off** (requests stop with `credit_balance_exhausted`), or both. A budget
     *alert* or notification threshold is **not** a limit. Enforcement can lag by a few minutes, so the ceiling
     should sit well above the app's daily cap. Recommended: USD 10 per month.
   - In the app's **Secrets**:
     ```toml
     OPENAI_API_KEY = "<key of the dedicated project>"
     APFI_LIVE_AI = "on"
     APFI_PROVIDER_HARD_LIMIT_USD = "10"
     ```
     `APFI_PROVIDER_HARD_LIMIT_USD` is the operator's statement of the limit just configured. The app checks that it
     is a number above 0 and at most USD 100, but it cannot verify it with the provider. Streamlit exports
     root-level secrets as environment variables; the key is never displayed (the sidebar shows only whether live
     AI is on). For a local run, copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` (gitignored).
   - The application then enforces a daily cap across all visitors (`public.daily_budget_usd`, USD 1.00),
     per-session limits (5 live extractions, 10 assistant questions, 20 explanations, 30 uploads), a minimum
     interval between AI requests and a per-minute limit. Every paid call reserves its worst-case cost first.
     When a cap is reached, or the provider answers with a billing-limit error (after which the process sends no
     further requests), the app continues offline: recorded samples, lexical retrieval and answers from records.
   - **A developer's local run** may also set `APFI_DEV_SPEND_LEDGER` to the path of a lifetime spending ledger;
     every live call (extraction, account recommendation, assistant) is then reserved against both the daily cap
     and `development.lifetime_budget_usd` (DEC-057). The key may be read from a `.env` file named by
     `APFI_DOTENV_PATH` instead of the environment.
5. To switch live AI off at any time, set `APFI_LIVE_AI = "off"` or remove the key (or set
   `public.live_ai_enabled: false`). Rotating or revoking the key in the OpenAI dashboard also stops it at once.

## Operating notes

- Visitor workspaces live in the server's temporary folder and are swept after 120 minutes without activity.
- The daily spending ledger also lives in the temporary folder. It survives a process restart on the same
  storage, but a replaced container starts it again at zero (verified by `tools/verify_public_safety.py`); the
  per-session limits and the provider-side hard limit still apply. For a long-running deployment, point it at
  persistent storage.
- `python tools/verify_public_safety.py` sends nothing and checks the caps under 64 concurrent threads and two
  processes, a restart, lost storage, budget exhaustion (no request may be attempted), session isolation and the
  workspace sweep.
- Logs contain page-error details with a reference code; they never contain the API key.
- Before publishing a new version: `python -m pytest`, `python tools/mutation_check.py`,
  `python tools/confidentiality_scan.py --history` (with the maintainer's private denylist:
  `--denylist <path> --require-denylist`).

## Smoke test after deployment

Automated part: `python tools/smoke_browser.py --url <public URL> --out <folder>` (needs
`requirements-browser.txt`). On Streamlit Community Cloud, pass the address the app itself is served at,
`https://<app>.streamlit.app/~/+/` (the bare address wraps the app in a frame). With live AI on, its one assistant
question counts against the deployment's caps.

Then open the URL and check by hand: four pages, each empty in a new tab (the Dashboard all zeros); upload sample 1, Approve & Post and
the journal entry; a problem invoice blocked with its recommended action; all eight samples; correcting sample 7
and approving it; sample 8 paid only after its bank change is confirmed; two batches in Invoice Records; the
reports reconciled; the floating assistant on every page, answering from the session and refusing "approve the
first invoice"; a second tab starting empty.

## Running elsewhere

Any host that runs `streamlit run streamlit_app.py` with Python 3.12 works. For more than one server process,
the per-minute limiter and the daily cap would need shared storage (for example a small database), and
workspaces would need sticky sessions or shared storage.
