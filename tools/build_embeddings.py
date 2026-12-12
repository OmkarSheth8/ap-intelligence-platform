"""Embed the assistant's knowledge corpus (development step; paid, budgeted, authorized).

    python tools/build_embeddings.py                       # plan only: chunks, tokens, cost (sends nothing)
    python tools/build_embeddings.py --allow-api --budget-usd 0.05

Writes data/embeddings/corpus.npy (float32, one row per chunk) and manifest.json (model, dimensions, corpus
SHA-256, chunk IDs, tokens, cost). The app uses them only when the manifest matches the corpus exactly. Every call
is bounded by the run budget and the lifetime development cap (APFI_DEV_SPEND_LEDGER).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from apfi.assistant.corpus import build_corpus, corpus_sha256  # noqa: E402
from apfi.money import spending_limit  # noqa: E402
from apfi.providers.openai_responses import (  # noqa: E402
    POSSIBLY_BILLED, OpenAIEmbeddings, credential_status, dotenv_path, make_client,
)
from apfi.providers.pricing import booked_cost, worst_case_usd  # noqa: E402
from apfi.security.spend import GuardChain, SpendGuard  # noqa: E402
from apfi.settings import load_settings  # noqa: E402

BATCH = 64


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--allow-api", action="store_true")
    parser.add_argument("--budget-usd")
    args = parser.parse_args()
    loaded = load_settings(ROOT)
    s = loaded.settings
    spec = s.ai.models.embedding
    price = s.ai.price(spec.id)
    chunks = build_corpus(loaded.path(s.paths.policies_dir), loaded.path(s.paths.company_dir))
    texts = [f"{c.citation}\n{c.text}" for c in chunks]
    tokens = sum(len(t) for t in texts) // 3 + 8 * len(texts)
    worst = (worst_case_usd(price, tokens * 2, 0) or Decimal("0")) * (s.ai.max_retries + 1)
    print(f"{len(chunks)} chunks, about {tokens:,} tokens; worst case USD {worst:.6f} (model {spec.id}, "
          f"{spec.dimensions} dimensions); corpus {corpus_sha256(chunks)[:12]}")
    if not args.allow_api:
        print("plan only: nothing was sent (pass --allow-api and --budget-usd to embed)")
        return 0
    budget = spending_limit(args.budget_usd)
    if not credential_status(s.ai.api_key_env_var, dotenv_path(ROOT)).present:
        raise SystemExit("no API key is configured; nothing was sent")
    ledger = os.environ.get(s.development.spend_ledger_env_var)
    dev = SpendGuard(Path(ledger) if ledger else None, s.development.lifetime_budget_usd, label="development")
    if dev.status().problem:
        raise SystemExit(f"development spending ledger: {dev.status().problem}; nothing was sent")
    embedder = OpenAIEmbeddings(s.ai, spec, client=make_client(s.ai, dotenv_path(ROOT)))
    vectors: list[tuple[float, ...]] = []
    booked_total, reported = Decimal("0"), 0
    with tempfile.TemporaryDirectory() as tmp:
        guard = GuardChain(SpendGuard(Path(tmp) / "run.db", budget, label="this run"), dev)
        for start in range(0, len(texts), BATCH):
            part = texts[start:start + BATCH]
            part_tokens = sum(len(t) for t in part) // 3 + 8 * len(part)
            per_attempt = worst_case_usd(price, part_tokens * 2, 0)
            reservation = guard.reserve(per_attempt * (s.ai.max_retries + 1), "corpus embeddings")
            if reservation is None:
                raise SystemExit("the budget does not allow the next batch; nothing written")
            result = None
            try:
                result = embedder.embed(part)
            finally:
                booked = guard.settle(reservation, booked_cost(price, result.attempts, per_attempt, POSSIBLY_BILLED)
                                      if result is not None else None)
                booked_total += booked
            if result.status != "ok":
                raise SystemExit(f"embedding failed: {result.detail}; nothing written")
            reported += result.input_tokens or 0
            vectors.extend(result.vectors)
    out = loaded.path(s.paths.embeddings_dir)
    out.mkdir(parents=True, exist_ok=True)
    np.save(out / "corpus.npy", np.asarray(vectors, dtype=np.float32), allow_pickle=False)
    manifest = {"model": spec.id, "dimensions": spec.dimensions, "corpus_sha256": corpus_sha256(chunks),
                "chunk_ids": [c.chunk_id for c in chunks], "input_tokens": reported,
                "booked_usd": str(booked_total), "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    (out / "manifest.json").write_bytes((json.dumps(manifest, indent=1) + "\n").encode("utf-8"))
    print(f"embedded {len(vectors)} chunks; {reported:,} tokens reported; booked USD {booked_total:.6f}; "
          f"lifetime remaining USD {dev.status().remaining}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
