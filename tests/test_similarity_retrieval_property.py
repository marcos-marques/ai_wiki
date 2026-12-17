"""Property-based test for similarity retrieval (task 7.3).

Feature: ai-wiki, Property 8: Recuperação por similaridade (threshold, top-5 e ordenação)

*Para qualquer* conjunto de Chunks candidatos com pontuações de similaridade
arbitrárias em [0,0; 1,0], o resultado da busca SHALL conter no máximo 5 Chunks,
todos com pontuação maior ou igual a 0,7, ordenados por pontuação decrescente, e
SHALL ser exatamente os Chunks de maior pontuação dentre todos os candidatos
elegíveis (pontuação >= 0,7).

**Validates: Requirements 3.1**

The retrieval threshold/ordering/cut logic lives in the pure function
``_rank`` in :mod:`app.stores.vector_store`, shared by both the in-memory and
the ChromaDB backends. Testing it directly exercises exactly the behaviour the
property describes, independent of how the raw scores were produced.
"""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from app.constants import SIMILARITY_THRESHOLD, TOP_K
from app.models.domain import ChunkRecord
from app.stores.vector_store import RetrievedChunk, _rank


@st.composite
def retrieved_chunks(draw: st.DrawFn) -> RetrievedChunk:
    """Generate a valid :class:`RetrievedChunk` with an arbitrary score.

    Scores span the full ``[0.0, 1.0]`` similarity range so both eligible
    (>= threshold) and ineligible chunks are exercised, and the threshold
    boundary itself is representable. The chunk payload is kept minimal but
    valid (a unique-ish id and non-empty text) so ``ChunkRecord`` validation
    passes without shaping the ranking outcome.
    """
    score = draw(st.floats(min_value=0.0, max_value=1.0))
    idx = draw(st.integers(min_value=0, max_value=1_000_000))
    chunk = ChunkRecord(
        chunk_id=f"chunk-{idx}",
        document_id=f"doc-{idx}",
        document_name=f"doc-{idx}.txt",
        text="x",
        embedding=[],
    )
    return RetrievedChunk(chunk=chunk, score=score)


def _reference_rank(
    scored: list[RetrievedChunk],
) -> list[RetrievedChunk]:
    """Independent reference implementation of the expected ranking.

    Filter to eligible (score >= threshold), sort by descending score and cut
    at TOP_K. Deliberately written separately from ``_rank`` so the test does
    not merely restate the implementation.
    """
    eligible = [item for item in scored if item.score >= SIMILARITY_THRESHOLD]
    eligible.sort(key=lambda item: item.score, reverse=True)
    return eligible[:TOP_K]


@given(scored=st.lists(retrieved_chunks(), max_size=40))
def test_similarity_retrieval_threshold_topk_ordering(
    scored: list[RetrievedChunk],
) -> None:
    """`_rank` filters at >=0.7, orders desc and cuts at 5 (R3.1).

    Feature: ai-wiki, Property 8: Recuperação por similaridade (threshold, top-5 e ordenação)
    Validates: Requirements 3.1
    """
    result = _rank(scored)

    # (a) at most TOP_K (5) chunks.
    assert len(result) <= TOP_K

    # (b) every returned chunk clears the threshold.
    assert all(item.score >= SIMILARITY_THRESHOLD for item in result)

    # (c) ordered by descending score.
    scores = [item.score for item in result]
    assert scores == sorted(scores, reverse=True)

    # (d) the result is exactly the highest-scoring eligible chunks: same
    # length and same multiset of scores as the independent reference.
    expected = _reference_rank(scored)
    assert len(result) == len(expected)
    assert [item.score for item in result] == [item.score for item in expected]

    # And every returned chunk is one of the original candidates (no invention).
    original_ids = {id(item) for item in scored}
    assert all(id(item) in original_ids for item in result)


@given(
    eligible_count=st.integers(min_value=0, max_value=12),
    ineligible_count=st.integers(min_value=0, max_value=12),
)
def test_rank_keeps_top_five_and_drops_below_threshold(
    eligible_count: int, ineligible_count: int
) -> None:
    """With a controlled split, `_rank` keeps min(eligible, 5), drops the rest.

    Feature: ai-wiki, Property 8: Recuperação por similaridade (threshold, top-5 e ordenação)
    Validates: Requirements 3.1
    """
    scored: list[RetrievedChunk] = []
    # Eligible chunks: distinct scores in [0.7, 1.0].
    for i in range(eligible_count):
        score = SIMILARITY_THRESHOLD + (i + 1) * (
            (1.0 - SIMILARITY_THRESHOLD) / (eligible_count + 1)
        )
        scored.append(
            RetrievedChunk(
                chunk=ChunkRecord(
                    chunk_id=f"elig-{i}",
                    document_id="d",
                    document_name="d.txt",
                    text="x",
                    embedding=[],
                ),
                score=score,
            )
        )
    # Ineligible chunks: scores strictly below the threshold.
    for i in range(ineligible_count):
        score = SIMILARITY_THRESHOLD * (i / (ineligible_count + 1))
        scored.append(
            RetrievedChunk(
                chunk=ChunkRecord(
                    chunk_id=f"inel-{i}",
                    document_id="d",
                    document_name="d.txt",
                    text="x",
                    embedding=[],
                ),
                score=score,
            )
        )

    result = _rank(scored)

    assert len(result) == min(eligible_count, TOP_K)
    assert all(item.score >= SIMILARITY_THRESHOLD for item in result)
    assert all(item.chunk.chunk_id.startswith("elig-") for item in result)


@given(count=st.integers(min_value=6, max_value=15))
def test_rank_handles_ties_at_threshold(count: int) -> None:
    """All-equal scores at the threshold still cut at exactly TOP_K.

    Ties must not break the top-``k`` cut: any 5 of the tied chunks form a
    valid result, so we only assert the count and the threshold, not identity.

    Feature: ai-wiki, Property 8: Recuperação por similaridade (threshold, top-5 e ordenação)
    Validates: Requirements 3.1
    """
    scored = [
        RetrievedChunk(
            chunk=ChunkRecord(
                chunk_id=f"tie-{i}",
                document_id="d",
                document_name="d.txt",
                text="x",
                embedding=[],
            ),
            score=SIMILARITY_THRESHOLD,
        )
        for i in range(count)
    ]

    result = _rank(scored)

    assert len(result) == TOP_K
    assert all(item.score == SIMILARITY_THRESHOLD for item in result)
