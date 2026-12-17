"""Integration tests for the chat REST endpoints (task 12.2).

Exercises the FastAPI chat surface against in-memory / temporary collaborators
wired through ``app.dependency_overrides`` — mirroring ``test_api_documents``:

- a sqlite database (a single file under ``tmp_path``, shared across connections),
- a :class:`WikiStore` under ``tmp_path``,
- an :class:`InMemoryVectorStore`,
- the deterministic :class:`FakeEmbeddingProvider` / :class:`FakeLlmProvider`.

The ``Servico_Chat`` is built with those collaborators and injected via
``get_chat_service`` so ``ask`` runs the real hybrid Query flow end to end.
An answer runner with no time budget keeps generation deterministic (no real
timeout races).

Coverage:
- ``POST /chat/sessions`` creates a session (201, ``session_id``);
- ``POST .../messages`` with a populated base (a seeded wiki page) → 200 with
  ``answer`` + ``sources`` + ``answered_from == "wiki"`` (R3.5, R5.5);
- invalid question (empty / > 2000) → 400 with the length message (R3.2);
- empty base → 409 with the upload-guidance message (R3.10);
- ``GET .../messages`` after an exchange contains the question and the answer
  in chronological order (R3.8, R5.2).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import chat as chat_api
from app.enums import ChatRole
from app.main import create_app
from app.models.db import init_db, make_engine, make_session_factory
from app.models.domain import WikiPage
from app.providers.fakes import FakeEmbeddingProvider, FakeLlmProvider
from app.services.chat import Servico_Chat
from app.stores.vector_store import InMemoryVectorStore
from app.stores.wiki_store import WikiStore


def _no_timeout_runner(thunk, _timeout_seconds):
    """Run the generation with no time budget (deterministic, no real races)."""
    return thunk()


@pytest.fixture()
def context(tmp_path: Path):
    """Assemble the chat collaborators over tmp_path and expose them."""
    # A single-file sqlite DB under tmp_path is shared across the connections
    # the session factory opens (a bare ``:memory:`` DB would be per-connection).
    engine = make_engine(str(tmp_path / "metadata.db"))
    init_db(engine)
    session_factory = make_session_factory(engine)

    wiki_store = WikiStore(base_dir=tmp_path / "wiki")
    vector_store = InMemoryVectorStore()
    embedding = FakeEmbeddingProvider()
    llm = FakeLlmProvider()

    chat_service = Servico_Chat(
        session_factory=session_factory,
        wiki_store=wiki_store,
        vector_store=vector_store,
        embedding_provider=embedding,
        llm_provider=llm,
        answer_runner=_no_timeout_runner,
    )

    return {
        "session_factory": session_factory,
        "wiki_store": wiki_store,
        "vector_store": vector_store,
        "embedding": embedding,
        "chat_service": chat_service,
    }


@pytest.fixture()
def client(context) -> TestClient:
    """A TestClient with the chat service overridden by the fake-backed one."""
    app = create_app()
    app.dependency_overrides[chat_api.get_chat_service] = lambda: context["chat_service"]

    test_client = TestClient(app)
    test_client.app_state = context  # type: ignore[attr-defined]
    return test_client


def _seed_wiki_page(wiki_store: WikiStore) -> None:
    """Seed one wiki page whose title contains the term used by the question.

    The wiki retrieval is a deterministic lexical match, so a page titled
    "Pagamentos" is selected by a question mentioning "pagamentos" and the
    hybrid flow answers from the wiki (``answered_from == "wiki"``).
    """
    wiki_store.create_page(
        WikiPage(
            id="page-pagamentos",
            path="pages/page-pagamentos.md",
            title="Pagamentos",
            topic="Pagamentos",
            content="O fluxo de pagamentos aceita cartão e boleto.",
            source_document_ids=["doc-1"],
        )
    )


# --------------------------------------------------------------------------- #
# POST /chat/sessions
# --------------------------------------------------------------------------- #
def test_create_session_returns_id(client: TestClient) -> None:
    response = client.post("/chat/sessions")
    assert response.status_code == 201
    body = response.json()
    assert body["session_id"]


# --------------------------------------------------------------------------- #
# POST /chat/sessions/{id}/messages — populated base (wiki path)
# --------------------------------------------------------------------------- #
def test_send_message_with_populated_base_answers_from_wiki(client: TestClient) -> None:
    _seed_wiki_page(client.app_state["wiki_store"])  # type: ignore[attr-defined]
    session_id = client.post("/chat/sessions").json()["session_id"]

    response = client.post(
        f"/chat/sessions/{session_id}/messages",
        json={"question": "Como funcionam os pagamentos?"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["answered_from"] == "wiki"
    assert body["answer"]  # non-empty answer text
    assert len(body["sources"]) == 1
    source = body["sources"][0]
    assert source["kind"] == "wiki_page"
    assert source["page_id"] == "page-pagamentos"
    assert source["page_title"] == "Pagamentos"


# --------------------------------------------------------------------------- #
# POST /chat/sessions/{id}/messages — invalid length
# --------------------------------------------------------------------------- #
def test_send_empty_question_returns_400(client: TestClient) -> None:
    _seed_wiki_page(client.app_state["wiki_store"])  # type: ignore[attr-defined]
    session_id = client.post("/chat/sessions").json()["session_id"]

    response = client.post(
        f"/chat/sessions/{session_id}/messages",
        json={"question": ""},
    )

    assert response.status_code == 400
    assert response.json()["detail"]  # carries the length message


def test_send_too_long_question_returns_400(client: TestClient) -> None:
    _seed_wiki_page(client.app_state["wiki_store"])  # type: ignore[attr-defined]
    session_id = client.post("/chat/sessions").json()["session_id"]

    response = client.post(
        f"/chat/sessions/{session_id}/messages",
        json={"question": "a" * 2001},
    )

    assert response.status_code == 400
    assert response.json()["detail"]


# --------------------------------------------------------------------------- #
# POST /chat/sessions/{id}/messages — empty base
# --------------------------------------------------------------------------- #
def test_send_message_with_empty_base_returns_409(client: TestClient) -> None:
    # No wiki page and no chunk seeded → the knowledge base is empty (R3.10).
    session_id = client.post("/chat/sessions").json()["session_id"]

    response = client.post(
        f"/chat/sessions/{session_id}/messages",
        json={"question": "Qualquer pergunta válida?"},
    )

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert "arquivos" in detail.lower()  # guidance to upload files


# --------------------------------------------------------------------------- #
# GET /chat/sessions/{id}/messages — history after an exchange
# --------------------------------------------------------------------------- #
def test_history_after_exchange_contains_question_and_answer(client: TestClient) -> None:
    _seed_wiki_page(client.app_state["wiki_store"])  # type: ignore[attr-defined]
    session_id = client.post("/chat/sessions").json()["session_id"]

    ask = client.post(
        f"/chat/sessions/{session_id}/messages",
        json={"question": "Como funcionam os pagamentos?"},
    )
    assert ask.status_code == 200
    answer_text = ask.json()["answer"]

    history = client.get(f"/chat/sessions/{session_id}/messages")
    assert history.status_code == 200
    messages = history.json()

    assert len(messages) == 2
    # Chronological order: the user question first, then the assistant answer.
    assert messages[0]["role"] == ChatRole.USER.value
    assert messages[0]["content"] == "Como funcionam os pagamentos?"
    assert messages[0]["sources"] == []
    assert messages[1]["role"] == ChatRole.ASSISTANT.value
    assert messages[1]["content"] == answer_text
    # The assistant message carries the citation for the source used (R5.5).
    assert len(messages[1]["sources"]) == 1
    assert messages[1]["sources"][0]["kind"] == "wiki_page"


def test_history_empty_for_new_session(client: TestClient) -> None:
    session_id = client.post("/chat/sessions").json()["session_id"]
    response = client.get(f"/chat/sessions/{session_id}/messages")
    assert response.status_code == 200
    assert response.json() == []


# --------------------------------------------------------------------------- #
# Extended endpoints (task 20.4)
# --------------------------------------------------------------------------- #
# These tests exercise the extensions layered on the chat surface: the optional
# ``document_ids`` scope on ``POST .../messages`` (R3.12) and the recently-active
# session listing (``GET /chat/sessions``, R5.6/R5.7). They reuse the same
# fake-backed ``client`` fixture / dependency overrides as the tests above.


def _seed_scoped_bases(context) -> None:
    """Seed two documents so a question is answerable only within doc-A's scope.

    - doc-A: a wiki page whose title matches the question term ("pagamentos"),
      so the wiki-primary retrieval selects it (its ``source_document_ids`` is
      ``["doc-A"]``).
    - doc-B: a fallback chunk with unrelated text, so confining retrieval to
      ``["doc-B"]`` drops the doc-A page and the fallback finds nothing above
      the similarity threshold — "sem informação suficiente" (R3.12).
    """
    from app.models.domain import ChunkRecord

    wiki_store: WikiStore = context["wiki_store"]
    wiki_store.create_page(
        WikiPage(
            id="page-pagamentos",
            path="pages/page-pagamentos.md",
            title="Pagamentos",
            topic="Pagamentos",
            content="O fluxo de pagamentos aceita cartão e boleto.",
            source_document_ids=["doc-A"],
        )
    )

    # doc-B carries only unrelated content; its embedding is (deterministically)
    # near-orthogonal to the question's, so it scores below the 0.7 threshold.
    vector_store: InMemoryVectorStore = context["vector_store"]
    embedding: FakeEmbeddingProvider = context["embedding"]
    unrelated_text = "Política de férias e feriados do time de logística."
    vector_store.add_chunks(
        [
            ChunkRecord(
                chunk_id="chunk-b1",
                document_id="doc-B",
                document_name="doc-b.pdf",
                text=unrelated_text,
                embedding=embedding.embed_text(unrelated_text),
            )
        ]
    )


def test_message_without_document_ids_answers_from_whole_base(client: TestClient) -> None:
    """Omitting ``document_ids`` queries the whole base → answered from doc-A (R3.12)."""
    _seed_scoped_bases(client.app_state)  # type: ignore[attr-defined]
    session_id = client.post("/chat/sessions").json()["session_id"]

    response = client.post(
        f"/chat/sessions/{session_id}/messages",
        json={"question": "Como funcionam os pagamentos?"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["answer"]
    assert body["answered_from"] == "wiki"
    # The source references doc-A's wiki page (the only matching content).
    assert len(body["sources"]) == 1
    assert body["sources"][0]["kind"] == "wiki_page"
    assert body["sources"][0]["page_id"] == "page-pagamentos"


def test_message_scoped_to_document_without_content_has_no_relevant_context(
    client: TestClient,
) -> None:
    """Confining to doc-B (no matching content) → ``no_relevant_context`` (R3.12).

    The doc-A wiki page is filtered out of the scope and the doc-B fallback
    chunk scores below the threshold, so retrieval is insufficient: 200 with a
    null answer and the "sem informação" status. This proves the scope confines
    retrieval rather than falling back to the whole base.
    """
    _seed_scoped_bases(client.app_state)  # type: ignore[attr-defined]
    session_id = client.post("/chat/sessions").json()["session_id"]

    response = client.post(
        f"/chat/sessions/{session_id}/messages",
        json={
            "question": "Como funcionam os pagamentos?",
            "document_ids": ["doc-B"],
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "no_relevant_context"
    assert body["answer"] is None
    assert body["sources"] == []
    assert body["message"]  # carries the "sem informação suficiente" text


# --------------------------------------------------------------------------- #
# GET /chat/sessions — ordering & shape (R5.6, R5.7)
# --------------------------------------------------------------------------- #
def test_list_sessions_empty_returns_empty_list(client: TestClient) -> None:
    response = client.get("/chat/sessions")
    assert response.status_code == 200
    assert response.json() == []


def test_list_sessions_ordered_by_last_activity_with_expected_shape(
    client: TestClient,
) -> None:
    """Sessions come back ordered by ``updated_at`` desc, each fully shaped.

    Three sessions are created and then driven with answers in a controlled
    order; every successful answer bumps ``updated_at``. The listing must return
    the most recently active session first (R5.6, R5.7), and each item must
    carry ``session_id``/``title``/``created_at``/``updated_at``.
    """
    _seed_wiki_page(client.app_state["wiki_store"])  # type: ignore[attr-defined]

    first = client.post("/chat/sessions").json()["session_id"]
    second = client.post("/chat/sessions").json()["session_id"]
    third = client.post("/chat/sessions").json()["session_id"]

    # Drive activity so last-activity order becomes second < first < third
    # (each answer bumps that session's updated_at to "now").
    for session_id in (second, first, third):
        answer = client.post(
            f"/chat/sessions/{session_id}/messages",
            json={"question": "Como funcionam os pagamentos?"},
        )
        assert answer.status_code == 200

    response = client.get("/chat/sessions")
    assert response.status_code == 200
    body = response.json()

    assert [item["session_id"] for item in body] == [third, first, second]
    for item in body:
        assert set(item.keys()) >= {
            "session_id",
            "title",
            "created_at",
            "updated_at",
        }
        assert item["session_id"]
        assert item["title"]
        assert item["created_at"]
        assert item["updated_at"]


# --------------------------------------------------------------------------- #
# DELETE /chat/sessions/{id} — remove a conversation and its history
# --------------------------------------------------------------------------- #
def test_delete_session_removes_conversation_and_history(client: TestClient) -> None:
    """DELETE apaga a conversa: some da listagem, o histórico esvazia (204)."""
    _seed_wiki_page(client.app_state["wiki_store"])  # type: ignore[attr-defined]
    session_id = client.post("/chat/sessions").json()["session_id"]

    # Gera histórico (pergunta + resposta) antes de remover.
    ask = client.post(
        f"/chat/sessions/{session_id}/messages",
        json={"question": "Como funcionam os pagamentos?"},
    )
    assert ask.status_code == 200
    assert len(client.get(f"/chat/sessions/{session_id}/messages").json()) == 2

    # Remove a conversa → 204 No Content (sem corpo).
    deleted = client.delete(f"/chat/sessions/{session_id}")
    assert deleted.status_code == 204

    # A sessão não aparece mais na listagem da sidebar.
    listed = client.get("/chat/sessions").json()
    assert session_id not in [item["session_id"] for item in listed]

    # O histórico foi removido junto (lista vazia).
    history = client.get(f"/chat/sessions/{session_id}/messages")
    assert history.status_code == 200
    assert history.json() == []

    # Uma segunda remoção da mesma conversa → 404 (já não existe).
    second = client.delete(f"/chat/sessions/{session_id}")
    assert second.status_code == 404
    assert second.json()["detail"]


def test_delete_unknown_session_returns_404(client: TestClient) -> None:
    """DELETE de uma conversa que nunca existiu → 404."""
    response = client.delete("/chat/sessions/sessao-inexistente")
    assert response.status_code == 404
    assert response.json()["detail"]
