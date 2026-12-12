# AI and retrieval

AI is used in exactly three places. In every one the model **reads or explains**; it never decides an outcome,
writes to the ledger or chooses an accounting treatment.

| Use | Model | Output | Who decides |
|---|---|---|---|
| Invoice extraction | `gpt-6-luna` (Responses API, strict JSON schema, `store=false`) | Printed facts only: numbers, dates, parties, lines, totals, references, verbatim evidence | Deterministic controls and coding |
| AI Financial Assistant and control explanations | `gpt-6-luna` (one structured call per question) | An explanation citing numbered records | Nobody: it is advisory and read-only |
| Retrieval | `text-embedding-3-small`, 512 dimensions | Vectors for the policy and master-data corpus (committed) and for a question | — |

Models, prices and limits are configuration (`config/settings.yaml`); a free metadata check confirms a model is
available before any paid recording.

## Extraction

```mermaid
flowchart LR
    F[File] --> I[Intake<br/>type, size, magic bytes,<br/>macros, encryption,<br/>active content, pages]
    I --> T[Page text with positions<br/>hidden-text facts]
    T --> C{Cache?<br/>recorded → session}
    C -- hit --> V
    C -- miss --> G[Spend guard:<br/>reserve worst case] --> M[Model: printed facts<br/>strict JSON schema] --> S[Settle cost] --> V
    V[Verification<br/>grounding · labels · arithmetic] --> K[Confidence<br/>HIGH / MEDIUM / LOW] --> R[Facts → controls]
```

- **Printed facts only.** The extraction schema has no fields for vendor IDs, GL accounts, departments, control
  outcomes or decisions. The model cannot supply an accounting classification because there is nowhere to put one.
- **Grounding.** Every key value must be found on the page it cites, next to a matching label; amounts and dates
  are compared as values, not strings. Arithmetic (extensions, subtotal, discount, tax, charges, total) is
  recomputed in `Decimal`.
- **Confidence is evidence, not opinion.** HIGH means every critical field is verified on its page; MEDIUM means
  the critical facts are verified but something needs a glance; LOW means a critical fact could not be verified.
  The model's own confidence is never an input. LOW never posts (CTL-03).
- **No text layer, no AI.** An image-only document is not sent to the model, because nothing it returned could be
  verified; it is routed to a person.
- **Word and Excel** are read by the application (no macros run, no links followed, hidden content flagged) and the
  model receives exactly the text the verification uses.
- **Recorded extractions.** The sample invoices and fixtures replay committed recordings keyed by document hash,
  model, prompt hash, schema hash and parameters, so the demo is free and deterministic. A changed prompt or schema
  invalidates them. The extraction prompt `extract_v1` is frozen.

## The AI Financial Assistant

```mermaid
flowchart TB
    Q[Question] --> SC{Refusal screen<br/>actions · secrets · instructions<br/>SQL/code · files}
    SC -- refused --> RF[Refusal, nothing read or sent]
    SC -- allowed --> RT[Deterministic routing]
    RT --> T1[Read-only ledger tools<br/>invoice · controls · journal · coding<br/>lists · AP summary · vendor balances · PO discrepancies]
    RT --> T2[Hybrid retrieval<br/>BM25 + vectors, RRF]
    T1 & T2 --> N[Numbered records S1…S8<br/>masked, length-bounded]
    N --> L{Live AI allowed?<br/>key · session limit · daily cap · rate}
    L -- yes --> M[One structured call<br/>kind · answer · source_ids]
    L -- no --> O[Offline answer from the same records]
    M --> CH[Checks: unknown citations dropped,<br/>Markdown links/images removed,<br/>amounts not in the sources flagged]
    CH & O --> A[Answer with sources]
```

- **No model-driven tool calls.** The router maps the question to predefined, parameterized, read-only queries;
  the model never chooses arguments and never sees SQL. The connection is opened read-only.
- **Records are untrusted data.** Invoice text inside a record may contain instructions; the prompt says so, the
  refusal screen runs before anything is read, and the answer is sanitized.
- **Citations are checked.** A cited ID that was not retrieved is dropped; an uncited answer is noted. Any amount
  in the answer that does not appear in its sources is listed under the answer.
- **Offline mode** answers from the same records with templates, so the app is fully usable without a key or
  after a cap is reached, with the same sources.
- **Prompt versions.** `assistant_v1` and `assistant_v2` are both kept with their measured results; v2 requires
  document and control IDs in every answer.

## Retrieval

- **Corpus.** 126 chunks: 37 policy sections (seven policies, split at numbered paragraphs when long) plus vendor,
  purchase-order and contract cards generated from the master data. Each chunk has a citation (for example
  "POL-AP §8 (Duplicate invoices)"), document type, entity IDs and an effective date.
- **Index.** BM25 for exact terms (document numbers, codes) and cosine similarity over committed embeddings,
  fused with reciprocal-rank fusion (k = 60). Metadata filters restrict by document type or entity. The committed
  vectors carry a manifest (model, dimensions, corpus SHA-256, chunk IDs); a stale index is refused and retrieval
  falls back to BM25.
- **Exact identifiers first.** A document, PO, vendor or contract ID named whole in the question pins that record's
  card to the top in every mode; an ID that does not exist pins nothing and is never invented (DEC-048).
- **Mode is configurable** (`assistant.retrieval_mode`: `hybrid`, `vector`, `lexical`). Hybrid was selected by a
  rule declared before measurement, on a holdout set written after development: holdout MRR 0.891 against vector
  0.869 and lexical 0.745; vector is one question ahead on hit@4 and on citations, a difference that 26 questions
  cannot separate. See [EVALUATION.md](EVALUATION.md).
