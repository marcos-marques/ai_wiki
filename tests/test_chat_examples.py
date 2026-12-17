"""Example/state tests for the deterministic chat outcomes (task 10.11).

These are *example/state* tests (não-Hypothesis), focados nos casos
determinísticos da Testing Strategy do design (design.md "Testing Strategy" →
"Casos determinísticos") com asserções sobre a MENSAGEM exibida ao usuário:

- **Base vazia → orientação para enviar arquivos** (R3.10): ``status="empty_kb"``
  e ``message == EMPTY_KB_MESSAGE`` (o texto orienta enviar arquivos antes do
  chat).
- **Falha da LLM com mensagem e sugestão** (R3.6, R6.2): ``status="llm_failure"``
  e ``message == LLM_UNAVAILABLE_MESSAGE`` (convida a tentar novamente), com o
  histórico previamente existente preservado.
- **Timeout de geração** (R3.6): ``answer_runner`` que lança ``AnswerTimeout`` →
  ``status="timeout"`` e ``message == LLM_UNAVAILABLE_MESSAGE``, com o histórico
  preservado.
- **Timeout de requisição de chat de 60s** (R6.3): o *enforcement* dos 60s da
  requisição total é da camada REST (tarefa 12.2), não do ``Servico_Chat.ask``;
  aqui cobrimos apenas o que é observável no serviço — que
  ``request_timeout_seconds`` está configurado/acessível e assume o padrão de
  ``REQUEST_TIMEOUT_SECONDS`` (60s), sendo sobreponível na injeção. Ver o
  comentário no teste correspondente.

Diferente de ``tests/test_chat_ask.py`` (tarefa 10.8), que valida os caminhos
felizes e a mecânica do ``ask`` com histórico vazio, estes testes focam na
MENSAGEM ao usuário e semeiam histórico pré-existente para tornar observável a
sua preservação nos caminhos de falha/timeout.

Colaboradores determinísticos: ``WikiStore`` de sistema de arquivos em
``tmp_path``, ``InMemoryVectorStore``, ``FakeEmbeddingProvider``,
``FakeLlmProvider`` e SQLite ``:memory:``. Sem modelo real, rede ou ChromaDB.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from itertools import count
from pathlib import Path

import pytest

from app.constants import REQUEST_TIMEOUT_SECONDS
from app.enums import ChatRole
from app.models.db import init_db, make_engine, make_session_factory
from app.models.domain import ChatMessage, WikiPage
from app.providers.fakes import FakeEmbeddingProvider, FakeLlmProvider
from app.services.chat import (
    EMPTY_KB_MESSAGE,
    LLM_UNAVAILABLE_MESSAGE,
    AnswerTimeout,
    Servico_Chat,
)
from app.stores.vector_store import InMemoryVectorStore
from app.stores.wiki_store import WikiStore

_NOW = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


# --------------------------------------------------------------------------- #
# Test doubles / helpers
# --------------------------------------------------------------------------- #
class RaisingLlm(FakeLlmProvider):
    """LLM cujo ``generate_answer`` sempre falha — o caminho de falha (R3.6)."""

    def generate_answer(self, question: str, context: str, history: str = "") -> str:
        raise RuntimeError("modelo indisponível")


def _sequential_ids():
    """Gerador de ids determinístico e lexicograficamente crescente.

    Ids crescentes mantêm a ordem USER-antes-de-ASSISTANT inequívoca quando as
    mensagens de uma troca compartilham o ``created_at`` padrão.
    """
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
    request_timeout_seconds: float | None = None,
) -> Servico_Chat:
    kwargs = dict(
        session_factory=session_factory,
        id_generator=_sequential_ids(),
        wiki_store=wiki,
        vector_store=vector,
        embedding_provider=embedding,
        llm_provider=llm,
        answer_runner=answer_runner,
    )
    if request_timeout_seconds is not None:
        kwargs["request_timeout_seconds"] = request_timeout_seconds
    return Servico_Chat(**kwargs)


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


def _seed_history(service: Servico_Chat, session_id: str) -> list[str]:
    """Semeia uma troca pré-existente e retorna os ids na ordem cronológica.

    Usa ``created_at`` distintos (crescentes) para que a ordenação cronológica
    de ``get_history`` seja inequívoca, tornando a asserção de preservação do
    histórico determinística.
    """
    service.append_message(
        ChatMessage(
            id="seed-user",
            session_id=session_id,
            role=ChatRole.USER,
            content="pergunta anterior",
            created_at=_NOW,
        )
    )
    service.append_message(
        ChatMessage(
            id="seed-assistant",
            session_id=session_id,
            role=ChatRole.ASSISTANT,
            content="resposta anterior",
            created_at=_NOW + timedelta(seconds=1),
        )
    )
    return ["seed-user", "seed-assistant"]


# --------------------------------------------------------------------------- #
# Base vazia → orienta enviar arquivos (R3.10)
# --------------------------------------------------------------------------- #
def test_empty_base_message_guides_user_to_upload_files(
    session_factory, wiki, vector, embedding
):
    """Base sem páginas de wiki nem chunks → empty_kb com a mensagem-guia."""
    service = _service(session_factory, wiki, vector, embedding, FakeLlmProvider())
    session_id = service.new_session()

    response = service.ask(session_id, "qualquer pergunta")

    assert response.status == "empty_kb"
    # A mensagem orienta explicitamente a enviar arquivos antes do chat (R3.10).
    assert response.message == EMPTY_KB_MESSAGE
    assert "Envie arquivos" in response.message
    assert response.answer is None
    assert response.sources == []


# --------------------------------------------------------------------------- #
# Falha da LLM → mensagem com sugestão de nova tentativa, histórico preservado
# (R3.6, R6.2)
# --------------------------------------------------------------------------- #
def test_llm_failure_message_suggests_retry_and_preserves_history(
    session_factory, wiki, vector, embedding
):
    wiki.create_page(
        _wiki_page("p-1", title="Assunto", topic="T", content="Conteúdo curado.")
    )
    # Runner inline (sem orçamento) para que o erro da LLM aflore e vire
    # ``llm_failure``.
    service = _service(
        session_factory,
        wiki,
        vector,
        embedding,
        RaisingLlm(),
        answer_runner=lambda thunk, _t: thunk(),
    )
    session_id = service.new_session()
    seeded = _seed_history(service, session_id)

    response = service.ask(session_id, "Assunto")

    assert response.status == "llm_failure"
    # Mensagem amigável que convida a tentar novamente (R3.6, R6.2).
    assert response.message == LLM_UNAVAILABLE_MESSAGE
    assert "tente novamente" in response.message
    assert response.answer is None
    assert response.sources == []
    # Histórico pré-existente preservado intacto (nada persistido na falha).
    history = service.get_history(session_id)
    assert [m.id for m in history] == seeded


# --------------------------------------------------------------------------- #
# Timeout de geração → mesma mensagem de nova tentativa, histórico preservado
# (R3.6)
# --------------------------------------------------------------------------- #
def test_generation_timeout_message_suggests_retry_and_preserves_history(
    session_factory, wiki, vector, embedding
):
    wiki.create_page(
        _wiki_page("p-1", title="Assunto", topic="T", content="Conteúdo curado.")
    )

    def _timing_out_runner(thunk, timeout_seconds):
        raise AnswerTimeout("geração excedeu o limite")

    service = _service(
        session_factory,
        wiki,
        vector,
        embedding,
        FakeLlmProvider(),
        answer_runner=_timing_out_runner,
    )
    session_id = service.new_session()
    seeded = _seed_history(service, session_id)

    response = service.ask(session_id, "Assunto")

    assert response.status == "timeout"
    # Timeout e falha compartilham a mesma mensagem de nova tentativa (R3.6).
    assert response.message == LLM_UNAVAILABLE_MESSAGE
    assert "tente novamente" in response.message
    assert response.answer is None
    assert response.sources == []
    # Histórico pré-existente preservado (nada persistido no timeout).
    history = service.get_history(session_id)
    assert [m.id for m in history] == seeded


# --------------------------------------------------------------------------- #
# Timeout de requisição de chat de 60s (R6.3)
# --------------------------------------------------------------------------- #
def test_request_timeout_budget_defaults_to_sixty_seconds(
    session_factory, wiki, vector, embedding
):
    """R6.3: o orçamento de 60s da requisição total está configurado no serviço.

    NOTA DE ESCOPO: o *enforcement* de encerrar a requisição ao ultrapassar os
    60s (com a mensagem "tempo de resposta excedido") é da camada REST — tarefa
    12.2 (design.md "Chat (Servico_Chat)", linha R6.3). O ``Servico_Chat.ask``
    não impõe esse limite de requisição; o limite interno que ``ask`` aplica é o
    orçamento de geração de 30s (R3.6, coberto pelos testes de timeout acima).

    O que é observável no serviço, e portanto o que este teste assevera, é que o
    orçamento de requisição está acessível e assume o padrão de
    ``REQUEST_TIMEOUT_SECONDS`` (60s), pronto para a camada REST consumir. Não
    inventamos comportamento inexistente no serviço.
    """
    service = _service(session_factory, wiki, vector, embedding, FakeLlmProvider())

    assert REQUEST_TIMEOUT_SECONDS == 60
    assert service._request_timeout_seconds == REQUEST_TIMEOUT_SECONDS


def test_request_timeout_budget_is_injectable(
    session_factory, wiki, vector, embedding
):
    """O orçamento de requisição de 60s pode ser sobreposto na injeção (R6.3).

    Confirma que o valor é um parâmetro de configuração do serviço (e não um
    literal fixo), permitindo à camada REST/testes ajustar o prazo de 60s.
    """
    service = _service(
        session_factory,
        wiki,
        vector,
        embedding,
        FakeLlmProvider(),
        request_timeout_seconds=5.0,
    )

    assert service._request_timeout_seconds == 5.0
