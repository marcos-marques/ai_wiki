"""Unit tests for the full hybrid Query flow of Servico_Chat (task 10.8).

Covers ``Servico_Chat.ask`` end to end with deterministic in-memory doubles:

- **wiki path** → ``status="ok"``, ``answered_from="wiki"``, sources of kind
  ``wiki_page`` (one per distinct page), the LLM context contains each page's
  content, and the question + answer are persisted in the history.
- **fallback path** → ``status="ok"``, ``answered_from="fallback"``, sources of
  kind ``chunk`` (one per *distinct document*), and the LLM context contains
  each chunk's text.
- **invalid length** → ``status="invalid_length"`` without touching the stored
  history and without invoking the LLM.
- **empty base** → ``status="empty_kb"`` without retrieval/LLM.
- **no relevant context** → ``status="no_relevant_context"`` without invoking
  the LLM (an ``LlmSpy`` proves ``generate_answer`` is never called).
- **timeout / LLM failure** → ``status="timeout"`` / ``status="llm_failure"``
  with the retry message and the history preserved.

All collaborators are deterministic: a filesystem ``WikiStore`` in ``tmp_path``,
an ``InMemoryVectorStore`` seeded via ``FakeEmbeddingProvider`` (so the query
embedding matches the seeded chunk embeddings), a ``FakeLlmProvider`` and a
SQLite ``:memory:`` metadata store. No real model, network or ChromaDB.

Design references: design.md "Servico_Chat" (ChatResponse, citation rules),
Properties 10 and 11, Requirements 3.3, 3.4, 3.5, 3.6, 3.8, 3.9.
"""

from __future__ import annotations

from datetime import datetime, timezone
from itertools import count
from pathlib import Path

import pytest

from app.enums import ChatRole, SourceKind
from app.models.db import (
    init_db,
    make_engine,
    make_session_factory,
)
from app.models.domain import ChatMessage, ChunkRecord, WikiPage
from app.providers.fakes import FakeEmbeddingProvider, FakeLlmProvider
from app.services.chat import (
    EMPTY_KB_MESSAGE,
    INVALID_LENGTH_MESSAGE,
    LLM_UNAVAILABLE_MESSAGE,
    NO_RELEVANT_CONTEXT_MESSAGE,
    AnswerTimeout,
    ChatResponse,
    Servico_Chat,
)
from app.stores.vector_store import InMemoryVectorStore, RetrievedChunk
from app.stores.wiki_store import WikiStore

_NOW = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


# --------------------------------------------------------------------------- #
# Test doubles
# --------------------------------------------------------------------------- #
class LlmSpy(FakeLlmProvider):
    """Deterministic LLM that records every ``generate_answer`` call.

    Reused to prove the context reached the model (wiki/fallback paths) and to
    prove the LLM is never invoked when there is no relevant context.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []

    def generate_answer(self, question: str, context: str, history: str = "") -> str:
        self.calls.append((question, context, history))
        return super().generate_answer(question, context, history)


class RaisingLlm(FakeLlmProvider):
    """LLM whose ``generate_answer`` always raises — the failure path."""

    def generate_answer(self, question: str, context: str, history: str = "") -> str:
        raise RuntimeError("modelo indisponível")


def _sequential_ids():
    """A deterministic, lexically increasing id generator.

    Increasing ids keep the USER-before-ASSISTANT ordering unambiguous when the
    two messages of an exchange share a ``created_at`` default.
    """
    counter = count()
    return lambda: f"id-{next(counter):06d}"


# --------------------------------------------------------------------------- #
# Fixtures / helpers
# --------------------------------------------------------------------------- #
@pytest.fixture()
def session_factory():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    return make_session_factory(engine)


@pytest.fixture()
def embedding() -> FakeEmbeddingProvider:
    return FakeEmbeddingProvider()


@pytest.fixture()
def wiki(tmp_path: Path) -> WikiStore:
    return WikiStore(base_dir=tmp_path / "wiki")


@pytest.fixture()
def vector() -> InMemoryVectorStore:
    return InMemoryVectorStore()


def _service(
    session_factory,
    wiki: WikiStore,
    vector: InMemoryVectorStore,
    embedding: FakeEmbeddingProvider,
    llm,
    *,
    answer_runner=None,
    answer_timeout_seconds: float = 30.0,
) -> Servico_Chat:
    return Servico_Chat(
        session_factory=session_factory,
        id_generator=_sequential_ids(),
        wiki_store=wiki,
        vector_store=vector,
        embedding_provider=embedding,
        llm_provider=llm,
        answer_runner=answer_runner,
        answer_timeout_seconds=answer_timeout_seconds,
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


def _chunk(
    embedding: FakeEmbeddingProvider,
    text: str,
    *,
    chunk_id: str,
    document_id: str,
    document_name: str,
) -> ChunkRecord:
    """A chunk whose embedding is the embedding of ``text`` (matches the query)."""
    return ChunkRecord(
        chunk_id=chunk_id,
        document_id=document_id,
        document_name=document_name,
        text=text,
        embedding=embedding.embed_text(text),
    )


# --------------------------------------------------------------------------- #
# Wiki path → ok, answered_from wiki, sources wiki_page, context has content
# --------------------------------------------------------------------------- #
def test_ask_wiki_path_ok_with_wiki_sources_and_context(
    session_factory, wiki, vector, embedding
):
    llm = LlmSpy()
    query = "Kubernetes networking"
    wiki.create_page(
        _wiki_page(
            "p-1",
            title="Kubernetes networking",
            topic="Kubernetes",
            content="Conteúdo curado sobre a rede do Kubernetes.",
        )
    )
    service = _service(session_factory, wiki, vector, embedding, llm)
    session_id = service.new_session()

    response = service.ask(session_id, query)

    assert isinstance(response, ChatResponse)
    assert response.status == "ok"
    assert response.answered_from == "wiki"
    assert response.answer is not None
    # Sources: exactly the distinct wiki page, kind wiki_page (Property 11).
    assert len(response.sources) == 1
    assert response.sources[0].kind == SourceKind.WIKI_PAGE
    assert response.sources[0].page_id == "p-1"
    assert response.sources[0].page_title == "Kubernetes networking"
    # The LLM was invoked once and its context contains the page content (P10).
    assert len(llm.calls) == 1
    _, context, _ = llm.calls[0]
    assert "Conteúdo curado sobre a rede do Kubernetes." in context
    # Question + answer persisted in the history (R3.8).
    history = service.get_history(session_id)
    assert [m.role for m in history] == [ChatRole.USER, ChatRole.ASSISTANT]
    assert history[0].content == query
    assert history[1].content == response.answer
    assert history[1].sources == response.sources


def test_ask_wiki_path_dedupes_pages_into_one_source_each(
    session_factory, wiki, vector, embedding
):
    """Two distinct matching pages → two wiki_page sources, one per page."""
    llm = LlmSpy()
    query = "Observabilidade"
    wiki.create_page(
        _wiki_page(
            "p-a",
            title="Observabilidade",
            topic="Métricas",
            content="Texto A sobre observabilidade.",
        )
    )
    wiki.create_page(
        _wiki_page(
            "p-b",
            title="Observabilidade avançada",
            topic="Observabilidade",
            content="Texto B sobre observabilidade.",
        )
    )
    service = _service(session_factory, wiki, vector, embedding, llm)
    session_id = service.new_session()

    response = service.ask(session_id, query)

    assert response.status == "ok"
    assert response.answered_from == "wiki"
    page_ids = {s.page_id for s in response.sources}
    assert page_ids == {"p-a", "p-b"}
    assert all(s.kind == SourceKind.WIKI_PAGE for s in response.sources)
    # Context contains both pages' content (Property 10).
    _, context, _ = llm.calls[0]
    assert "Texto A sobre observabilidade." in context
    assert "Texto B sobre observabilidade." in context


# --------------------------------------------------------------------------- #
# Fallback path → ok, chunk sources (one per distinct document), context text
# --------------------------------------------------------------------------- #
def test_ask_fallback_path_ok_with_chunk_sources_and_context(
    session_factory, wiki, vector, embedding
):
    llm = LlmSpy()
    query = "zzqqxx yyyy"
    # Wiki page with no substring overlap → wiki insufficient → fallback.
    wiki.create_page(
        _wiki_page("p-x", title="Bbbbb", topic="Ccccc", content="Ddddd.")
    )
    # Two chunks from the SAME document + one from another document. The
    # citation must collapse the same-document chunks into a single reference.
    vector.add_chunks(
        [
            _chunk(
                embedding,
                query,
                chunk_id="c-1",
                document_id="doc-9",
                document_name="fonte-a.txt",
            ),
            _chunk(
                embedding,
                query,
                chunk_id="c-2",
                document_id="doc-9",
                document_name="fonte-a.txt",
            ),
        ]
    )
    service = _service(session_factory, wiki, vector, embedding, llm)
    session_id = service.new_session()

    response = service.ask(session_id, query)

    assert response.status == "ok"
    assert response.answered_from == "fallback"
    # One chunk source per DISTINCT document (Property 11).
    assert len(response.sources) == 1
    assert response.sources[0].kind == SourceKind.CHUNK
    assert response.sources[0].document_id == "doc-9"
    assert response.sources[0].document_name == "fonte-a.txt"
    # Context contains the chunk text (Property 10).
    _, context, _ = llm.calls[0]
    assert query in context
    # Persistence (R3.8).
    history = service.get_history(session_id)
    assert [m.role for m in history] == [ChatRole.USER, ChatRole.ASSISTANT]
    assert history[1].sources[0].kind == SourceKind.CHUNK


# --------------------------------------------------------------------------- #
# Invalid length → invalid_length, history unchanged, LLM not invoked (R3.2)
# --------------------------------------------------------------------------- #
def test_ask_invalid_length_preserves_history_and_skips_llm(
    session_factory, wiki, vector, embedding
):
    llm = LlmSpy()
    wiki.create_page(
        _wiki_page("p-1", title="Assunto", topic="T", content="Conteúdo.")
    )
    service = _service(session_factory, wiki, vector, embedding, llm)
    session_id = service.new_session()
    # Seed one pre-existing message; it must remain untouched.
    service.append_message(
        ChatMessage(
            id="seed-0",
            session_id=session_id,
            role=ChatRole.USER,
            content="pergunta anterior",
            created_at=_NOW,
        )
    )

    response = service.ask(session_id, "")  # length 0 → invalid

    assert response.status == "invalid_length"
    assert response.message == INVALID_LENGTH_MESSAGE
    assert response.answer is None
    assert response.sources == []
    assert llm.calls == []  # no LLM
    # History unchanged (only the seeded message).
    history = service.get_history(session_id)
    assert [m.id for m in history] == ["seed-0"]


def test_ask_too_long_question_is_invalid_length(
    session_factory, wiki, vector, embedding
):
    llm = LlmSpy()
    wiki.create_page(
        _wiki_page("p-1", title="Assunto", topic="T", content="Conteúdo.")
    )
    service = _service(session_factory, wiki, vector, embedding, llm)
    session_id = service.new_session()

    response = service.ask(session_id, "a" * 2001)

    assert response.status == "invalid_length"
    assert llm.calls == []


# --------------------------------------------------------------------------- #
# Empty base → empty_kb, no retrieval / LLM (R3.10)
# --------------------------------------------------------------------------- #
def test_ask_empty_base_returns_empty_kb(session_factory, wiki, vector, embedding):
    llm = LlmSpy()
    service = _service(session_factory, wiki, vector, embedding, llm)
    session_id = service.new_session()

    response = service.ask(session_id, "qualquer pergunta")

    assert response.status == "empty_kb"
    assert response.message == EMPTY_KB_MESSAGE
    assert response.answer is None
    assert llm.calls == []
    assert service.get_history(session_id) == []


# --------------------------------------------------------------------------- #
# No relevant context → no_relevant_context, LLM not invoked (Property 12)
# --------------------------------------------------------------------------- #
def test_ask_no_relevant_context_does_not_invoke_llm(
    session_factory, wiki, vector, embedding
):
    llm = LlmSpy()
    # Wiki page with no substring overlap with the query and a chunk that is
    # unrelated (scores below the 0.7 threshold) → retrieval insufficient.
    wiki.create_page(
        _wiki_page("p-x", title="Bbbbb", topic="Ccccc", content="Ddddd.")
    )
    vector.add_chunks(
        [
            _chunk(
                embedding,
                "texto completamente distinto beta gamma delta",
                chunk_id="c-1",
                document_id="doc-1",
                document_name="fonte.txt",
            )
        ]
    )
    service = _service(session_factory, wiki, vector, embedding, llm)
    session_id = service.new_session()

    response = service.ask(session_id, "zzqqxx")

    assert response.status == "no_relevant_context"
    assert response.message == NO_RELEVANT_CONTEXT_MESSAGE
    assert response.answer is None
    assert response.sources == []
    # Property 12: the LLM is never invoked.
    assert llm.calls == []
    # No exchange persisted.
    assert service.get_history(session_id) == []


# --------------------------------------------------------------------------- #
# Timeout → status "timeout", retry message, history preserved (R3.6)
# --------------------------------------------------------------------------- #
def test_ask_timeout_preserves_history_and_reports_timeout(
    session_factory, wiki, vector, embedding
):
    wiki.create_page(
        _wiki_page("p-1", title="Assunto", topic="T", content="Conteúdo.")
    )

    def _timing_out_runner(thunk, timeout_seconds):
        raise AnswerTimeout("tempo excedido")

    service = _service(
        session_factory,
        wiki,
        vector,
        embedding,
        FakeLlmProvider(),
        answer_runner=_timing_out_runner,
    )
    session_id = service.new_session()

    response = service.ask(session_id, "Assunto")

    assert response.status == "timeout"
    assert response.message == LLM_UNAVAILABLE_MESSAGE
    assert response.answer is None
    assert response.sources == []
    # History preserved (nothing persisted on the failure path).
    assert service.get_history(session_id) == []


# --------------------------------------------------------------------------- #
# LLM failure → status "llm_failure", retry message, history preserved (R3.6)
# --------------------------------------------------------------------------- #
def test_ask_llm_failure_preserves_history_and_reports_failure(
    session_factory, wiki, vector, embedding
):
    wiki.create_page(
        _wiki_page("p-1", title="Assunto", topic="T", content="Conteúdo.")
    )
    # Run the raising LLM inline (no timeout budget) so the runner surfaces the
    # underlying error, which must map to ``llm_failure``.
    service = _service(
        session_factory,
        wiki,
        vector,
        embedding,
        RaisingLlm(),
        answer_runner=lambda thunk, _t: thunk(),
    )
    session_id = service.new_session()

    response = service.ask(session_id, "Assunto")

    assert response.status == "llm_failure"
    assert response.message == LLM_UNAVAILABLE_MESSAGE
    assert response.answer is None
    assert response.sources == []
    assert service.get_history(session_id) == []


# --------------------------------------------------------------------------- #
# Guard: ask requires the llm_provider collaborator.
# --------------------------------------------------------------------------- #
def test_ask_requires_llm_provider(session_factory, wiki, vector, embedding):
    service = Servico_Chat(
        session_factory=session_factory,
        wiki_store=wiki,
        vector_store=vector,
        embedding_provider=embedding,
    )
    with pytest.raises(RuntimeError):
        service.ask("s-1", "pergunta")
