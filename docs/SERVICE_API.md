# Service API and CLI

The Streamlit pages and the command line use one facade, `apfi.services`. Integrations (an ERP connector, a
batch job, a REST layer) would call the same methods; none of them would need page code.

## Environment and Session

```python
from apfi.services import Environment, Session
from apfi.accounting.journal import Actor

env = Environment.load()                  # settings, policy, recorded extractions, seeded template (shared, read-only)
s = Session.start(env)                    # a private ledger copied from the template
clerk = Actor("ap_clerk", "Jordan Ellis")

results = s.process_samples(actor=clerk)                  # recorded extractions: no cost
doc = results[0].doc_id
s.approve(doc, actor=Actor("ap_manager", "Priya Natarajan"))
je_id = s.post(doc, actor=Actor("controller", "Elena Brooks"))
s.pay([doc], actor=Actor("treasury", "Grace Liu"))
print([r.reconciled for r in s.reconciliations()])        # [True, True, True, True]
s.end()                                                   # delete the workspace
```

| Method | Purpose |
|---|---|
| `Environment.load(root=None, *, history=False)` | Load settings, policy and recorded extractions; build or reuse the seeded template (keyed on data, schema, seeding code and kind). The default template holds reference data only, so a session starts empty; `history=True` adds the synthetic year of invoices, entries and payments (a test fixture) |
| `Session.start(env)` / `Session.resume(env, session_id)` | Create a private workspace / reopen one (the id must be 32 hex characters; anything else returns `None`) |
| `reset()` / `end()` | Restore the seeded books and discard uploads / delete the workspace |
| `process_files(files, actor, origin, mode, allow_api, provider, guard, on_progress)` | Intake, extraction (cache first; paid only with `allow_api`, a provider and a guard), validation, coding, holds, routing |
| `process_samples(names=None, actor)` | The bundled sample invoices from their recordings |
| `revalidate(doc_id)` / `evaluation(doc_id)` | Run the controls again and record them / evaluate read-only |
| `correct(doc_id, field, value, reason, evidence, actor, department=None)` | A recorded correction followed by revalidation |
| `approve`, `reject`, `post`, `release_payment_hold`, `pay`, `reverse`, `set_period` | Lifecycle actions; each is one transaction checked by the database |
| `reconciliations`, `trial_balance`, `balance_sheet`, `income_statement`, `cash_flow`, `ap_aging`, `pipeline`, `vendor_analysis`, `department_analysis`, `risk_summary`, `drill_down(account)` | Reports, through a read-only connection |
| `connection()` / `reader()` | A read-write connection (actions) / a read-only connection (everything else) |

Actions raise `WorkflowError` with a plain-English message when the workflow or the database refuses them (for
example, approving above one's limit, posting with a hold, paying a held invoice).

## Command line

`python -m apfi.cli <command>` (or `apfi` when installed):

| Command | What it does | Cost |
|---|---|---|
| `doctor` | Configuration, data, template and key-presence checks | none |
| `seed --out PATH` | Build a seeded ledger file | none |
| `plan --input PATH` | Intake checks and a cost estimate for a file or folder | none (sends nothing) |
| `process [--input PATH] [--keep]` | Process files in a temporary session from recorded extractions | none |
| `record --input PATH --allow-api --budget-usd N` | Record extractions with live calls (development) | within the budget and the lifetime development cap |
| `spend` | Development spending status | none |

Development tools in `tools/`: `generate_company_data.py`, `validate_company_data.py`,
`generate_sample_invoices.py`, `build_embeddings.py`, `evaluate.py`, `mutation_check.py`,
`confidentiality_scan.py`.
