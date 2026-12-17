"""Teste de propriedade para o confinamento da recuperação ao Escopo_de_Documentos (tarefa 18.3).

Feature: ai-wiki, Property 17: Confinamento da recuperação ao Escopo_de_Documentos

Enunciado do design (design.md "Property 17"): *para qualquer* pergunta válida
sobre uma base não vazia com um Escopo_de_Documentos não vazio, todo item usado
como contexto pertence ao escopo — cada Pagina_Wiki considerada tem ao menos um
id em ``source_document_ids`` dentro do escopo e cada Chunk do fallback tem
``document_id`` dentro do escopo — e nenhum item fora do escopo é usado como
contexto ou citado. Quando o escopo é ausente/vazio, a recuperação considera a
base inteira (comportamento idêntico às Properties 8 e 13).

**Validates: Requirements 3.12, 3.13, 3.15**

Estratégia
----------
Cada exemplo povoa, de ponta a ponta:

- um ``WikiStore`` real (em diretório temporário por exemplo) com páginas
  marcadas para ``source_document_ids`` distintos, cujos títulos compartilham o
  token de consulta para casar deterministicamente em ``search_pages``;
- um ``InMemoryVectorStore`` com chunks espalhados por vários documentos, com
  embeddings gerados pelo ``FakeEmbeddingProvider`` (o mesmo usado para embutir
  a pergunta), de modo que a similaridade dos chunks "relevantes" seja 1.0 e
  eles cruzem o limiar de 0,7.

Sorteia-se então um escopo não vazio (subconjunto dos ids de documento
presentes) e verifica-se, chamando ``retrieve_context`` **e** ``ask``:

1. Confinamento do contexto: toda página recuperada intersecta o escopo e todo
   chunk recuperado tem ``document_id`` no escopo (R3.12).
2. Confinamento das citações: cada ``SourceReference`` no ``ChatResponse``
   refere apenas fontes dentro do escopo (R3.15).
3. Equivalência do escopo vazio/``None``: ``retrieve_context`` com escopo
   ``None`` e com ``[]`` produz o mesmo resultado que a chamada sem escopo, ou
   seja, considera a base inteira (R3.13).

Nenhum mock da lógica sob teste é usado: o ``WikiStore`` é o real, o
``InMemoryVectorStore`` é o real e os providers são os fakes determinísticos.
"""

from __future__ import annotations

import tempfile
from datetime import datetime, timezone
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.enums import SourceKind
from app.models.db import init_db, make_engine, make_session_factory
from app.models.domain import ChunkRecord, WikiPage
from app.providers.fakes import FakeEmbeddingProvider, FakeLlmProvider
from app.services.chat import RetrievalResult, Servico_Chat
from app.stores.vector_store import InMemoryVectorStore
from app.stores.wiki_store import WikiStore

_NOW = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

# The full pool of document ids the fixtures draw from. Wiki pages and chunks
# are tagged to ids from this pool so scopes routinely include some documents
# and exclude others.
_DOC_IDS = [f"doc-{i}" for i in range(6)]

# A single, shared query token that every relevant wiki page's title carries,
# so ``search_pages`` matches lexically regardless of which page survives the
# scope filter. Kept distinct from anything else in the page bodies.
_QUERY = "alfa"


def _wiki_page(page_id: str, source_document_ids: list[str]) -> WikiPage:
    """A wiki page whose title carries the query token and that is derived from
    ``source_document_ids`` — so it matches ``_QUERY`` lexically and its scope
    membership is exactly ``source_document_ids``."""
    return WikiPage(
        id=page_id,
        path="",  # WikiStore.create_page derives the real path.
        title=f"{_QUERY} pagina {page_id}",
        topic="Topico",
        content=f"Conteudo da pagina {page_id}.",
        related_page_ids=[],
        source_document_ids=list(source_document_ids),
        created_at=_NOW,
        updated_at=_NOW,
    )


def _matching_chunk(
    embedding: FakeEmbeddingProvider, chunk_id: str, document_id: str
) -> ChunkRecord:
    """A chunk whose embedding is the query embedding (cosine == 1.0), so it
    clears the 0.7 threshold whenever it is inside the scope."""
    return ChunkRecord(
        chunk_id=chunk_id,
        document_id=document_id,
        document_name=f"{document_id}.txt",
        text=_QUERY,
        embedding=embedding.embed_text(_QUERY),
    )


def _make_service(
    wiki: WikiStore,
    vector: InMemoryVectorStore,
    embedding: FakeEmbeddingProvider,
) -> Servico_Chat:
    """A fully wired ``Servico_Chat`` over an in-memory sqlite metadata DB."""
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    session_factory = make_session_factory(engine)
    return Servico_Chat(
        session_factory=session_factory,
        wiki_store=wiki,
        vector_store=vector,
        embedding_provider=embedding,
        llm_provider=FakeLlmProvider(),
    )


# --------------------------------------------------------------------------- #
# Generators
# --------------------------------------------------------------------------- #
# Each wiki page is tagged to a non-empty set of source documents drawn from the
# pool; pages routinely span one or several documents.
_page_sources = st.lists(
    st.sampled_from(_DOC_IDS), min_size=1, max_size=3, unique=True
)


@st.composite
def _populations(draw: st.DrawFn) -> tuple[list[WikiPage], list[ChunkRecord]]:
    """Draw a wiki population (pages with distinct source docs) and a chunk
    population (chunks spread across distinct documents)."""
    n_pages = draw(st.integers(min_value=0, max_value=4))
    pages = [
        _wiki_page(f"p-{i}", draw(_page_sources)) for i in range(n_pages)
    ]
    n_chunks = draw(st.integers(min_value=0, max_value=8))
    chunks_docs = [draw(st.sampled_from(_DOC_IDS)) for _ in range(n_chunks)]
    return pages, chunks_docs


def _all_docs(pages: list[WikiPage], chunk_docs: list[str]) -> list[str]:
    """Every document id present in the base (page sources + chunk docs)."""
    present: set[str] = set(chunk_docs)
    for page in pages:
        present.update(page.source_document_ids)
    return sorted(present)


def _in_scope_pages(result: RetrievalResult, scope: set[str]) -> bool:
    return all(
        scope.intersection(page.source_document_ids)
        for page in result.wiki_pages
    )


def _in_scope_chunks(result: RetrievalResult, scope: set[str]) -> bool:
    return all(item.chunk.document_id in scope for item in result.chunks)


# --------------------------------------------------------------------------- #
# Property 17 — confinement of context and citations to the scope
# --------------------------------------------------------------------------- #
@settings(max_examples=150, suppress_health_check=[HealthCheck.too_slow])
@given(
    population=_populations(),
    scope_size=st.integers(min_value=1, max_value=6),
    scope_seed=st.integers(min_value=0, max_value=1_000_000),
)
def test_retrieval_and_citations_confined_to_scope(
    population: tuple[list[WikiPage], list[str]],
    scope_size: int,
    scope_seed: int,
) -> None:
    """Feature: ai-wiki, Property 17: Confinamento da recuperação ao Escopo_de_Documentos

    Com um Escopo_de_Documentos não vazio, todo item de contexto (página wiki ou
    chunk) pertence ao escopo e toda citação refere apenas fontes dentro do
    escopo.

    Validates: Requirements 3.12, 3.13, 3.15
    """
    pages, chunk_docs = population
    embedding = FakeEmbeddingProvider()

    with tempfile.TemporaryDirectory() as tmp:
        wiki = WikiStore(base_dir=Path(tmp) / "wiki")
        for page in pages:
            wiki.create_page(page)
        vector = InMemoryVectorStore()
        vector.add_chunks(
            [
                _matching_chunk(embedding, f"c-{i}", doc)
                for i, doc in enumerate(chunk_docs)
            ]
        )

        # A non-empty scope drawn from the documents actually present, plus one
        # always-absent id (to prove out-of-scope ids are inert). If nothing is
        # present the scope is just the absent id (still non-empty).
        present = _all_docs(pages, chunk_docs)
        candidate_ids = present + ["doc-absent"]
        start = scope_seed % len(candidate_ids)
        rotated = candidate_ids[start:] + candidate_ids[:start]
        scope_list = rotated[:scope_size]
        scope = set(scope_list)

        service = _make_service(wiki, vector, embedding)

        # -- retrieve_context under the scope --------------------------------
        result = service.retrieve_context(_QUERY, document_ids=scope_list)

        # (a) Confinamento do contexto (R3.12): toda página intersecta o escopo
        #     e todo chunk pertence ao escopo.
        assert _in_scope_pages(result, scope)
        assert _in_scope_chunks(result, scope)

        # -- ask under the same scope: citations must also be confined -------
        session_id = service.new_session()
        response = service.ask(session_id, _QUERY, document_ids=scope_list)

        # (b) Confinamento das citações (R3.15): cada SourceReference refere
        #     apenas fontes dentro do escopo.
        for source in response.sources:
            if source.kind == SourceKind.WIKI_PAGE:
                # A citação wiki-page deve referir uma página recuperada cujas
                # fontes intersectam o escopo.
                cited = [p for p in result.wiki_pages if p.id == source.page_id]
                assert cited, "citação wiki fora do conjunto recuperado"
                assert scope.intersection(cited[0].source_document_ids)
            else:  # SourceKind.CHUNK
                assert source.document_id in scope

        # A resposta e as citações são consistentes com a origem: quando houve
        # contexto suficiente, a origem casa; caso contrário, não há citação
        # (base vazia ⇒ "empty_kb"; base não vazia sem contexto no escopo ⇒
        # "no_relevant_context"). Nos dois casos sem sucesso não há fontes.
        if result.sufficient:
            assert response.status == "ok"
            assert response.answered_from == result.answered_from
        else:
            assert response.status in {"no_relevant_context", "empty_kb"}
            assert response.sources == []


# --------------------------------------------------------------------------- #
# Property 17 (2ª parte) — escopo vazio/None equivale à base inteira (R3.13)
# --------------------------------------------------------------------------- #
@settings(max_examples=150, suppress_health_check=[HealthCheck.too_slow])
@given(population=_populations())
def test_empty_or_none_scope_equals_whole_base(
    population: tuple[list[WikiPage], list[str]],
) -> None:
    """Feature: ai-wiki, Property 17: Confinamento da recuperação ao Escopo_de_Documentos

    Escopo ausente (``None``) ou vazio (``[]``) produz exatamente o mesmo
    resultado de recuperação que a chamada sem escopo — a base inteira é
    considerada (comportamento idêntico às Properties 8 e 13).

    Validates: Requirements 3.13
    """
    pages, chunk_docs = population
    embedding = FakeEmbeddingProvider()

    with tempfile.TemporaryDirectory() as tmp:
        wiki = WikiStore(base_dir=Path(tmp) / "wiki")
        for page in pages:
            wiki.create_page(page)
        vector = InMemoryVectorStore()
        vector.add_chunks(
            [
                _matching_chunk(embedding, f"c-{i}", doc)
                for i, doc in enumerate(chunk_docs)
            ]
        )
        service = _make_service(wiki, vector, embedding)

        baseline = service.retrieve_context(_QUERY)
        none_scope = service.retrieve_context(_QUERY, document_ids=None)
        empty_scope = service.retrieve_context(_QUERY, document_ids=[])

        def _fingerprint(result: RetrievalResult):
            return (
                result.answered_from,
                result.sufficient,
                result.fallback_invoked,
                [p.id for p in result.wiki_pages],
                [(item.chunk.chunk_id, item.score) for item in result.chunks],
            )

        assert _fingerprint(none_scope) == _fingerprint(baseline)
        assert _fingerprint(empty_scope) == _fingerprint(baseline)
