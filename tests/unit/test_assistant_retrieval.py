"""The knowledge corpus and hybrid retrieval."""

from __future__ import annotations

import pytest

import json
import shutil

import numpy as np

from apfi.assistant.corpus import build_corpus, corpus_sha256
from apfi.assistant.index import KnowledgeIndex, VectorStore, load_index, tokenize


def _corpus(root):
    return build_corpus(root / "data" / "policies", root / "data" / "company")


def test_the_corpus_is_deterministic_with_unique_ids(root):
    a, b = _corpus(root), _corpus(root)
    assert corpus_sha256(a) == corpus_sha256(b)
    assert len({c.chunk_id for c in a}) == len(a)
    assert {c.doc_type for c in a} == {"policy", "vendor", "purchase_order", "contract"}


def test_every_policy_section_is_a_chunk_with_a_citation(root):
    policy = [c for c in _corpus(root) if c.doc_type == "policy"]
    assert any(c.citation.startswith("POL-AP §8 (Duplicate invoices)") for c in policy)
    assert all(c.effective and c.citation.startswith(c.doc_id) for c in policy)


def test_the_committed_embeddings_match_the_corpus(settings):
    index = load_index(settings)
    assert index.vector_status == "ready"
    assert index.vectors.matrix.shape == (len(index.chunks), settings.settings.ai.models.embedding.dimensions)


def test_stale_embeddings_are_never_used(root, settings, tmp_path):
    chunks = _corpus(root)
    folder = tmp_path / "emb"
    shutil.copytree(root / "data" / "embeddings", folder)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    manifest["corpus_sha256"] = "0" * 64
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    store = VectorStore(folder, chunks, model=manifest["model"], dimensions=manifest["dimensions"])
    assert not store.ready and "stale" in store.status


def test_lexical_retrieval_finds_the_duplicate_policy(root):
    index = KnowledgeIndex(_corpus(root))
    hits = index.search("what counts as a duplicate invoice", k=3, doc_types=("policy",))
    assert hits[0].chunk.chunk_id == "POL-AP#8"


def test_filters_narrow_by_type_and_entity(root):
    index = KnowledgeIndex(_corpus(root))
    hits = index.search("purchase order housing", k=5, doc_types=("purchase_order",))
    assert hits and all(h.chunk.doc_type == "purchase_order" for h in hits)
    hits = index.search("vendor", k=5, entities=("VND-0101",))
    assert hits and all("VND-0101" in h.chunk.entities for h in hits)


def test_vector_ranking_is_fused_with_lexical(root, settings):
    index = load_index(settings)
    target = next(i for i, c in enumerate(index.chunks) if c.chunk_id == "POL-VND#4")
    hits = index.search("zzz unrelated words", k=3, query_vector=index.vectors.matrix[target])
    assert hits[0].chunk.chunk_id == "POL-VND#4" and hits[0].vector_rank == 1 and hits[0].lexical_rank is None


def test_tokenize_splits_identifiers():
    assert {"po-2026-0415", "0415"} <= set(tokenize("PO-2026-0415"))
    assert "the" not in tokenize("the policy")


def test_each_retrieval_mode_ranks_as_named(root, settings):
    index = load_index(settings)
    target = next(i for i, c in enumerate(index.chunks) if c.chunk_id == "POL-VND#4")
    vector = index.vectors.matrix[target]
    assert index.search("zzz unrelated words", k=3, query_vector=vector, mode="vector")[0].chunk.chunk_id == "POL-VND#4"
    # lexical ignores the vector entirely
    assert index.search("zzz unrelated words", k=3, query_vector=vector, mode="lexical") == []
    with pytest.raises(ValueError):
        index.search("duplicate", mode="semantic")


def test_without_a_query_vector_every_mode_ranks_lexically(root):
    index = KnowledgeIndex(_corpus(root))
    ids = {m: [h.chunk.chunk_id for h in index.search("duplicate invoice", k=4, mode=m)]
           for m in ("lexical", "vector", "hybrid")}
    assert ids["lexical"] == ids["vector"] == ids["hybrid"] and ids["lexical"][0] == "POL-AP#8"


@pytest.mark.parametrize("mode", ["lexical", "vector", "hybrid"])
def test_a_record_named_by_its_exact_id_comes_first(root, settings, mode):
    index = load_index(settings)
    other = next(i for i, c in enumerate(index.chunks) if c.chunk_id == "POL-AP#8")
    hits = index.search("what was ordered on po-2026-0412 and VND-0105?", k=4, mode=mode,
                        query_vector=index.vectors.matrix[other])      # a vector pointing somewhere else
    assert [h.chunk.chunk_id for h in hits[:2]] == ["PO-2026-0412", "VND-0105"]
    assert len({h.chunk.chunk_id for h in hits}) == len(hits)


def test_an_identifier_is_matched_whole_and_never_invented(root):
    index = KnowledgeIndex(_corpus(root))
    assert all(h.chunk.chunk_id != "PO-2026-0412" for h in index.search("PO-2026-04125", k=4))
    assert all(h.chunk.chunk_id != "PO-2026-0303" for h in index.search("Is PO-2026-0303 open?", k=4))
    assert all(h.chunk.doc_type != "policy" or h.lexical_rank for h in index.search("POL-AP#8", k=4))
