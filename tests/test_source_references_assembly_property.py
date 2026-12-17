"""Property-based tests for source-reference assembly in the full ask flow.

Feature: ai-wiki, Property 11: Referências de origem correspondem às fontes
efetivamente usadas.

Scope of this task (per tasks.md 10.10): the *end-to-end assembly* of
:class:`SourceReference` inside :meth:`Servico_Chat.ask`. The serialization
slice was covered by task 2.3 (see ``test_source_reference_property.py``);
here we exercise the full hybrid Query flow and assert that the citations
returned by ``ask`` are exactly the fonts effectively used as context:

- **wiki path** → one ``wiki_page`` reference per *distinct* page recovered by
  the primary retrieval, no duplicates.
- **fallback path** → one ``chunk`` reference per *distinct document* among the
  chunks effectively recovered by the vector fallback, no duplicates (several
  chunks from the same document collapse to a single citation).

The reference of truth for "what was effectively used" is the observable
retrieval result of :meth:`Servico_Chat.retrieve_context` — the assembled
citations must line up exactly with it.

All collaborators are deterministic doubles, mirroring
``tests/test_chat_ask.py``: a filesystem ``WikiStore`` isolated per example in
a temporary directory, an ``InMemoryVectorStore`` seeded via
``FakeEmbeddingProvider`` (so the query embedding matches the seeded chunk
embeddings and each eligible chunk scores 1.0), a ``FakeLlmProvider`` and a
SQLite ``:memory:`` metadata store. No real model, network or ChromaDB.
"""

from __future__ import annotations

from datetime import datetime, timezone
from itertools import count
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from app.enums import SourceKind
from app.models.db import init_db, make_engine, make_session_factory
from app.models.domain import ChunkRecord, WikiPage
from app.providers.fakes import FakeEmbeddingProvider, FakeLlmProvider
from app.services.chat import ChatResponse, Servico_Chat
from app.stores.vector_store import InMemoryVectorStore
from app.stores.wiki_store import WikiStore

_NOW = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


# --------------------------------------------------------------------------- #
# Deterministic builders (mirroring tests/test_chat_ask.py)
# --------------------------------------------------------------------------- #
def _sequential_ids():
    """A deterministic, lexically increasing id generator for messages."""
    counter = count()
    return lambda: f"id-{next(counter):06d}"


def _service(session_factory, wiki, vector, embedding, llm) -> Servico_Chat:
    return Servico_Chat(
        session_factory=session_factory,
        id_generator=_sequential_ids(),
        wiki_store=wiki,
        vector_store=vector,
        embedding_provider=embedding,
        llm_provider=llm,
        # Run generation inline (no timeout budget) — determinism over timing.
        answer_runner=lambda thunk, _t: thunk(),
    )


def _fresh_session_factory():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    return make_session_factory(engine)


def _wiki_page(page_id: str, *, title: str, topic: str, content: str) -> WikiPage:
    return WikiPage(
        id=page_id,
        path="",  # WikiStore.create_page derives the real path.
        title=title,
        topic=topic,
        content=content,
        related_page_ids=[],
        source_document_ids=["doc-seed"],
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
# Generators
# --------------------------------------------------------------------------- #
# The query is a single lowercase alphabetic token so it is well within the
# 1..2000 length bounds and tokenizes to exactly one wiki-matching term. Using
# a token from a disjoint alphabet from the "no-match" filler keeps the wiki
# match/non-match fully deterministic.
_query = st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=3, max_size=20)


# --------------------------------------------------------------------------- #
# Scenario 1 — WIKI path: one wiki_page reference per distinct page recovered
# --------------------------------------------------------------------------- #
@settings(max_examples=100)
@given(query=_query, page_count=st.integers(min_value=1, max_value=6))
def test_ask_wiki_path_sources_are_exactly_distinct_pages(
    tmp_path_factory, query, page_count
):
    """Feature: ai-wiki, Property 11: Referências de origem correspondem às
    fontes efetivamente usadas.

    On the wiki path, the citations returned by ``ask`` are exactly the set of
    distinct wiki pages recovered by the primary retrieval: one ``wiki_page``
    reference per distinct ``page_id``, all of kind ``wiki_page``, with no
    duplicates.
    """
    tmp_dir: Path = tmp_path_factory.mktemp("wiki_case")
    wiki = WikiStore(base_dir=tmp_dir / "wiki")
    vector = InMemoryVectorStore()
    embedding = FakeEmbeddingProvider()
    session_factory = _fresh_session_factory()

    # K distinct pages whose title matches the query term (lexical match), so
    # search_pages returns several. Distinct titles keep the pages > 1 while
    # every one still contains the query term.
    for index in range(page_count):
        suffix = f" parte {index}" if index else ""
        wiki.create_page(
            _wiki_page(
                f"p-{index}",
                title=f"{query}{suffix}",
                topic="assunto",
                content=f"Conteúdo curado {index} sobre {query}.",
            )
        )

    service = _service(session_factory, wiki, vector, embedding, FakeLlmProvider())
    session_id = service.new_session()

    # Reference of truth: what the retrieval actually recovered.
    retrieval = service.retrieve_context(query)
    assert retrieval.answered_from == "wiki"
    expected_page_ids = {page.id for page in retrieval.wiki_pages}
    assert expected_page_ids  # the primary retrieval did recover pages

    response = service.ask(session_id, query)

    assert isinstance(response, ChatResponse)
    assert response.status == "ok"
    assert response.answered_from == "wiki"
    # Every citation is a wiki_page reference.
    assert all(s.kind == SourceKind.WIKI_PAGE for s in response.sources)
    # Exactly one reference per distinct recovered page — no duplicates.
    source_page_ids = [s.page_id for s in response.sources]
    assert len(source_page_ids) == len(set(source_page_ids))  # no duplicate pages
    assert set(source_page_ids) == expected_page_ids
    # Chunk-shaped identity never leaks on the wiki path.
    assert all(s.document_id is None and s.document_name is None for s in response.sources)


# --------------------------------------------------------------------------- #
# Scenario 2 — FALLBACK path: one chunk reference per distinct document
# --------------------------------------------------------------------------- #
@settings(max_examples=100)
@given(
    query=_query,
    # Each entry is the document index a chunk belongs to; repeats model several
    # chunks from the same document. Up to 3 distinct documents, up to 6 chunks.
    doc_indices=st.lists(
        st.integers(min_value=0, max_value=2), min_size=1, max_size=6
    ),
)
def test_ask_fallback_path_sources_are_exactly_distinct_documents(
    tmp_path_factory, query, doc_indices
):
    """Feature: ai-wiki, Property 11: Referências de origem correspondem às
    fontes efetivamente usadas.

    On the fallback path, the citations returned by ``ask`` are exactly the set
    of distinct documents among the chunks effectively recovered by the vector
    fallback: one ``chunk`` reference per distinct ``document_id``, all of kind
    ``chunk``, with no duplicates — several chunks from the same document
    collapse to a single citation.
    """
    tmp_dir: Path = tmp_path_factory.mktemp("fallback_case")
    wiki = WikiStore(base_dir=tmp_dir / "wiki")
    vector = InMemoryVectorStore()
    embedding = FakeEmbeddingProvider()
    session_factory = _fresh_session_factory()

    # A wiki page that shares NO term with the query so the primary retrieval is
    # insufficient and the vector fallback is exercised. The query alphabet is
    # a..z; the filler uses digits/uppercase only, guaranteeing disjoint terms.
    wiki.create_page(
        _wiki_page(
            "p-nomatch",
            title="ZZZ 111",
            topic="TOPICO 222",
            content="CONTEUDO 333 SEM SOBREPOSICAO.",
        )
    )

    # Chunks whose embedding equals embed_text(query) → cosine similarity 1.0,
    # comfortably above the 0.7 threshold, so every chunk is retrieved. The
    # chunk text is unique per chunk (so add_chunks does not overwrite) while
    # still embedding to the query vector via the shared query token.
    chunks: list[ChunkRecord] = []
    for chunk_index, doc_index in enumerate(doc_indices):
        chunks.append(
            _chunk(
                embedding,
                query,  # embeds to the query vector → score 1.0
                chunk_id=f"c-{chunk_index}",
                document_id=f"doc-{doc_index}",
                document_name=f"fonte-{doc_index}.txt",
            )
        )
    vector.add_chunks(chunks)

    service = _service(session_factory, wiki, vector, embedding, FakeLlmProvider())
    session_id = service.new_session()

    # Reference of truth: the distinct documents among the chunks the fallback
    # actually recovered (the vector store applies threshold + top-5 cut).
    retrieval = service.retrieve_context(query)
    assert retrieval.answered_from == "fallback"
    expected_document_ids = {item.chunk.document_id for item in retrieval.chunks}
    assert expected_document_ids  # the fallback did recover chunks

    response = service.ask(session_id, query)

    assert isinstance(response, ChatResponse)
    assert response.status == "ok"
    assert response.answered_from == "fallback"
    # Every citation is a chunk reference.
    assert all(s.kind == SourceKind.CHUNK for s in response.sources)
    # Exactly one reference per distinct recovered document — no duplicates.
    source_document_ids = [s.document_id for s in response.sources]
    assert len(source_document_ids) == len(set(source_document_ids))  # no dup docs
    assert set(source_document_ids) == expected_document_ids
    # Wiki-shaped identity never leaks on the fallback path.
    assert all(s.page_id is None and s.page_title is None for s in response.sources)
