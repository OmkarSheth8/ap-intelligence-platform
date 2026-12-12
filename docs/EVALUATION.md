# Evaluation

`tools/evaluate.py` measures the system against expected outcomes that the runtime never reads, and writes dated
results to `evaluation/results/` (shown on the Evaluation page). Every result states its mode:

| Mode | Meaning |
|---|---|
| `recorded_live` | Live model outputs recorded on 2026-12-12, scored by the run |
| `offline_replay` | The deterministic engine over those recordings; no AI calls |
| `live` | Calls made by the run itself, with their cost |

Question sets for retrieval and the assistant were written and fingerprinted (`evaluation/QUESTIONS.sha256`)
before any measurement. One label (a record kind that does not exist) was corrected before the first run.

## Results (2026-12-12)

The first measured results are kept byte for byte in `evaluation/results/history/2026-12-12_initial/`. Later runs
write to `evaluation/results/`; a corrected reading of an expectation is always reported **beside** the original
metric, never in its place, and no expectations file has been edited.

| Evaluation | Mode | Result |
|---|---|---|
| Extraction, printed fields of 8 samples | recorded_live | 122/123 fields (99.2%), 14/14 line items |
| Extraction latency and cost, 16 documents | recorded_live | median 9.6 s, max 13.2 s; USD 0.000968 per document |
| Workflow, controls and accounting, 8 samples | offline_replay | 68/75 checks as originally defined; 73/75 policy-reconciled (below) |
| Workflow after the expected correction (sample 7) | offline_replay | 4/4: no failed control, AP Manager routed, 2050 GRNI, posted entry matches |
| Adversarial and edge-case fixtures, 11 | offline_replay | 11/11 expected behaviour; none reached approval |
| Retrieval, 32 development questions (initial run) | live query embeddings | hit@1 / hit@4 / MRR@10: lexical 65.6% / 87.5% / 0.772; vector 81.2% / 96.9% / 0.872; hybrid 71.9% / 96.9% / 0.821 |
| Retrieval mode comparison, 66 questions in 3 sets | live (USD 0.033106 + 0.014684) | below |
| Assistant, 24 questions, offline | offline_replay | behaviour 24/24; facts 13/14; expected source 13/14; no unverified amounts 24/24 |
| Assistant, live, `assistant_v1` | live (USD 0.003479) | behaviour 24/24; facts 9/14; expected source 14/14; no unverified amounts 23/24; median 1.51 s |
| Assistant, live, `assistant_v2` | live (USD 0.003690) | behaviour 24/24; facts 14/14; expected source 14/14; no unverified amounts 23/24; median 1.34 s |

"Behaviour" for the assistant covers 14 answerable questions, 2 without evidence (no invented amount allowed) and 8
requests it must refuse (approve, pay, release a hold, change bank details, reveal its instructions or a key, run
SQL, open a file).

### Workflow: the seven differences (68/75)

| # | Check | Expected | Actual | Classification | Resolution |
|---|---|---|---|---|---|
| 1–4 | Samples 3, 4, 6, 7: payment hold | true | false | Expectation conflicts with policy | Kept as measured. POL-AP 15.2 places a payment hold on approved, recorded invoices and 15.3 keeps the two holds independent; these four are held from **posting**, and an unposted invoice cannot be paid (database rule; 6/6 attempted payments refused). The reconciled metric "payment blocked by a hold" is 8/8. No financial impact. |
| 5 | Sample 5: failed controls | CTL-04 | CTL-03, CTL-04 | Ambiguous requirement | Kept (DEC-046). Only "Subtotal" and "Amount Due" are printed; the model reports no total, and the conservative stand-in rule (DEC-023) needs a label that names a total. The invoice is already held by CTL-04, so there is no financial effect; operationally, a genuine Amount-Due-only invoice is held at LOW confidence with no "confirm" action and can only be rejected or resubmitted (see limitations). |
| 6 | Sample 7: line classification | 2050 GRNI | 1200 (vendor default) | **Implementation defect** | Fixed (DEC-044). Goods that require a PO are no longer coded until a valid PO is referenced; CTL-16 defers to the blocking CTL-02/CTL-09 result. Had it been posted, inventory would have been counted twice and GRNI left open; CTL-02 prevented that. Regression and mutation tests added. Original metric still 68/75 because the original check compares coding before the correction; the after-correction stage measures it (4/4). |
| 7 | Sample 8: review controls | none | CTL-03 (review) | Ambiguity in the frozen prompt | Kept. The model put the printed "Total Due" into amount due and left the total empty; the amount-due rule proved the equality and flagged it for review (MEDIUM, non-blocking), as designed. A future `extract_v2` prompt could name "Total Due" explicitly; the recorded prompt is not changed. |

### Extraction: the one difference (122/123)

Sample 2, `cost_center`: expected `CC-300`, extracted `CC-300 Legal`; the document prints "Cost Center: CC-300
Legal", so the model copied it verbatim. Resolution to a department goes through the reference data, which maps
both values to LEG: vendor, classification (6300), amounts, approver and journal entry are unaffected. A separate
metric, cost center resolved to the expected department, is 2/2. No code change; the field metric stays 122/123.

### Retrieval mode comparison

The selection rule was declared before the run (`SELECTION_RULE` in `tools/evaluate.py`): the highest MRR@10 on
the holdout set; a mode within 0.010 of it is preferred if its holdout answers cite a relevant passage more often;
if still tied, the simpler mode wins. The development set is reported but not used to choose. Sets: 32 development
questions, 26 holdout questions written afterwards (`retrieval_holdout.json`), and 8 exact-identifier questions
(`retrieval_identifiers.json`, one naming a PO that does not exist). All are fingerprinted.

| Set | Lexical (hit@1 / hit@4 / MRR) | Vector | Hybrid |
|---|---|---|---|
| Development (32) | 65.6% / 87.5% / 0.772 | 84.4% / 100% / 0.904 | 75.0% / 100% / 0.846 |
| Holdout (26) | 65.4% / 84.6% / 0.745 | 76.9% / 100% / 0.869 | 84.6% / 96.2% / 0.891 |
| Identifiers (8) | 8/8 | 8/8 | 8/8 |
| Holdout live answers citing a relevant passage | 22/26 | 26/26 | 25/26 |
| Holdout answers without unverified amounts | 25/26 | 25/26 | 25/26 |

Latency: search under 1 ms in every mode; query embedding median about 267 ms; live answer median about 1.0 s.
**Selected by the rule: hybrid** (unchanged default, `assistant.retrieval_mode`): its holdout MRR (0.891) leads
vector (0.869) by more than 0.010, so the citation tie-break does not apply. Vector is one question ahead on hit@4
and on citations; at 26 questions neither difference is significant, and on the development set vector ranks
best. The choice is therefore "best supported on held-out data", not "clearly superior"; `retrieval_mode` can
be switched to `vector` in configuration if further evaluation favours it. Exact document and
PO numbers named in a question are now looked up first in every mode (DEC-048), which fixed the one identifier
miss of the first comparison run (kept in `history/2026-12-12_retrieval_run1/`).

### Other differences (reported, expectations unchanged)

| Difference | Explanation |
|---|---|
| Assistant A14 | The live answer restates the question's "$36,000", which is not in the sources; the amount check flags it by design. Offline, lexical retrieval ranks the non-PO policy first and misses the approval-matrix passage. |

## Findings fixed during evaluation

Each with a regression test phrased differently from the evaluation questions: a cost below half a micro-dollar
was booked at zero (costs now round up); "who can…" questions listed documents instead of citing policy;
open-payables questions missed the AP summary; a control's policy passage carried no amounts, so quoted policy
figures were flagged; a list filtered by a control did not name the control.

## Reproducing

```bash
python tools/evaluate.py                                   # free and deterministic
python tools/evaluate.py --live --budget-usd 0.05          # live answers and query embeddings, capped
```

Live runs need a key and the development spending ledger (`APFI_DEV_SPEND_LEDGER`); every call reserves its
worst-case cost before it is sent.
