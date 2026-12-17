"""Unit tests for the hybrid retrieval/decision step of Servico_Chat.

Covers task 10.5 — ``Servico_Chat.retrieve_context``: wiki-primary retrieval
with a deterministic vector fallback, and the "sem informação suficiente"
signal when neither layer produces context. These deterministic examples
establish the behaviour that the property tests (10.6 / 10.7) then generalise:

- **wiki suficiente** → ``answered_from == "wiki"`` and the fallback is *not*
  invoked (Property 13). A spy subclass of the vector store proves ``search``
  is never called on this path.
- **wiki insuficiente + fallback com chunks** → ``answered_from == "fallback"``,
  ``sufficient`` True, chunks returned.
- **wiki insuficiente + fallback vazio** → ``sufficient`` False,
  ``answered_from`` None, no context (Property 12 — no LLM would be invoked).

The tests use a real filesystem-backed ``WikiStore`` in a tmp directory (with
pages whose title/topic match the query), the in-memory ``VectorStore`` seeded
with chunks whose embeddings are produced by ``FakeEmbeddingProvider`` (so the
query embedding matches deterministically), and the ``FakeEmbeddingProvider``
itself. No mocks of the logic under test are used.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.constants import SIMILARITY_THRESHOLD
from app.models.domain import ChunkRecord, WikiPage
from app.providers.fakes import FakeEmbeddingProvider
from app.services.chat import RetrievalResult, Servico_Chat
from app.stores.vector_store import InMemoryVectorStore, RetrievedChunk
from app.stores.wiki_store import WikiStore

_NOW = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


# --------------------------------------------------------------------------- #
# Spy vector store — records whether the fallback ``search`` was invoked.
# Used to prove Property 13 directly at the collaborator boundary.
# --------------------------------------------------------------------------- #
class SpyVectorStore(InMemoryVectorStore):
    """In-memory vector store that records each ``search`` call."""

    def __init__(self) -> None:
        super().__init__()
        self.search_calls: list[list[float]] = []

    def search(self, query_embedding: list[float], document_ids: list[str] | None = None) -> list[RetrievedChunk]:
        self.search_calls.append(list(query_embedding))
        return super().search(query_embedding, document_ids=document_ids)


# --------------------------------------------------------------------------- #
# Fixtures / helpers
# --------------------------------------------------------------------------- #
@pytest.fixture()
def embedding() -> FakeEmbeddingProvider:
    return FakeEmbeddingProvider()


@pytest.fixture()
def wiki(tmp_path: Path) -> WikiStore:
    return WikiStore(base_dir=tmp_path / "wiki")


@pytest.fixture()
def vector() -> SpyVectorStore:
    return SpyVectorStore()


def _service(
    wiki: WikiStore,
    vector: InMemoryVectorStore,
    embedding: FakeEmbeddingProvider,
) -> Servico_Chat:
    # The retrieval step needs no metadata persistence, so a factory that is
    # never called is sufficient here.
    def _unused_session_factory():  # pragma: no cover - never invoked
        raise AssertionError("session_factory must not be used by retrieve_context")

    return Servico_Chat(
        session_factory=_unused_session_factory,
        wiki_store=wiki,
        vector_store=vector,
        embedding_provider=embedding,
    )


def _wiki_page(page_id: str, *, title: str, topic: str, content: str) -> WikiPage:
    return WikiPage(
        id=page_id,
        path="",  # WikiStore.create_page derives the real path.
        title=title,
        topic=topic,
        content=content,
        related_page_ids=[],
        source_document_ids=["doc-1"],
        created_at=_NOW,
        updated_at=_NOW,
    )


def _chunk_matching(
    embedding: FakeEmbeddingProvider,
    text: str,
    *,
    chunk_id: str = "c-1",
    document_id: str = "doc-9",
    document_name: str = "fonte.txt",
) -> ChunkRecord:
    """A chunk whose embedding is the embedding of ``text``.

    Because the query embedding is ``embed_text(text)`` too, the cosine
    similarity is 1.0 (>= 0.7), so the fallback search returns it.
    """
    return ChunkRecord(
        chunk_id=chunk_id,
        document_id=document_id,
        document_name=document_name,
        text=text,
        embedding=embedding.embed_text(text),
    )


# --------------------------------------------------------------------------- #
# Wiki sufficient → answered_from "wiki", fallback NOT invoked (Property 13)
# --------------------------------------------------------------------------- #
def test_wiki_sufficient_answers_from_wiki_without_fallback(
    wiki: WikiStore, vector: SpyVectorStore, embedding: FakeEmbeddingProvider
):
    query = "Kubernetes networking"
    wiki.create_page(
        _wiki_page(
            "p-1",
            title="Kubernetes networking",
            topic="Kubernetes",
            content="Detalhes sobre a rede do Kubernetes.",
        )
    )
    service = _service(wiki, vector, embedding)

    result = service.retrieve_context(query)

    assert isinstance(result, RetrievalResult)
    assert result.answered_from == "wiki"
    assert result.sufficient is True
    assert [p.id for p in result.wiki_pages] == ["p-1"]
    assert result.chunks == []
    # Property 13: the wiki was sufficient, so the fallback is not invoked.
    assert result.fallback_invoked is False
    assert vector.search_calls == []


def test_wiki_sufficient_even_when_chunks_exist_skips_fallback(
    wiki: WikiStore, vector: SpyVectorStore, embedding: FakeEmbeddingProvider
):
    """Chunks present but the wiki matches: the fallback stays untouched."""
    query = "Observabilidade"
    wiki.create_page(
        _wiki_page(
            "p-2",
            title="Observabilidade",
            topic="Métricas",
            content="Métricas, logs e traces.",
        )
    )
    # A chunk that WOULD match the query embedding, to prove it is never read.
    vector.add_chunks([_chunk_matching(embedding, query)])
    service = _service(wiki, vector, embedding)

    result = service.retrieve_context(query)

    assert result.answered_from == "wiki"
    assert result.fallback_invoked is False
    assert vector.search_calls == []


# --------------------------------------------------------------------------- #
# Wiki insufficient + fallback with chunks → answered_from "fallback"
# --------------------------------------------------------------------------- #
def test_wiki_insufficient_uses_fallback_with_chunks(
    wiki: WikiStore, vector: SpyVectorStore, embedding: FakeEmbeddingProvider
):
    query = "zzqqxx"
    # A wiki page whose title/topic/content share no substring with the query
    # → search_pages returns [] and the fallback must take over.
    wiki.create_page(
        _wiki_page(
            "p-3",
            title="Bbbbb",
            topic="Ccccc",
            content="Ddddd eeeee.",
        )
    )
    chunk = _chunk_matching(embedding, query)
    vector.add_chunks([chunk])
    service = _service(wiki, vector, embedding)

    result = service.retrieve_context(query)

    assert result.answered_from == "fallback"
    assert result.sufficient is True
    assert result.wiki_pages == []
    assert [c.chunk.chunk_id for c in result.chunks] == ["c-1"]
    # The returned chunk is a genuine, eligible match (score >= threshold).
    assert result.chunks[0].score >= SIMILARITY_THRESHOLD
    # Property 13: the wiki was insufficient, so the fallback was invoked.
    assert result.fallback_invoked is True
    assert len(vector.search_calls) == 1


def test_fallback_used_when_wiki_is_empty(
    wiki: WikiStore, vector: SpyVectorStore, embedding: FakeEmbeddingProvider
):
    """No wiki pages at all still routes to the fallback (not a crash)."""
    query = "consulta qualquer"
    vector.add_chunks([_chunk_matching(embedding, query)])
    service = _service(wiki, vector, embedding)

    result = service.retrieve_context(query)

    assert result.answered_from == "fallback"
    assert result.fallback_invoked is True
    assert len(vector.search_calls) == 1


# --------------------------------------------------------------------------- #
# Wiki insufficient + fallback empty → insufficient (Property 12)
# --------------------------------------------------------------------------- #
def test_wiki_and_fallback_both_empty_signal_insufficient(
    wiki: WikiStore, vector: SpyVectorStore, embedding: FakeEmbeddingProvider
):
    query = "zzqqxx"
    # Wiki page with no substring overlap with the query → no wiki match;
    # empty vector store → no chunks.
    wiki.create_page(
        _wiki_page(
            "p-4",
            title="Bbbbb",
            topic="Ccccc",
            content="Ddddd eeeee.",
        )
    )
    service = _service(wiki, vector, embedding)

    result = service.retrieve_context(query)

    # Property 12: no context anywhere → "sem informação suficiente".
    assert result.sufficient is False
    assert result.answered_from is None
    assert result.wiki_pages == []
    assert result.chunks == []
    # The fallback was consulted (the wiki was insufficient) but produced nothing.
    assert result.fallback_invoked is True
    assert len(vector.search_calls) == 1


def test_fallback_ignores_chunks_below_threshold_signal_insufficient(
    wiki: WikiStore, vector: SpyVectorStore, embedding: FakeEmbeddingProvider
):
    """A chunk unrelated to the query scores below 0.7 → still insufficient."""
    query = "zzqqxx"
    # Chunk embedding is derived from a very different text, so cosine < 0.7.
    unrelated = _chunk_matching(
        embedding, "texto completamente distinto beta gamma delta"
    )
    vector.add_chunks([unrelated])
    service = _service(wiki, vector, embedding)

    result = service.retrieve_context(query)

    assert result.sufficient is False
    assert result.answered_from is None
    assert result.chunks == []
    assert result.fallback_invoked is True


# --------------------------------------------------------------------------- #
# Guard: retrieval requires all three collaborators.
# --------------------------------------------------------------------------- #
def test_retrieve_context_requires_collaborators():
    def _factory():  # pragma: no cover - never invoked
        raise AssertionError

    service = Servico_Chat(session_factory=_factory)
    with pytest.raises(RuntimeError):
        service.retrieve_context("qualquer")
