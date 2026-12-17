"""Testes de exemplo para derivação de título e listagem de sessões (tarefa 19.4).

Cobre, de forma determinística e em memória, o comportamento da sidebar de
conversas do ``Servico_Chat``:

- **Título provisório antes da 1ª pergunta**: logo após ``new_session`` a
  sessão existe com o título provisório (:data:`PROVISIONAL_SESSION_TITLE`),
  recuperável via ``get_session`` (R5.9).
- **Título derivado após a 1ª pergunta**: uma pergunta bem-sucedida via ``ask``
  substitui o provisório pelo título derivado (``_derive_title``), incluindo a
  truncagem a ``MAX_SESSION_TITLE_CHARS`` (60) caracteres (R5.9, R5.10).
- **Listagem ordenada por atividade**: ``list_sessions`` retorna as sessões
  ordenadas por ``updated_at`` decrescente — a conversa com atividade mais
  recente vem primeiro, independentemente da ordem de criação (R5.7).
- **Nova conversa preserva as anteriores**: criar novas sessões não remove nem
  torna inacessíveis as já existentes; todas continuam na listagem (para N ≤ 50)
  e recuperáveis via ``get_session`` (R5.6).
- **Limite de 50**: ``list_sessions`` nunca devolve mais que
  ``MAX_LISTED_SESSIONS`` (50) sessões (R5.7).

Colaboradores determinísticos: ``WikiStore`` de sistema de arquivos em
``tmp_path`` povoado com uma página que casa a pergunta (para que ``ask`` tenha
sucesso pelo caminho da wiki), ``InMemoryVectorStore``, ``FakeEmbeddingProvider``,
``FakeLlmProvider`` e um metastore SQLite ``:memory:``. Sem modelo real, rede ou
ChromaDB.

Requisitos: 5.6, 5.7, 5.9, 5.10.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from itertools import count
from pathlib import Path

import pytest

from app.constants import MAX_LISTED_SESSIONS, MAX_SESSION_TITLE_CHARS
from app.models.db import init_db, make_engine, make_session_factory
from app.models.domain import WikiPage
from app.providers.fakes import FakeEmbeddingProvider, FakeLlmProvider
from app.services.chat import PROVISIONAL_SESSION_TITLE, Servico_Chat

_NOW = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


# --------------------------------------------------------------------------- #
# Fixtures / helpers
# --------------------------------------------------------------------------- #
def _sequential_ids():
    """Gerador determinístico de ids lexicograficamente crescentes."""
    counter = count()
    return lambda: f"id-{next(counter):06d}"


@pytest.fixture()
def session_factory():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    return make_session_factory(engine)


@pytest.fixture()
def embedding() -> FakeEmbeddingProvider:
    return FakeEmbeddingProvider()


@pytest.fixture()
def wiki(tmp_path: Path):
    from app.stores.wiki_store import WikiStore

    return WikiStore(base_dir=tmp_path / "wiki")


@pytest.fixture()
def vector():
    from app.stores.vector_store import InMemoryVectorStore

    return InMemoryVectorStore()


def _service(session_factory, wiki, vector, embedding) -> Servico_Chat:
    return Servico_Chat(
        session_factory=session_factory,
        id_generator=_sequential_ids(),
        wiki_store=wiki,
        vector_store=vector,
        embedding_provider=embedding,
        llm_provider=FakeLlmProvider(),
    )


def _wiki_page(page_id: str, *, title: str, topic: str, content: str) -> WikiPage:
    return WikiPage(
        id=page_id,
        path="",  # WikiStore.create_page deriva o path real.
        title=title,
        topic=topic,
        content=content,
        related_page_ids=[],
        source_document_ids=["doc-1"],
        created_at=_NOW,
        updated_at=_NOW,
    )


# --------------------------------------------------------------------------- #
# 1. Título provisório antes da 1ª pergunta (R5.9)
# --------------------------------------------------------------------------- #
def test_new_session_starts_with_provisional_title(
    session_factory, wiki, vector, embedding
):
    service = _service(session_factory, wiki, vector, embedding)

    session_id = service.new_session()

    summary = service.get_session(session_id)
    assert summary is not None
    assert summary.session_id == session_id
    # Antes de qualquer pergunta, o título é o provisório (R5.9).
    assert summary.title == PROVISIONAL_SESSION_TITLE


# --------------------------------------------------------------------------- #
# 2. Título derivado após a 1ª pergunta bem-sucedida (R5.9, R5.10)
# --------------------------------------------------------------------------- #
def test_first_question_sets_derived_title(
    session_factory, wiki, vector, embedding
):
    query = "Kubernetes networking"
    wiki.create_page(
        _wiki_page(
            "p-1",
            title="Kubernetes networking",
            topic="Kubernetes",
            content="Conteúdo curado sobre a rede do Kubernetes.",
        )
    )
    service = _service(session_factory, wiki, vector, embedding)
    session_id = service.new_session()

    response = service.ask(session_id, query)
    assert response.status == "ok"  # garante que a 1ª pergunta teve sucesso

    summary = service.get_session(session_id)
    assert summary is not None
    # O provisório foi substituído pelo título derivado da 1ª pergunta (R5.9).
    assert summary.title != PROVISIONAL_SESSION_TITLE
    assert summary.title == Servico_Chat._derive_title(query)
    assert summary.title == query  # curto: não sofre truncagem


def test_first_question_title_is_truncated_to_sixty_chars(
    session_factory, wiki, vector, embedding
):
    # Pergunta com mais de 60 caracteres (com espaços repetidos) para exercitar
    # a normalização de espaços e a truncagem a MAX_SESSION_TITLE_CHARS (60).
    raw_question = "  Como   configurar   redes   e   políticas   de   seguranca   no   Kubernetes   em   producao  "
    normalized = " ".join(raw_question.split())
    assert len(normalized) > MAX_SESSION_TITLE_CHARS  # pré-condição do caso

    # A página casa por conteúdo compartilhado com a pergunta normalizada.
    wiki.create_page(
        _wiki_page(
            "p-1",
            title="Redes no Kubernetes",
            topic="Kubernetes",
            content=normalized,
        )
    )
    service = _service(session_factory, wiki, vector, embedding)
    session_id = service.new_session()

    response = service.ask(session_id, raw_question)
    assert response.status == "ok"

    summary = service.get_session(session_id)
    assert summary is not None
    # Título truncado exatamente a 60 caracteres normalizados (R5.9).
    assert len(summary.title) == MAX_SESSION_TITLE_CHARS
    assert summary.title == normalized[:MAX_SESSION_TITLE_CHARS]
    assert summary.title == Servico_Chat._derive_title(raw_question)


# --------------------------------------------------------------------------- #
# 3. list_sessions ordena por updated_at decrescente (R5.7)
# --------------------------------------------------------------------------- #
def test_list_sessions_orders_by_last_activity_desc(
    session_factory, wiki, vector, embedding
):
    query = "Assunto compartilhado"
    wiki.create_page(
        _wiki_page(
            "p-1",
            title="Assunto compartilhado",
            topic="Geral",
            content="Conteúdo do assunto compartilhado.",
        )
    )
    service = _service(session_factory, wiki, vector, embedding)

    # Cria três sessões em uma ordem...
    first = service.new_session()
    second = service.new_session()
    third = service.new_session()

    # ...mas pergunta na ORDEM INVERSA à de criação. Assim a ordenação por
    # atividade recente diverge da ordem de criação/id, provando que a lista
    # ordena por ``updated_at`` (e não pela criação). Um pequeno intervalo
    # garante ``updated_at`` distintos (resolução de microssegundos).
    for sid in (third, second, first):
        assert service.ask(sid, query).status == "ok"
        time.sleep(0.01)

    listed = [s.session_id for s in service.list_sessions()]
    # A última a receber pergunta (``first``) vem primeiro; a primeira a receber
    # pergunta (``third``) vem por último (R5.7).
    assert listed == [first, second, third]


# --------------------------------------------------------------------------- #
# 4. Nova conversa não remove nem esconde as anteriores (R5.6)
# --------------------------------------------------------------------------- #
def test_new_session_preserves_earlier_sessions(
    session_factory, wiki, vector, embedding
):
    service = _service(session_factory, wiki, vector, embedding)

    session_ids = [service.new_session() for _ in range(5)]

    # Todas as sessões aparecem na listagem (N = 5 <= 50)...
    listed_ids = {s.session_id for s in service.list_sessions()}
    assert listed_ids == set(session_ids)

    # ...e cada uma continua recuperável individualmente via get_session (R5.6).
    for sid in session_ids:
        summary = service.get_session(sid)
        assert summary is not None
        assert summary.session_id == sid

    # Iniciar mais uma conversa não afeta as anteriores.
    new_id = service.new_session()
    listed_after = {s.session_id for s in service.list_sessions()}
    assert set(session_ids).issubset(listed_after)
    assert new_id in listed_after
    for sid in session_ids:
        assert service.get_session(sid) is not None


# --------------------------------------------------------------------------- #
# 5. list_sessions limita a MAX_LISTED_SESSIONS (50) (R5.7)
# --------------------------------------------------------------------------- #
def test_list_sessions_caps_at_max_listed(
    session_factory, wiki, vector, embedding
):
    service = _service(session_factory, wiki, vector, embedding)

    total = MAX_LISTED_SESSIONS + 5  # 55 > 50
    for _ in range(total):
        service.new_session()

    listed = service.list_sessions()
    # Nunca mais que 50, ainda que existam mais sessões persistidas (R5.7).
    assert len(listed) == MAX_LISTED_SESSIONS
