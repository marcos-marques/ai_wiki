"""Property-based test for scoped similarity retrieval (task 17.2).

Feature: ai-wiki, Property 8: Recuperação por similaridade (threshold, top-5 e ordenação)

Reexercita a Property 8 sob o filtro opcional ``document_ids`` do
``VectorStore.search`` (Escopo_de_Documentos). O escopo restringe os candidatos
*antes* do threshold >= 0,7 e do corte top-5, e um escopo vazio/``None`` equivale
a consultar a base inteira.

**Validates: Requirements 3.1, 3.12, 3.13**

Diferente do teste da tarefa 7.3 (que exercita a função pura ``_rank``), este
teste dirige :class:`InMemoryVectorStore.search` de ponta a ponta, com uma
população de chunks espalhados por vários documentos e embeddings reais, de modo
a validar o confinamento por escopo (R3.12/R3.13) além do threshold/top-5/ordem.
"""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from app.constants import SIMILARITY_THRESHOLD, TOP_K
from app.models.domain import ChunkRecord
from app.stores.vector_store import (
    InMemoryVectorStore,
    RetrievedChunk,
    cosine_similarity,
)

# Fixed embedding dimensionality: small enough to keep generation cheap, large
# enough to produce a spread of cosine scores across the [0.0, 1.0] range.
_DIM = 3

# Component values kept away from the origin so vectors have a non-zero norm
# (a zero vector would score 0.0 and never clear the threshold, which would
# still be valid but reduces the variety of scores explored).
_component = st.floats(min_value=-5.0, max_value=5.0, allow_nan=False, allow_infinity=False)
_vector = st.lists(_component, min_size=_DIM, max_size=_DIM)


@st.composite
def populations(draw: st.DrawFn) -> list[ChunkRecord]:
    """Generate chunks spread across a handful of distinct documents.

    Each chunk gets a unique id and an arbitrary embedding; the ``document_id``
    is drawn from a small pool so scopes routinely include several documents
    and exclude others, and so multiple chunks share a document.
    """
    doc_pool = draw(
        st.lists(
            st.sampled_from([f"doc-{i}" for i in range(6)]),
            min_size=1,
            max_size=6,
            unique=True,
        )
    )
    count = draw(st.integers(min_value=0, max_value=25))
    chunks: list[ChunkRecord] = []
    for i in range(count):
        document_id = draw(st.sampled_from(doc_pool))
        chunks.append(
            ChunkRecord(
                chunk_id=f"chunk-{i}",
                document_id=document_id,
                document_name=f"{document_id}.txt",
                text="x",
                embedding=draw(_vector),
            )
        )
    return chunks


def _expected_scored(
    chunks: list[ChunkRecord],
    query: list[float],
    scope: set[str] | None,
) -> list[RetrievedChunk]:
    """Independent reference: score in-scope candidates, then threshold+top-5.

    Written separately from the production ``search``/``_rank`` so the test does
    not merely restate the implementation.
    """
    scored = [
        RetrievedChunk(chunk=c, score=cosine_similarity(query, c.embedding))
        for c in chunks
        if scope is None or c.document_id in scope
    ]
    eligible = [item for item in scored if item.score >= SIMILARITY_THRESHOLD]
    eligible.sort(key=lambda item: item.score, reverse=True)
    return eligible[:TOP_K]


@given(
    chunks=populations(),
    query=_vector,
    scope_size=st.integers(min_value=1, max_value=6),
    scope_seed=st.integers(min_value=0, max_value=1_000_000),
)
def test_scoped_search_confines_and_respects_threshold_topk_ordering(
    chunks: list[ChunkRecord],
    query: list[float],
    scope_size: int,
    scope_seed: int,
) -> None:
    """Non-empty scope confines results and keeps threshold/top-5/ordering.

    Feature: ai-wiki, Property 8: Recuperação por similaridade (threshold, top-5 e ordenação)
    Validates: Requirements 3.1, 3.12, 3.13
    """
    store = InMemoryVectorStore()
    store.add_chunks(chunks)

    # Build a deterministic, non-empty scope from the documents actually present
    # (plus at least one always-absent id, to prove out-of-scope ids are inert).
    present = sorted({c.document_id for c in chunks})
    candidate_ids = present + ["doc-absent"]
    # Rotate the candidate list by the seed and take a slice for variety.
    start = scope_seed % len(candidate_ids)
    rotated = candidate_ids[start:] + candidate_ids[:start]
    scope_list = rotated[:scope_size]
    scope = set(scope_list)

    result = store.search(query, document_ids=scope_list)

    # (a) confinement: every returned chunk belongs to the scope (R3.12).
    assert all(item.chunk.document_id in scope for item in result)

    # (b) at most TOP_K (5) chunks.
    assert len(result) <= TOP_K

    # (c) every returned chunk clears the threshold.
    assert all(item.score >= SIMILARITY_THRESHOLD for item in result)

    # (d) ordered by descending score.
    scores = [item.score for item in result]
    assert scores == sorted(scores, reverse=True)

    # (e) exactly the highest-scoring eligible in-scope chunks (candidates are
    # filtered by scope *before* threshold/top-5): same length and same scores
    # as the independent reference.
    expected = _expected_scored(chunks, query, scope)
    assert len(result) == len(expected)
    assert [item.score for item in result] == [item.score for item in expected]


@given(chunks=populations(), query=_vector)
def test_empty_scope_equals_whole_base(
    chunks: list[ChunkRecord],
    query: list[float],
) -> None:
    """Empty/None scope yields exactly the same result as no scope (R3.13).

    Feature: ai-wiki, Property 8: Recuperação por similaridade (threshold, top-5 e ordenação)
    Validates: Requirements 3.1, 3.13
    """
    store = InMemoryVectorStore()
    store.add_chunks(chunks)

    baseline = store.search(query)
    none_scope = store.search(query, document_ids=None)
    empty_scope = store.search(query, document_ids=[])

    baseline_ids = [item.chunk.chunk_id for item in baseline]
    baseline_scores = [item.score for item in baseline]

    assert [item.chunk.chunk_id for item in none_scope] == baseline_ids
    assert [item.score for item in none_scope] == baseline_scores
    assert [item.chunk.chunk_id for item in empty_scope] == baseline_ids
    assert [item.score for item in empty_scope] == baseline_scores
