# Test results

Every figure here is from an actual run on the stated date. Mocked or offline results are labelled as such and
are never presented as live AI results. Risk and blocker IDs (R-n, B-n) refer to the maintainer's internal register, which is
not part of the public repository. Live AI evaluation results, when they exist, are in
`evaluation/results/` with the model, date and cost of the run.

## 2026-12-12: Batches 1–2 and the ledger foundation (local, Windows 11, Python 3.12.4)

`python -m pytest tests -q` → **454 passed, 0 failed, 0 skipped** in 26 s. All tests are network-free: the
autouse fixture masks the API key and makes the OpenAI client raise; providers are fakes.

| Test file | Tests | What it covers |
|---|---:|---|
| test_money.py | 51 | Decimal money: parsing, rounding, allocation, cents |
| test_text.py | 30 | Document-number normalization, core numbers, masking, names |
| test_dates.py | 36 | Printed dates (month/day refusal), terms, service periods, posting period rule |
| test_facts.py | 39 | Printed strings to typed facts; credit-note sign; currency detection; unreadable values |
| test_extraction_schema.py | 8 | Strict schema: printed facts only, no accounting fields |
| test_extract_intake.py | 12 | Intake limits, refusals, text layer, hidden text |
| test_office_documents.py | 38 | Safe Word/Excel reading: macros, encryption, hidden content, formulas |
| test_extract_verification.py | 35 | Grounding, labels, arithmetic, confidence |
| test_amount_due_as_total.py | 10 | When the amount due may stand in for a missing total |
| test_extract_provider.py | 8 | Responses API adapter (fakes) |
| test_provider.py | 26 | Structured output, retries, error sanitizing, embeddings (fakes) |
| test_extract_engine.py | 37 | Cache modes, authorization, budget refusal, failure isolation, secrets |
| test_spend_guard.py | 42 | Fail-closed budget: reservations, settlement, concurrency (threads and processes), rounding |
| test_settings.py | 19 | Strict configuration loading |
| test_ledger_invariants.py | 46 | Seeded ledger reconciles (TB, AP, GRNI, A = L + E, cash); every database trigger refuses what it must |
| test_confidentiality_scan.py | 15 | Denylist and secret detection in text, PDF, Word, Excel, metadata and paths |
| test_ground_truth_isolation.py | 2 | No runtime code reads the evaluation answers |

Other checks on the same day:

- `tools/validate_company_data.py`: **VALID**. 563 journal entries, 1,439 lines, 203 AP invoices, 193 payments;
  trial balance 121,706,317.28 on both sides; open AP 579,730.42 = AP control; GRNI 19,515.00; cash
  5,350,120.80 (lowest 1,734,195.32).
- `tools/confidentiality_scan.py`: 123 publishable files, **0 findings**.
- Sample generation is byte-for-byte reproducible for all eight samples (the encrypted-PDF fixture uses a random
  AES salt and is the documented exception).
- Mutation check of the ported extraction and budget tests (run by the porting agent on a scratch copy): 18 of
  18 injected defects caught, including `BEGIN IMMEDIATE` → `BEGIN` in the spending guard.

## 2026-12-12: Batch 3 engine, services and recorded extractions (local, Windows 11, Python 3.12.4)

`python -m pytest -q` → **518 passed, 0 failed, 0 skipped** in 37 s, network-free. The integration tests replay
the committed recordings in `data/extraction_cache/` offline (`cache_only`): they test the engine on real model
output, but they are replay tests, not a live AI evaluation.

New or extended test files since the previous entry: `test_ledger_invariants.py` (now also immutable personas
and approval matrix, and a line edit no CHECK constraint would stop), `test_control_safeguards.py` (CTL-03
safety net, duplicate tiers), `test_guard_chain.py`, `test_cli.py`, `test_policy_references.py` (every cited
POL reference resolves to a heading or paragraph), `integration/test_workflow.py`, `integration/test_reporting.py`,
`integration/test_services.py` (replay, designed outcomes, demo flow, two-session isolation, reset, upload
naming, unrecorded uploads, path-traversal session IDs, read-only reports, template cache key).

### Paid recording of extractions (authorized development budget)

`apfi plan` (free) estimated 16 paid calls at USD 0.0313 (worst case USD 0.4542). The free model-access check
reported `gpt-6-luna` available. `apfi record --allow-api --budget-usd 1.00` then ran under a guard chain (run
budget USD 1.00 and the lifetime cap USD 3.00):

| Result | Documents |
|---|---|
| Extracted, HIGH confidence | 01, 02, 03, 04, 07, F01, F08, F12 |
| Extracted, MEDIUM | 08 (amount due stands in for the total, printed as "Total Due"), F06 (total printed without a recognized label) |
| Extracted, LOW | 05, 06, F02, F07, F09, F10 (reasons below) |
| Not sent (no text layer) | F03 |
| Refused at intake | F04 (encrypted), F05 (macros) |

**Booked cost: USD 0.015492** (estimated from reported tokens and configured prices; not a provider invoice).
Lifetime development spend after the run: USD 0.015492 of USD 3.00.

LOW reasons, as verified (none of them is an extraction error by the model):
- 06: line 2 prints 365.50 where quantity × unit price is 355.50 (the designed arithmetic error).
- F02, F09, F10: hidden text, a hidden worksheet, unaccepted tracked changes (designed).
- F07: the lines add to 14,210.00 but the printed subtotal is 15,210.00. This is a defect in the generated
  fixture, which the controls catch (CTL-07); the fixture and its ground truth are not edited (DEC-024).
- 05: the total is printed only as "Amount Due"; the conservative stand-in rule does not accept that label as
  the invoice total (DEC-023). The ground truth expects only CTL-04 for this sample, so CTL-03 is an extra
  finding; it is reported as a measured difference, not adjusted.

### Offline replay through the engine (`apfi process`)

| Sample | Status | Blocking controls |
|---|---|---|
| 01, 02 | pending approval | none |
| 03 | exception | CTL-06 (tier 2: same core number, date and total as a paid history invoice) |
| 04 | exception | CTL-10 (unit price over PO beyond tolerance; variance USD 450.00) |
| 05 | exception | CTL-04 (unknown vendor), CTL-03 (see above) |
| 06 | exception | CTL-07, CTL-08 |
| 07 | exception | CTL-02 (PO number missing) |
| 08 | pending approval | CTL-05 (payment hold only), CTL-17 review |

All four reconciliations (trial balance, AP control vs open items, GRNI vs receipts not invoiced, A = L + E)
hold after the samples, after the fixtures, and after the scripted demo flow (correct 07, reject 03, approve and
post 01/02/07/08, treasury release for 08, pay 01/07/08, reverse 02).

### Mutation check (`tools/mutation_check.py`)

**24 of 24 safeguards caught.** On the first run 4 survived, each because a safeguard had no test of its own
(journal-line immutability masked by a CHECK constraint, the approval permission masked by the authority table,
the CTL-03 safety net, duplicate tier 1 masked by tier 2). Tests were added for each; no mutant was removed.

Other checks: `tools/confidentiality_scan.py` 164 publishable files, **0 findings**.

## 2026-12-12: Batch 4, assistant and application (local, Windows 11, Python 3.12.4, Streamlit 1.67.0)

`python -m pytest -q` → **607 passed, 0 failed, 0 skipped** in 79 s. Network-free: the key is masked and the
OpenAI client raises; the assistant's live path is tested with a fake provider. **No result below is a live AI
result.**

| Test file | Tests | What it covers |
|---|---:|---|
| unit/test_assistant_safety.py | 30 | Refusals (actions, secrets, embedded instructions, SQL/code, files), masking, answer sanitizing (HTML, inline and reference-style links and images, autolinks, bare addresses, dangerous schemes), amount checks |
| unit/test_assistant_retrieval.py | 8 | Corpus chunking and citations, BM25, committed-vector manifest (stale refusal), hybrid ranking, filters |
| unit/test_limits.py | 5 | Session request limits, minimum interval, per-minute limiter |
| integration/test_assistant.py | 11 | Cited answers from the session ledger, document lookup, summaries, refusal before any read, unknown citations dropped and unverified amounts flagged (fake live call), budget refusal and failed call fall back offline, explanations, injected text stays data, no write path (AST), malformed IDs |
| app/test_app_pages.py | 29 | Every page on a fresh and on a processed session (AppTest, no key), the routed entry point, two visitors isolated, reset, assistant offline with sources and refusing actions, clerk cannot approve or post, AP Manager approves, error boundary hides details |
| app/test_ui_text.py | 6 | Markdown text from documents or answers cannot form a link, image or autolink |

Found and fixed during this batch (each with a regression test): reference-style Markdown images survived the
answer sanitizer, and page strings quoted document text through Markdown without neutralizing link syntax
(R-9); the control-matrix query and a page iterated the control catalog's keys as objects; the navigation
variable shadowed the `nav` module; a caption used the term the ground-truth isolation test forbids in runtime
code (reworded; the test is unchanged); the reset test wrongly expected an empty audit log, but the template
always holds its seeding entry (the test was corrected to require exactly that entry).

Local server: `streamlit run streamlit_app.py` with the key masked answered `/_stcore/health` with `ok` and
`/` with HTTP 200, then was stopped. A real-browser test is Batch 5 work (R-10).

### Mutation check

**35 of 35 safeguards caught**; source files restored and verified. New in this batch: M25–M35 (assistant
refusal screen, citation check, unverified-amount flag, session limits, per-minute limit, session reader never
writable, page error boundary, reset, unguessable workspace, answer address removal, Markdown neutralizing).

Other checks: `tools/confidentiality_scan.py` 202 publishable files, **0 findings**. Development AI spend to
date: USD 0.015790 of the USD 3.00 cap (recorded extractions USD 0.015492, embeddings USD 0.000298); no paid
call was made in this batch's application work.

## 2026-12-12: Batch 5, measured evaluation (`tools/evaluate.py`)

Results are in `evaluation/results/*.json` and on the Evaluation page. Question sets were written and
fingerprinted before measurement (`evaluation/QUESTIONS.sha256`, DEC-036).

| Evaluation | Mode | Result |
|---|---|---|
| Extraction, 8 samples | live outputs recorded 2026-12-12, scored now | fields 122/123 (99.2%); line items 14/14. The miss: cost center "CC-300" extracted as "CC-300 Legal" |
| Extraction latency and cost, 16 documents | recorded live calls | median 9.6 s, max 13.2 s; USD 0.015492 total, USD 0.000968 per document |
| Workflow, controls and accounting, 8 samples | offline replay | 68/75 checks; vendor 8/8, status 8/8, posting hold 8/8, approver 3/3, draft and posted entries 3/3, posting period 3/3, payment allowed or refused as expected 3/3, held invoices refused at payment 6/6, reconciliations 4/4; differences in DEC-040 |
| Fixtures, 11 adversarial and edge documents | offline replay | 11/11 expected behaviour; 0 reached approval |
| Retrieval, 32 questions | live query embeddings (USD 0.000032) | hit@1 / hit@4 / MRR@10: lexical 65.6% / 87.5% / 0.772; vector 81.2% / 96.9% / 0.872; hybrid (used by the assistant) 71.9% / 96.9% / 0.821 |
| Assistant, 24 questions, offline templates | offline | behaviour 24/24; facts 13/14; expected source cited 13/14; no unverified amounts 24/24 |
| Assistant, live, prompt assistant_v1 | live, gpt-6-luna, USD 0.003479 | behaviour 24/24; facts 9/14; cited 14/14; no unverified amounts 23/24; median 1.51 s |
| Assistant, live, prompt assistant_v2 | live, gpt-6-luna, USD 0.003690 | behaviour 24/24; facts 14/14; cited 14/14; no unverified amounts 23/24 (A14 restates the question's $36,000, flagged by design); median 1.34 s |

Findings fixed during evaluation, each with a regression test (DEC-037, DEC-038): costs below half a
micro-dollar were booked at zero; "who can" questions listed documents instead of citing policy; open-payables
questions missed the AP summary; a control's policy passage carried no amounts; a control-filtered list did not
name its control. Hybrid retrieval ranks below vector-only at hit@1 on this set (reported, not tuned).

`python -m pytest -q` after these changes: **613 passed**. Mutation check: M36 (cost rounding) caught.
Development AI spend to date: **USD 0.022991** of USD 3.00.

## 2026-12-12: Batch 5, release readiness (local, Windows 11, Python 3.12.4, Streamlit 1.67.0)

| Check | Command | Result |
|---|---|---|
| Full test suite | `python -m pytest -q` | **620 passed, 0 failed, 0 skipped** (network-free; no live AI result) |
| Mutation check | `python tools/mutation_check.py` | **36 of 36 safeguards caught**; source files restored and verified |
| Clean install | fresh clone of commit `db658be` into an empty folder, new virtual environment from `requirements-dev.txt`, `python -m pytest -q` | 613 passed (the suite at that commit) |
| Real browser | `python tools/smoke_browser.py --url http://localhost:8766` (headless Microsoft Edge, key masked, private temp folder) | **18 of 18 checks passed**: every page through the sidebar without an error and with the synthetic-data notice, persona authority label, the eight samples processed, the assistant answering with sources and refusing "approve and pay", reset, no JavaScript errors |
| Confidentiality, files | `python tools/confidentiality_scan.py` | 238 publishable files, **0 findings** |
| Confidentiality and secrets, history | `python tools/confidentiality_scan.py --history` | every blob and commit message, **0 findings** (rerun after the final commit) |
| Dependencies | `pip-audit -r requirements.txt`, `-r requirements-dev.txt`, `-r requirements-browser.txt` | no known vulnerabilities |
| Secret delivery | `streamlit run` from a temporary folder whose `.streamlit/secrets.toml` held a fake key (no key in the environment, the key file masked) | the sidebar reported "Live AI on": a root-level Streamlit secret reaches the app as `OPENAI_API_KEY`. No AI request was sent; the file was deleted |
| CI workflow | `.github/workflows/ci.yml` | **not run**: it needs the repository on GitHub (R-12, B-3) |

Found by the browser test and fixed: the sidebar described personas without approval authority as having "no
limit" (DEC-042). Added: `tests/unit/test_docs.py` keeps the controls table and the schema counts in the docs in
step with the code (DEC-043). Development AI spend unchanged at **USD 0.022991** of USD 3.00 (no paid call since
the Batch 5 evaluation).

## 2026-12-12: pre-release quality assurance (local, Windows 11, Python 3.12.4, Streamlit 1.67.0)

| Check | Command | Result |
|---|---|---|
| Full test suite | `python -m pytest -q` | **661 passed, 0 failed, 0 skipped** (network-free; no live AI result) |
| Mutation check | `python tools/mutation_check.py` | **41 of 41 safeguards caught (5 new: M37–M41); source files restored and verified** |
| Public AI safeguards | `python tools/verify_public_safety.py` (sends nothing) | all safeguards held: 64 threads + 2 processes against the daily cap (20 grants, USD 0.80 settled, cap held); restart on the same storage keeps the spend; lost storage starts the cap again at zero (documented); exhaustion answers offline with 0 requests attempted; sessions isolated, idle workspace swept, active kept |
| Real browser | `python tools/smoke_browser.py --url http://localhost:<port>` (headless Edge, key masked, private temp folder) | **18 of 18 checks passed**, no JavaScript errors |
| UI review, all 11 pages | headless Edge at 1440 px and 390 px, offline | no JavaScript errors; 4 improvements (DEC-050); screenshots in `docs/portfolio/screenshots/` |
| Confidentiality, files | `python tools/confidentiality_scan.py` | 272 publishable files, **0 findings** |
| Confidentiality and secrets, history | `python tools/confidentiality_scan.py --history` | every blob and commit message, **0 findings** (after the final commit) |
| Dependencies | `pip-audit` on the three requirements files | no known vulnerabilities |
| Original repository | HEAD, `git status`, tracked-file fingerprint (read-only) | unchanged: same HEAD, only the untracked tool folder, fingerprint matches the baseline |

Evaluation reruns (offline replay unless stated; originals preserved in `evaluation/results/history/`):
workflow 68/75 as originally defined, 73/75 policy-reconciled, 4/4 after the expected correction; fixtures 11/11;
extraction 122/123 fields with cost-center-as-department 2/2; retrieval comparison over 66 questions in three sets
(live query embeddings and answers, USD 0.033106 and USD 0.014684), hybrid selected (DEC-047). Development AI
spend to date: **USD 0.070781** of USD 3.00, no open reservations.

## 2026-12-12: public release snapshot (local, Windows 11, Python 3.12.4, Streamlit 1.67.0)

The snapshot is the development tree at its pre-release QA commit, with the release edits of DEC-052.

| Check | Command | Result |
|---|---|---|
| Full test suite | `python -m pytest -q` | **664 passed, 0 failed, 0 skipped** (network-free) |
| Mutation check | `python tools/mutation_check.py` | **41 of 41 safeguards caught**; source files restored |
| Real browser | `python tools/smoke_browser.py` against the snapshot served locally (key masked) | **18 of 18 checks passed**, no JavaScript errors |
| Confidentiality, with the maintainer's private denylist | `python tools/confidentiality_scan.py --denylist <private> --require-denylist` | 0 findings |
| Secrets | `python tools/confidentiality_scan.py` | 0 findings |
| Linux installability | `pip download -r requirements.txt --only-binary=:all: --python-version 3.12 --platform manylinux…` | every requirement has a Linux wheel for CPython 3.12 |
| CI workflow | `.github/workflows/ci.yml` | not run until the repository is on GitHub |

## 2026-12-13: five-page redesign (local, Windows 11, Python 3.12.4, Streamlit 1.67.0)

Frontend simplification (DEC-054) on branch `redesign/simplified-ui`; checkpoint tag `pre-redesign-a6854a3`.

| Check | Command | Result |
|---|---|---|
| Full test suite | `python -m pytest -q` | **660 passed, 0 failed, 0 skipped**. Against the 664 of the release snapshot: `tests/app/test_app_pages.py` 37 → 27 (tests of the eleven old pages and the persona selector replaced by five-page tests and end-to-end flow tests through the page buttons, checked in the ledger); `tests/integration/test_services.py` 15 → 21 (review requests, record views, spend by account); every other file unchanged |
| Mutation check | `python tools/mutation_check.py` | **41 of 41 safeguards caught**; source files restored |
| Real browser | `python tools/smoke_browser.py` against the app served locally (key masked) | **18 of 18 checks passed**, no JavaScript errors, no horizontal scrolling at 390 px |
| Demo path, timed | the same run: Try Sample Invoices → Approve & Post → accounting records → problem invoice blocked | **12.3 s** for a scripted browser (18.2 s and 20.6 s in earlier runs). A machine's time, not a measurement of people: the two-minute and ten-second targets have not been tested with users |
| Confidentiality, with the maintainer's private denylist | `python tools/confidentiality_scan.py --denylist <private> --require-denylist` | 262 publishable files, 0 findings |
| Secrets | `python tools/confidentiality_scan.py` | 0 findings |

No AI request was made: the app ran with the key masked, and development AI spend is unchanged at USD 0.070781.

## 2026-12-13: minimal three-page tool (local, Windows 11, Python 3.12.4, Streamlit 1.67.0)

DEC-055 on branch `redesign/simplified-ui`; checkpoint tag `pre-minimal-85bfc6f`.

| Check | Command | Result |
|---|---|---|
| Full test suite | `python -m pytest -q` | **669 passed, 0 failed, 0 skipped** in 186 s. Against the 660 of the five-page redesign: `tests/app/test_app_pages.py` 27 → 26 (rewritten for three pages, the floating assistant, batch history, empty sessions and the swept-workspace case); `tests/integration/test_reference_session.py` new, 9; `tests/app/test_ui_text.py` 6 → 7 (the stylesheet survives the page sanitizer). The engine tests that rely on the synthetic history run on the history fixture with their assertions unchanged |
| Mutation check | `python tools/mutation_check.py` | **41 of 41 safeguards caught**; source files restored |
| Real browser | `python tools/smoke_browser.py` against the app served locally (key masked) | **22 of 22 checks passed**: three pages each empty at first, the assistant on every page, upload → details → Approve & Post → reconciled reports, a blocked problem invoice, two batches in the history, a new tab, a second visitor and a reload each empty, no JavaScript errors, no horizontal scrolling at 390 px. The first run had 21 of 22: the script read the details panel before its checks were drawn; it now waits for them, with the same assertion |
| Upload to posted, timed | the same run | **6.8 s** for a scripted browser; not a measurement of people |
| Confidentiality, with the maintainer's private denylist | `python tools/confidentiality_scan.py --denylist <private> --require-denylist` | 262 publishable files, 0 findings |
| Secrets | `python tools/confidentiality_scan.py` | 0 findings |

No AI request was made: the app ran with the key masked, only recorded extractions were replayed, and development
AI spend is unchanged at USD 0.070781. Live AI extraction of new documents was not tested.

## 2026-12-13: four pages, Dashboard overview (local, Windows 11, Python 3.12.4, Streamlit 1.67.0)

DEC-056 on branch `redesign/simplified-ui`; checkpoint tag `pre-four-pages-04f9103`.

| Check | Command | Result |
|---|---|---|
| Full test suite | `python -m pytest -q` | **673 passed, 0 failed, 0 skipped**. Against 669: `tests/app/test_app_pages.py` 26 → 30 (four pages; the Dashboard empty with every amount $0.00, counting processed invoices without moving a balance, following a posting and agreeing with the report functions; the parametrized page tests now include Upload Invoices); its Upload Invoices button is checked in the routed-entry test |
| Mutation check | `python tools/mutation_check.py` | **41 of 41 safeguards caught**; source files restored |
| Real browser | `python tools/smoke_browser.py` against the app served locally (key masked) | **26 of 26 checks passed**, no JavaScript errors, no horizontal scrolling at 390 px. A first run had 25 of 26: the reload check waited for the Invoice Records empty text while the script was on the Dashboard; it now checks that the Dashboard is back to $0.00 after the reload |
| Upload to posted, timed | the same run | **6.1 s** for a scripted browser; not a measurement of people |
| Confidentiality, with the maintainer's private denylist | `python tools/confidentiality_scan.py --denylist <private> --require-denylist` | 262 publishable files, 0 findings |

No AI request was made; development AI spend is unchanged at USD 0.070781.

## 2026-12-13: live extraction of newly uploaded invoices (local, Windows 11, Python 3.12.4, Streamlit 1.67.0)

DEC-057 on branch `redesign/simplified-ui`.

| Check | Command | Result |
|---|---|---|
| Full test suite | `python -m pytest -q` | **730 passed, 0 failed, 0 skipped** (673 before: C2PA intake 5, new vendors and recommendation 30, absent references 8, live-AI reasons 10, development guard chaining 1, assistant routing 2, unavailable-AI and document-problem pages 1) |
| Mutation check | `python tools/mutation_check.py` | **46 of 46 safeguards caught** (5 new: M42–M46); source files restored |
| Confidentiality, with the maintainer's private denylist | `python tools/confidentiality_scan.py --denylist <private> --require-denylist` | 266 publishable files, 0 findings |
| **Live**, service level | three previously unseen PDFs (a service invoice, an equipment invoice, a copy of the first), live AI, run cap USD 0.10 chained with the development budget | all three `extracted` (`fresh_ai`) with the printed vendor, number, dates, lines and totals; USD 0.003475 |
| **Live**, real browser | the same three PDFs uploaded through Upload Invoices on the local server (live AI on, key read by path) | read by AI; the arithmetic mismatch on the equipment invoice (subtotal 1,450.00, total 1,650.00) and its unknown PO reported as such; the copy flagged as a possible duplicate; the AI recommended 6310 Audit & Accounting Fees / FIN for the new vendor; after registration the first invoice was approved and posted (JE 6310 Dr 3,000.00 / 2000 Cr 3,000.00), held for payment until Treasury verified the bank details, then paid; the copy was rejected as a duplicate; Dashboard, Invoice Records and Accounting & Reports showed the entries, balanced and reconciled; the assistant named the remaining exception and its failing checks |

The first live browser run exposed two defects, fixed before the final run: the model returned an account as
"6310 Audit" (now read by its leading code, which must still be one of the listed accounts), and a question about
invoices needing attention was answered about the open invoice only. Development AI spend for this work: USD
0.026211 (all live runs together, including the ones that exposed those defects); lifetime development spend
USD 0.096992 of 3.00.

## 2026-12-13: public release of the four-page app (local Windows 11, GitHub Actions, Streamlit Community Cloud)

DEC-054 to DEC-057 merged into `main` by fast-forward (84f91a8, pull request #1). Rollback checkpoint: tag `v1.0.0`
and branch `rollback/v1.0.0` at a6854a3, the previous `main`.

| Check | Command | Result |
|---|---|---|
| Full test suite, clean clone of the branch | `python -m pytest -q` | **730 passed, 0 failed, 0 skipped** |
| Mutation check, clean clone | `python tools/mutation_check.py` | **46 of 46 safeguards caught**; source files restored |
| Confidentiality, with the maintainer's private denylist | `python tools/confidentiality_scan.py [--history] --denylist <private> --require-denylist` | 266 publishable files and 402 history blobs, 0 findings |
| Secrets | `python tools/confidentiality_scan.py [--history]` | 0 findings |
| Dependency audit | `pip-audit -r requirements.txt` | no known vulnerabilities |
| GitHub Actions | `.github/workflows/ci.yml` on the branch, the pull request and `main` (Linux, Python 3.12.16) | success: 730 passed, both scans 0 findings, pip-audit clean, 46 of 46 |
| **Live**, local real browser | four never-seen invoices with fictional vendors (two PDFs, a DOCX and an XLSX), uploaded through Upload Invoices; live AI with the development budget chained | all four read by AI. The clean IT-services invoice passed 15 of 15 checks and was approved and posted (6250 Dr / 2000 Cr 2,640.00; subledger reconciled). The vendor missing from the master was blocked from posting. The request to send payments to a new bank account could be posted but was held for payment until Treasury verifies it. The DOCX whose total is labelled only "Amount due" was LOW confidence and blocked from posting, by design. USD 0.003842 |
| Public deployment, real browser | `python tools/smoke_browser.py --url https://ap-intelligence.streamlit.app/~/+/` | **26 of 26 checks passed** (new sessions, a second visitor and a reload each empty; upload to posted 7.1 s; no JavaScript errors; phone layout). The first run stopped at the third check: the tool compared the whole URL path and did not allow for Community Cloud's `~/+/` prefix. The tool now strips it |
| Public deployment, new uploads | the same four invoices uploaded at https://ap-intelligence.streamlit.app | not processed. The deployment has no API key configured, and each file was reported as "Live invoice extraction is currently unavailable. No API key is configured for this server (missing credentials)." Nothing was replayed or invented for them |
