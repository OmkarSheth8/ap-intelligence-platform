# Testing

```bash
python -m pytest                          # 730 tests, a few minutes, network-free
python tools/mutation_check.py            # 46 safeguards, each disabled in turn, must be caught
python tools/verify_public_safety.py      # public caps under concurrency, restart, lost storage, exhaustion; sends nothing
python tools/confidentiality_scan.py      # publishable files (add --history for every commit)
python tools/evaluate.py                  # measured evaluation (see EVALUATION.md)
```

## Rules

- **No test reaches the network.** An autouse fixture removes the API key, points the `.env` path at a file that
  does not exist, unsets the development spending ledger and makes constructing a real OpenAI client raise.
  Providers are injected fakes.
- **Tests never change the project's data.** The session fails if any file under `config/`, `data/`, `prompts/`
  or `evaluation/` changed during the run.
- **Expectations are never read by the runtime.** A test scans every runtime file for any reference to them.
- **Mocked results are never reported as live results.** Live measurements are in `evaluation/results/` with
  their model, date and cost.

## Layers

| Layer | Folder | Examples |
|---|---|---|
| Unit | `tests/unit/` | Money and dates, facts, extraction schema, intake and safe Office reading, grounding, arithmetic, confidence, provider (fakes), spending guard (threads and processes), settings, ledger invariants in plain SQL, controls, coding, assistant safety and retrieval, limits, CLI, confidentiality scan |
| Integration | `tests/integration/` | The services facade over the recorded samples (designed states, demo flow reconciling, isolation, reset, uploads), the workflow and accounting, the assistant over a processed session with a fake live provider; the application's reference-only session (`test_reference_session.py`: empty at the start, processing changes no balance, inventory posted without receipt accrual, payments in the cash flow, the assistant on an empty session) |
| Application | `tests/app/` | Exactly four pages, each empty in a new session (Streamlit AppTest, no key; every Dashboard amount $0.00); the routed entry point opening on the Dashboard, with no sample buttons and its Upload Invoices button opening the upload page; the Dashboard counting processed invoices without moving a balance, then following a posting and agreeing with the report functions (a flagged invoice moves nothing); two visitors and a new browser session isolated; through the page's own buttons and checked in the ledger: upload and process, approve and post (approver and poster differ, entry balanced, books reconciled, no cash flow while unpaid), two batches in the history, an unreadable file disclosed and not registered, a problem invoice never posted, an unknown vendor described as missing reference data, correction then approval by someone else, a review request that changes nothing, the same file uploaded twice rejected as a duplicate, the CFO invoice paid only after the bank change is confirmed; the floating assistant on every page without leaving it, its history kept, its answers from the session and its refusals; the error boundary; Markdown neutralizing; the stylesheet surviving the page sanitizer |
| Browser smoke | `tools/smoke_browser.py` | A real headless browser (installed Edge or Chromium) against a running server: four pages in the sidebar, each empty at first (the Dashboard all zeros); the Dashboard's Upload Invoices button; the assistant opened on every page; the timed path (upload sample 1, View Details, Approve & Post, the reports); a batch of three with a problem invoice blocked; the Dashboard after posting (payable, balanced, its journal entry) and after a flagged batch (unchanged); two batches in Invoice Records, one opened in place; the error boundary; a new tab, a second visitor and a reload each empty; no JavaScript errors; no horizontal scrolling at 390 px. The time is a scripted browser's, not a usability measurement. Optional: `pip install -r requirements-browser.txt`; not part of `pytest` or CI |

## Mutation check

`tools/mutation_check.py` disables one safeguard at a time in the source bytes (for example, the balanced-posting
trigger, segregation of duties, the payment-hold check, the spending cap, the assistant's refusal screen, the
read-only connection, the session-id check, the page error boundary), runs the tests that should notice, and
restores the file. A surviving mutant means a safeguard without a test. All 36 are caught; the four that survived
the first run each got their own test, and no mutant was removed.

## Scans

- `tools/confidentiality_scan.py` compares every publishable file (including PDF, Word and Excel text and
  metadata, and paths) against secret patterns and, when the maintainer supplies one (`--denylist PATH` or
  `APFI_DENYLIST`), a private denylist of hashed protected terms; `--history` scans every blob and commit
  message in the Git history. A secret's value is never printed. The denylist is not published: unsalted
  hashes of short phrases could be confirmed by guessing.
- `pip-audit -r requirements.txt` checks the pinned dependencies against known vulnerabilities.

Measured results and their dates: [TEST_RESULTS.md](../TEST_RESULTS.md).
