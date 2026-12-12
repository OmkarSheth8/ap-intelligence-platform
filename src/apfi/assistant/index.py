"""Hybrid retrieval over the corpus: BM25 (lexical) and cosine similarity (embeddings), fused by reciprocal rank.

The corpus embeddings are computed once by ``tools/build_embeddings.py`` (a paid, budgeted development step) and
committed as ``data/embeddings/corpus.npy`` with ``manifest.json`` (model, dimensions, corpus SHA-256, chunk IDs).
They are used only when the manifest matches the current corpus exactly; otherwise retrieval is lexical only and
says so (``vector_status``). A query is embedded at question time only when live AI is allowed; without it,
retrieval is lexical only.

Filters narrow the candidates before ranking: document types (policy, vendor, purchase_order, contract) and
entity IDs (a vendor, PO or policy document).
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from apfi.assistant.corpus import Chunk, build_corpus, corpus_sha256

RRF_K = 60
RETRIEVAL_MODES = ("lexical", "vector", "hybrid")
_TOKEN = re.compile(r"[a-z0-9]+(?:[-.][a-z0-9]+)*")
_STOP = frozenset("a an and are as at be by for from has have how i in is it its of on or that the this to was "
                  "what when where which who why will with does do can should my our we you".split())


def tokenize(text: str) -> list[str]:
    tokens = []
    for token in _TOKEN.findall((text or "").lower()):
        if token in _STOP:
            continue
        tokens.append(token)
        if "-" in token or "." in token:                 # "po-2026-0415" also matches "0415"; "4.1" matches "4"
            tokens.extend(t for t in re.split(r"[-.]", token) if t and t not in _STOP)
    return tokens


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float
    lexical_rank: int | None
    vector_rank: int | None


class BM25:
    def __init__(self, documents: list[list[str]], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1, self.b = k1, b
        self.docs = [Counter(d) for d in documents]
        self.lengths = [len(d) for d in documents]
        self.avg = (sum(self.lengths) / len(self.lengths)) if self.lengths else 0.0
        df: Counter = Counter()
        for d in self.docs:
            df.update(d.keys())
        n = len(documents)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: list[str]) -> list[float]:
        out = []
        for doc, length in zip(self.docs, self.lengths):
            s = 0.0
            for term in query:
                f = doc.get(term)
                if f:
                    s += self.idf[term] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * length / self.avg))
            out.append(s)
        return out


class VectorStore:
    """The committed corpus embeddings, used only when they match the corpus exactly."""

    def __init__(self, folder: Path, chunks: list[Chunk], *, model: str, dimensions: int) -> None:
        self.matrix: np.ndarray | None = None
        self.status = "not built"
        manifest_path, matrix_path = Path(folder) / "manifest.json", Path(folder) / "corpus.npy"
        if not manifest_path.is_file() or not matrix_path.is_file():
            return
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        expected = {"model": model, "dimensions": dimensions, "corpus_sha256": corpus_sha256(chunks),
                    "chunk_ids": [c.chunk_id for c in chunks]}
        stale = [k for k, v in expected.items() if manifest.get(k) != v]
        if stale:
            self.status = f"stale ({', '.join(stale)} changed); lexical retrieval only"
            return
        matrix = np.load(matrix_path, allow_pickle=False)
        if matrix.shape != (len(chunks), dimensions):
            self.status = f"stale (shape {matrix.shape}); lexical retrieval only"
            return
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        self.matrix = (matrix / np.where(norms == 0, 1, norms)).astype(np.float32)
        self.status = "ready"
        self.manifest = manifest

    @property
    def ready(self) -> bool:
        return self.matrix is not None

    def similarities(self, vector) -> np.ndarray:
        q = np.asarray(vector, dtype=np.float32)
        norm = float(np.linalg.norm(q))
        return self.matrix @ (q / norm if norm else q)


class KnowledgeIndex:
    def __init__(self, chunks: list[Chunk], vectors: VectorStore | None = None) -> None:
        self.chunks = chunks
        self.by_id = {c.chunk_id: c for c in chunks}
        self.bm25 = BM25([tokenize(f"{c.title} {c.citation} {c.text} {' '.join(c.entities)}") for c in chunks])
        self.vectors = vectors

    @property
    def vector_status(self) -> str:
        return self.vectors.status if self.vectors is not None else "not configured"

    def _eligible(self, doc_types, entities) -> list[int]:
        out = []
        for i, c in enumerate(self.chunks):
            if doc_types and c.doc_type not in doc_types:
                continue
            if entities and not set(entities) & set(c.entities):
                continue
            out.append(i)
        return out

    def search(self, query: str, *, k: int = 5, doc_types: tuple[str, ...] | None = None,
               entities: tuple[str, ...] | None = None, query_vector=None, mode: str = "hybrid") -> list[Hit]:
        """The ``k`` best chunks. ``mode``: ``lexical`` (BM25), ``vector`` (cosine over the committed vectors) or
        ``hybrid`` (reciprocal-rank fusion of both). Without a usable query vector every mode ranks lexically.

        A record named by its exact identifier (a vendor, PO or contract ID printed in the query) comes first in
        every mode: an identifier is a lookup, not a similarity, and embeddings rank near-identical cards
        (dozens of POs) almost at random."""
        if mode not in RETRIEVAL_MODES:
            raise ValueError(f"unknown retrieval mode {mode!r}")
        eligible = self._eligible(doc_types, entities)
        if not eligible:
            return []
        named = self._named(query, eligible)
        ranked = self._ranked(query, eligible, k + len(named), query_vector, mode)
        pinned = [Hit(self.chunks[i], float("inf"), None, None) for i in named]
        return (pinned + [h for h in ranked if h.chunk.chunk_id not in {c.chunk.chunk_id for c in pinned}])[:k]

    def _named(self, query: str, eligible: list[int]) -> list[int]:
        """Record chunks (not policy passages) whose own ID is printed in the query, in the order printed."""
        upper = query.upper()
        found = []
        for i in eligible:
            c = self.chunks[i]
            if c.doc_type == "policy":
                continue
            match = re.search(rf"(?<![A-Z0-9-]){re.escape(c.chunk_id.upper())}(?![0-9A-Z])", upper)
            if match:
                found.append((match.start(), i))
        return [i for _, i in sorted(found)]

    def _ranked(self, query: str, eligible: list[int], k: int, query_vector, mode: str) -> list[Hit]:
        usable = query_vector is not None and self.vectors is not None and self.vectors.ready
        if mode == "vector" and usable:
            sims = self.vectors.similarities(query_vector)
            order = sorted(eligible, key=lambda i: (-float(sims[i]), i))[:k]
            return [Hit(self.chunks[i], float(sims[i]), None, r) for r, i in enumerate(order, start=1)]
        if mode == "lexical":
            query_vector = None
        lexical = self.bm25.scores(tokenize(query))
        lex_order = [i for i in sorted(eligible, key=lambda i: -lexical[i]) if lexical[i] > 0]
        lex_rank = {i: r for r, i in enumerate(lex_order, start=1)}
        vec_rank: dict[int, int] = {}
        if query_vector is not None and self.vectors is not None and self.vectors.ready:
            sims = self.vectors.similarities(query_vector)
            vec_order = sorted(eligible, key=lambda i: -float(sims[i]))
            vec_rank = {i: r for r, i in enumerate(vec_order[: max(k * 4, 20)], start=1)}
        fused: dict[int, float] = {}
        for ranks in (lex_rank, vec_rank):
            for i, r in ranks.items():
                fused[i] = fused.get(i, 0.0) + 1.0 / (RRF_K + r)
        order = sorted(fused, key=lambda i: (-fused[i], i))[:k]
        return [Hit(self.chunks[i], fused[i], lex_rank.get(i), vec_rank.get(i)) for i in order]


def load_index(loaded) -> KnowledgeIndex:
    """The corpus of this installation with its committed embeddings (when they match)."""
    paths, spec = loaded.settings.paths, loaded.settings.ai.models.embedding
    chunks = build_corpus(loaded.path(paths.policies_dir), loaded.path(paths.company_dir))
    vectors = VectorStore(loaded.path(paths.embeddings_dir), chunks, model=spec.id, dimensions=spec.dimensions or 0)
    return KnowledgeIndex(chunks, vectors)
