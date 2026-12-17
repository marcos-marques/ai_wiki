"""Teste de exemplo: escopo restrito sem contexto suficiente (tarefa 18.4).

Caso determinístico do Escopo_de_Documentos (design.md "Servico_Chat",
R3.14): quando o ``ask`` é confinado a um Escopo_de_Documentos cujo(s)
documento(s) não possuem conteúdo recuperável — nenhuma página de wiki
intersectando o escopo e nenhum chunk do escopo com score >= 0.7 — a
recuperação é insuficiente e o serviço responde "sem informação suficiente"
(``status="no_relevant_context"`` com ``NO_RELEVANT_CONTEXT_MESSAGE``) **sem
invocar a LLM**. Este é o mesmo caminho da Property 12, agora exercido pelo
recorte de escopo.

Ponto-chave do arranjo: a base de conhecimento NÃO está vazia — ela contém
uma página de wiki e um chunk pertencentes a ``doc-A``. Assim o ramo
``empty_kb`` (R3.10) não dispara, e a insuficiência resulta puramente do
escopo restrito a ``doc-B`` (que não tem conteúdo), isolando o comportamento
sob teste.

Colaboradores determinísticos: ``WikiStore`` de sistema de arquivos em
``tmp_path``, ``InMemoryVectorStore``, ``FakeEmbeddingProvider``, um
``SpyLlm`` que registra chamadas a ``generate_answer`` (para assegurar que a
LLM NUNCA é invocada) e SQLite ``:memory:``. Sem modelo real, rede ou ChromaDB.

_Requirements: 3.14_
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.models.db import init_db, make_engine, make_session_factory
from app.models.domain import ChunkRecord, WikiPage
from app.providers.fakes import FakeEmbeddingProvider, FakeLlmProvider
from app.services.chat import NO_RELEVANT_CONTEXT_MESSAGE, Servico_Chat
from app.stores.vector_store import InMemoryVectorStore
from app.stores.wiki_store import WikiStore

_NOW = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


class SpyLlm(FakeLlmProvider):
    """LLM que conta as chamadas a ``generate_answer``.

    Usado para asseverar que, no caminho de insuficiência (Property 12 sob
    escopo), a LLM NUNCA é invocada — o contador deve permanecer em zero.
    """

    def __init__(self) -> None:
        super().__init__()
        self.generate_answer_calls = 0

    def generate_answer(self, question: str, context: str, history: str = "") -> str:
        self.generate_answer_calls += 1
        return super().generate_answer(question, context, history)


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


def _wiki_page_from_doc(
    page_id: str, *, title: str, topic: str, content: str, document_id: str
) -> WikiPage:
    return WikiPage(
        id=page_id,
        path="",  # WikiStore.create_page deriva o path real.
        title=title,
        topic=topic,
        content=content,
        related_page_ids=[],
        source_document_ids=[document_id],
        created_at=_NOW,
        updated_at=_NOW,
    )


def _chunk_matching(
    embedding: FakeEmbeddingProvider,
    text: str,
    *,
    chunk_id: str,
    document_id: str,
    document_name: str,
) -> ChunkRecord:
    """Chunk cujo embedding é o embedding de ``text`` (match perfeito).

    Como o embedding da pergunta também é ``embed_text(text)``, a similaridade
    é 1.0 (>= 0.7) e o chunk SERIA recuperado — desde que o escopo o inclua.
    """
    return ChunkRecord(
        chunk_id=chunk_id,
        document_id=document_id,
        document_name=document_name,
        text=text,
        embedding=embedding.embed_text(text),
    )


def test_restricted_scope_without_context_signals_insufficient_without_llm(
    session_factory, wiki, vector, embedding
):
    """Escopo em doc-B (sem conteúdo) → no_relevant_context, LLM não invocada.

    A base contém conteúdo apenas de ``doc-A`` (página de wiki + chunk), logo
    não está vazia. A pergunta usa o texto exato do conteúdo de ``doc-A`` (para
    que, na base inteira, tanto a wiki quanto o fallback casariam), mas o escopo
    é restrito a ``doc-B``: a página de doc-A é descartada por não intersectar o
    escopo e o fallback confinado a doc-B não encontra chunk >= 0.7. Resultado:
    "sem informação suficiente" sem qualquer chamada à LLM (R3.14 / Property 12).
    """
    query = "Kubernetes networking"

    # Conteúdo pertencente somente a doc-A → base NÃO vazia (empty_kb não dispara).
    wiki.create_page(
        _wiki_page_from_doc(
            "p-A",
            title="Kubernetes networking",
            topic="Kubernetes",
            content=query,
            document_id="doc-A",
        )
    )
    vector.add_chunks(
        [
            _chunk_matching(
                embedding,
                query,
                chunk_id="c-A",
                document_id="doc-A",
                document_name="fonte-a.txt",
            )
        ]
    )

    llm = SpyLlm()
    service = Servico_Chat(
        session_factory=session_factory,
        wiki_store=wiki,
        vector_store=vector,
        embedding_provider=embedding,
        llm_provider=llm,
    )
    session_id = service.new_session()

    # Escopo restrito a doc-B, que não possui conteúdo algum.
    response = service.ask(session_id, query, document_ids=["doc-B"])

    # Recuperação insuficiente dentro do escopo → sinal de "sem informação
    # suficiente" (mesmo caminho da Property 12).
    assert response.status == "no_relevant_context"
    assert response.message == NO_RELEVANT_CONTEXT_MESSAGE
    assert response.answer is None
    assert response.sources == []
    assert response.answered_from is None

    # A LLM NUNCA foi invocada nesse caminho (R3.14).
    assert llm.generate_answer_calls == 0
