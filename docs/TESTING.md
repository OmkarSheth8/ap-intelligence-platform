# Testing

```bash
python -m pytest                          # 664 tests, about a minute and a half, network-free
python tools/mutation_check.py            # 41 safeguards, each disabled in turn, must be caught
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
| Integration | `tests/integration/` | The services facade over the recorded samples (designed states, demo flow reconciling, isolation, reset, uploads), the workflow and accounting, the assistant over a processed session with a fake live provider |
| Application | `tests/app/` | Exactly five pages, each rendered on a fresh and a processed session (Streamlit AppTest, no key); the routed entry point; two visitors isolated; reset; through the page's own buttons and checked in the ledger: try a sample, approve and post (approver and poster differ, entry balanced, books reconciled), a problem invoice never posted, correction then approval by someone else, a review request that changes nothing, a duplicate rejected, the CFO invoice paid only after the bank change is confirmed; records filters; the assistant's refusals; the error boundary; Markdown neutralizing |
| Browser smoke | `tools/smoke_browser.py` | A real headless browser (installed Edge or Chromium) against a running server: five pages in the sidebar, the timed demo path (try a sample, approve and post, the books, a problem invoice blocked), all samples, every page, the assistant answering with sources and refusing an action, reset, no JavaScript errors, no horizontal scrolling at 390 px. The time is a scripted browser's, not a usability measurement. Optional: `pip install -r requirements-browser.txt`; not part of `pytest` or CI |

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
