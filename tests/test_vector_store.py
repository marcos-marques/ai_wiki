"""Tests for the fallback VectorStore (Base_de_Conhecimento).

These exercise the in-memory backend, which is behaviourally equivalent to the
ChromaDB backend for the operations covered by task 7.1 but carries no native
dependency. They cover the ``add_chunks`` / ``is_empty`` / ``delete_by_document``
lifecycle plus the ``document_id`` metadata that makes selective removal
possible (R2.2, R2.7, R3.10).
"""

from __future__ import annotations

import pytest

from app.constants import SIMILARITY_THRESHOLD, TOP_K
from app.models.domain import ChunkRecord
from app.stores.vector_store import (
    InMemoryVectorStore,
    RetrievedChunk,
    VectorStore,
    _rank,
    cosine_similarity,
)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _chunk(
    chunk_id: str,
    document_id: str,
    *,
    text: str = "conteúdo do chunk",
    embedding: list[float] | None = None,
    document_name: str = "doc.txt",
) -> ChunkRecord:
    return ChunkRecord(
        chunk_id=chunk_id,
        document_id=document_id,
        document_name=document_name,
        text=text,
        embedding=embedding if embedding is not None else [1.0, 0.0, 0.0],
    )


@pytest.fixture()
def store() -> VectorStore:
    return InMemoryVectorStore()


# --------------------------------------------------------------------------- #
# is_empty transitions (R3.10)
# --------------------------------------------------------------------------- #
def test_is_empty_true_on_fresh_store(store: VectorStore):
    assert store.is_empty() is True


def test_is_empty_false_after_add(store: VectorStore):
    store.add_chunks([_chunk("c1", "doc-1")])
    assert store.is_empty() is False


def test_add_empty_list_is_noop(store: VectorStore):
    store.add_chunks([])
    assert store.is_empty() is True


def test_is_empty_true_again_after_removing_all(store: VectorStore):
    store.add_chunks([_chunk("c1", "doc-1"), _chunk("c2", "doc-1")])
    store.delete_by_document("doc-1")
    assert store.is_empty() is True


# --------------------------------------------------------------------------- #
# add_chunks (R2.2) — stores document_id metadata and is an idempotent upsert
# --------------------------------------------------------------------------- #
def test_add_chunks_persists_and_is_searchable(store: VectorStore):
    store.add_chunks([_chunk("c1", "doc-1", embedding=[1.0, 0.0])])

    results = store.search([1.0, 0.0])

    assert [r.chunk.chunk_id for r in results] == ["c1"]
    assert results[0].chunk.document_id == "doc-1"


def test_add_chunks_same_id_upserts_rather_than_duplicates(store: VectorStore):
    store.add_chunks([_chunk("c1", "doc-1", text="antigo")])
    store.add_chunks([_chunk("c1", "doc-1", text="novo")])

    results = store.search([1.0, 0.0, 0.0])

    assert len(results) == 1
    assert results[0].chunk.text == "novo"


def test_add_chunks_copies_records(store: VectorStore):
    original = _chunk("c1", "doc-1", text="original")
    store.add_chunks([original])

    # Mutating the caller's object must not change the stored record.
    original.text = "mutado"

    results = store.search([1.0, 0.0, 0.0])
    assert results[0].chunk.text == "original"


# --------------------------------------------------------------------------- #
# delete_by_document (R2.7) — removes only the target document's chunks
# --------------------------------------------------------------------------- #
def test_delete_by_document_removes_only_that_documents_chunks(store: VectorStore):
    store.add_chunks(
        [
            _chunk("a1", "doc-A"),
            _chunk("a2", "doc-A"),
            _chunk("b1", "doc-B"),
        ]
    )

    store.delete_by_document("doc-A")

    remaining = {r.chunk.chunk_id for r in store.search([1.0, 0.0, 0.0])}
    assert remaining == {"b1"}
    assert store.is_empty() is False


def test_delete_by_document_is_idempotent_for_unknown_document(store: VectorStore):
    store.add_chunks([_chunk("b1", "doc-B")])

    store.delete_by_document("does-not-exist")
    store.delete_by_document("does-not-exist")

    remaining = {r.chunk.chunk_id for r in store.search([1.0, 0.0, 0.0])}
    assert remaining == {"b1"}


def test_delete_by_document_on_empty_store_is_noop(store: VectorStore):
    store.delete_by_document("doc-A")
    assert store.is_empty() is True


# --------------------------------------------------------------------------- #
# cosine_similarity helper (shared scoring)
# --------------------------------------------------------------------------- #
def test_cosine_similarity_identical_vectors_is_one():
    assert cosine_similarity([1.0, 2.0, 3.0], [1.0, 2.0, 3.0]) == pytest.approx(1.0)


def test_cosine_similarity_opposite_vectors_is_zero():
    assert cosine_similarity([1.0, 0.0], [-1.0, 0.0]) == pytest.approx(0.0)


def test_cosine_similarity_orthogonal_vectors_is_half():
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.5)


def test_cosine_similarity_zero_norm_or_mismatch_is_zero():
    assert cosine_similarity([0.0, 0.0], [1.0, 1.0]) == 0.0
    assert cosine_similarity([1.0], [1.0, 2.0]) == 0.0
    assert cosine_similarity([], []) == 0.0


# --------------------------------------------------------------------------- #
# RetrievedChunk shape
# --------------------------------------------------------------------------- #
def test_search_returns_retrieved_chunks(store: VectorStore):
    store.add_chunks([_chunk("c1", "doc-1", embedding=[1.0, 0.0])])
    results = store.search([1.0, 0.0])
    assert isinstance(results[0], RetrievedChunk)
    assert 0.0 <= results[0].score <= 1.0

# --------------------------------------------------------------------------- #
# search — threshold 0.7 + top-5 ordering (task 7.2, Property 8, R3.1)
#
# These deterministic example tests reinforce the shared `_rank` filter/cut
# used by both backends. The property-based test lives in task 7.3.
# --------------------------------------------------------------------------- #
def _scored(*scores: float) -> list[RetrievedChunk]:
    """Build RetrievedChunk items with explicit scores and ordered ids.

    The chunk id encodes the score so we can assert both filtering and
    ordering without depending on cosine arithmetic.
    """
    return [
        RetrievedChunk(chunk=_chunk(f"c{i}", "doc-1"), score=score)
        for i, score in enumerate(scores)
    ]


def test_rank_returns_empty_when_no_eligible_chunk():
    # Every candidate is below the 0.7 threshold -> nothing is eligible.
    result = _rank(_scored(0.0, 0.3, 0.5, 0.69))
    assert result == []


def test_rank_filters_out_scores_below_threshold():
    # Mix of scores above and below 0.7: only the eligible ones survive.
    scored = _scored(0.9, 0.4, 0.7, 0.69, 0.75)
    result = _rank(scored)

    # 0.9, 0.75, 0.7 are eligible (>= 0.7); 0.4 and 0.69 are filtered out.
    assert [item.score for item in result] == [0.9, 0.75, 0.7]


def test_rank_orders_by_descending_score():
    scored = _scored(0.7, 0.95, 0.8, 0.72, 0.88)
    result = _rank(scored)
    scores = [item.score for item in result]
    assert scores == sorted(scores, reverse=True)
    assert scores == [0.95, 0.88, 0.8, 0.72, 0.7]


def test_rank_cuts_to_top_five_keeping_highest_scores():
    # Seven eligible candidates; only the five highest must remain.
    scored = _scored(0.71, 0.99, 0.85, 0.9, 0.72, 0.95, 0.8)
    result = _rank(scored)

    assert len(result) == TOP_K
    assert [item.score for item in result] == [0.99, 0.95, 0.9, 0.85, 0.8]
    # The two lowest eligible (0.72, 0.71) are dropped by the top-5 cut.
    assert 0.72 not in [item.score for item in result]
    assert 0.71 not in [item.score for item in result]


def test_rank_boundary_score_exactly_threshold_is_eligible():
    # A score exactly equal to 0.7 must be included (>= is inclusive).
    result = _rank(_scored(SIMILARITY_THRESHOLD))
    assert [item.score for item in result] == [SIMILARITY_THRESHOLD]


def test_rank_stable_ordering_on_ties_preserves_input_order():
    # Ties keep the original insertion order (stable sort).
    scored = _scored(0.8, 0.8, 0.8)
    result = _rank(scored)
    assert [item.chunk.chunk_id for item in result] == ["c0", "c1", "c2"]


# --- end-to-end via InMemoryVectorStore.search ----------------------------- #
def test_search_returns_empty_when_all_below_threshold(store: VectorStore):
    # Orthogonal vectors score 0.5 (< 0.7); nothing should be returned.
    store.add_chunks(
        [
            _chunk("c1", "doc-1", embedding=[0.0, 1.0]),
            _chunk("c2", "doc-1", embedding=[0.0, 1.0]),
        ]
    )
    assert store.search([1.0, 0.0]) == []


def test_search_filters_and_orders_by_score(store: VectorStore):
    # Identical direction -> 1.0 (eligible); orthogonal -> 0.5 (filtered).
    store.add_chunks(
        [
            _chunk("aligned", "doc-1", embedding=[1.0, 0.0]),
            _chunk("orthogonal", "doc-1", embedding=[0.0, 1.0]),
        ]
    )
    results = store.search([1.0, 0.0])

    assert [r.chunk.chunk_id for r in results] == ["aligned"]
    assert results[0].score == pytest.approx(1.0)


def test_search_never_returns_more_than_top_k(store: VectorStore):
    # Add more than TOP_K perfectly aligned (score 1.0) chunks.
    store.add_chunks(
        [_chunk(f"c{i}", "doc-1", embedding=[1.0, 0.0]) for i in range(TOP_K + 3)]
    )
    results = store.search([1.0, 0.0])

    assert len(results) == TOP_K
    assert all(r.score == pytest.approx(1.0) for r in results)
