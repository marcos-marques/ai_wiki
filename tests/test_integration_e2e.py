"""Backend end-to-end integration tests (task 12.4).

These are *whole-backend* integration tests: they drive the complete path
**through the REST API** (FastAPI ``TestClient``) with **all real services**
composed together — ``Servico_Upload``, ``Servico_Ingestao`` and
``Servico_Chat`` — over real, deterministic collaborators:

- a sqlite database in a single file under ``tmp_path`` (shared across the
  connections the session factory opens — a bare ``:memory:`` DB would be
  per-connection and lose the schema),
- a :class:`LocalFileStore` writing raw sources under ``tmp_path`` (real I/O),
- a :class:`WikiStore` under ``tmp_path`` (real Markdown pages + ``index.md`` +
  ``log.md``),
- an :class:`InMemoryVectorStore` for the fallback layer,
- the deterministic :class:`FakeLlmProvider` / :class:`FakeEmbeddingProvider`.

Only the LLM/embedding providers and the vector store are test doubles — every
*service* is the real one. Crucially, **all** dependency overrides across the
three routers point at the **same** store / session-factory / vector-store /
wiki-store instances, so state written by the upload+ingestion flow is visible
to the chat and wiki flows (and to deletion). Without shared instances the
state would not be observable across routers.

This complements — does not duplicate — the per-router tests in
``test_api_documents``/``test_api_chat``/``test_api_wiki``: those exercise one
router in isolation with narrowly-scoped collaborators; here we exercise the
full cross-router flow end to end.

Ingestion is dispatched via FastAPI ``BackgroundTasks``; ``TestClient`` runs
those tasks synchronously after each response, so a document reaches
``indexado`` deterministically within the upload request.

Scenarios (representative, per design.md "Testing Strategy → Testes de
integração"):

1. **Ingestion + wiki-grounded chat** (R1.1, R2.1, R2.3, R3.4, R3.5): upload a
   ``.txt`` whose content compiles into a wiki page → ingestion runs → the
   document is ``indexado`` → ``GET /wiki/pages`` shows the compiled page →
   a chat question about that topic is answered ``from wiki`` with a
   ``wiki_page`` citation.
2. **Single-source removal** (R2.7, R4.3): after indexing, ``DELETE`` the
   document → its status is ``404``, its single-source wiki page disappears
   from ``GET /wiki/pages``, and a chat question on that topic no longer answers
   from the wiki.
3. **Fallback path** (R3.4, R3.5): with the wiki holding only an unrelated page
   and a fallback chunk seeded for a distinct document, a question that the wiki
   cannot match is answered ``from fallback`` with a ``chunk`` citation.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import chat as chat_api
from app.api import documents as documents_api
from app.api import wiki as wiki_api
from app.enums import DocumentStatus
from app.main import create_app
from app.models.db import init_db, make_engine, make_session_factory
from app.models.domain import ChunkRecord
from app.providers.fakes import FakeEmbeddingProvider, FakeLlmProvider
from app.services.chat import Servico_Chat
from app.services.ingestion import Servico_Ingestao
from app.services.upload import Servico_Upload
from app.stores.file_store import LocalFileStore
from app.stores.vector_store import InMemoryVectorStore
from app.stores.wiki_store import WikiStore


def _no_timeout_runner(thunk, _timeout_seconds):
    """Run generation with no time budget (deterministic, no real races)."""
    return thunk()


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    """A TestClient wiring the *whole* backend over shared real collaborators.

    Every store / provider / session factory is instantiated exactly once and
    shared across ``Servico_Upload``, ``Servico_Ingestao`` and ``Servico_Chat``
    *and* across the three routers' dependency overrides. This shared wiring is
    what makes the cross-router flow observable end to end.
    """
    # One sqlite file under tmp_path → shared, isolated DB across connections.
    engine = make_engine(str(tmp_path / "metadata.db"))
    init_db(engine)
    session_factory = make_session_factory(engine)

    # Shared collaborators — the single instances every service/router uses.
    file_store = LocalFileStore(raw_dir=tmp_path / "raw")
    wiki_store = WikiStore(base_dir=tmp_path / "wiki")
    vector_store = InMemoryVectorStore()
    llm = FakeLlmProvider()
    embedding = FakeEmbeddingProvider()

    # Real services composed over the shared collaborators.
    ingestion = Servico_Ingestao(
        llm_provider=llm,
        wiki_store=wiki_store,
        file_store=file_store,
        vector_store=vector_store,
        embedding_provider=embedding,
        session_factory=session_factory,
    )
    upload = Servico_Upload(
        file_store=file_store,
        session_factory=session_factory,
    )
    chat = Servico_Chat(
        session_factory=session_factory,
        wiki_store=wiki_store,
        vector_store=vector_store,
        embedding_provider=embedding,
        llm_provider=llm,
        answer_runner=_no_timeout_runner,
    )

    app = create_app()
    # Documents router seams.
    app.dependency_overrides[documents_api.get_upload_service] = lambda: upload
    app.dependency_overrides[documents_api.get_ingestion_service] = lambda: ingestion
    app.dependency_overrides[documents_api.get_file_store] = lambda: file_store
    app.dependency_overrides[documents_api.get_session_factory] = lambda: session_factory
    # Chat router seam.
    app.dependency_overrides[chat_api.get_chat_service] = lambda: chat
    # Wiki router seam — SAME wiki_store instance as ingestion/chat use.
    app.dependency_overrides[wiki_api.get_wiki_store] = lambda: wiki_store

    test_client = TestClient(app)
    test_client.app_state = {  # type: ignore[attr-defined]
        "session_factory": session_factory,
        "file_store": file_store,
        "wiki_store": wiki_store,
        "vector_store": vector_store,
        "embedding": embedding,
    }
    return test_client


def _txt(name: str, body: str) -> tuple[str, tuple]:
    """Build a multipart ``files`` entry for an in-memory .txt upload."""
    return ("files", (name, body.encode("utf-8"), "text/plain"))


def _upload_indexed_txt(client: TestClient, name: str, body: str) -> str:
    """Upload a single .txt, assert it reaches ``indexado`` and return its id.

    ``TestClient`` runs the background ingestion synchronously, so by the time
    the upload response returns and we poll the status the document has been
    fully ingested (wiki page compiled + fallback chunks indexed).
    """
    upload = client.post("/documents", files=[_txt(name, body)])
    assert upload.status_code == 201
    item = upload.json()["results"][0]
    assert item["accepted"] is True
    document_id = item["document_id"]

    status = client.get(f"/documents/{document_id}/status")
    assert status.status_code == 200
    assert status.json()["status"] == DocumentStatus.INDEXADO.value
    return document_id


# --------------------------------------------------------------------------- #
# Scenario 1 — ingestion + wiki-grounded chat, end to end
# --------------------------------------------------------------------------- #
def test_ingestion_then_chat_answers_from_wiki(client: TestClient) -> None:
    """Upload → ingest → wiki page compiled → chat answers from wiki (R1.1,
    R2.1, R2.3, R3.4, R3.5)."""
    # The FakeLlmProvider compiles the page title/topic from the document's
    # first non-empty line, so "Pagamentos" becomes the page title/topic and
    # a question mentioning "pagamentos" lexically matches the wiki page.
    document_id = _upload_indexed_txt(
        client,
        "pagamentos.txt",
        "Pagamentos\nO fluxo de pagamentos aceita cartão e boleto.",
    )

    # The compiled page shows up in the wiki index (index.md was updated) (R2.3).
    pages = client.get("/wiki/pages")
    assert pages.status_code == 200
    listing = pages.json()
    assert len(listing) == 1
    page_entry = listing[0]
    assert page_entry["title"] == "Pagamentos"
    page_id = page_entry["page_id"]

    # The page detail attributes the source document that compiled it (R2.3).
    detail = client.get(f"/wiki/pages/{page_id}")
    assert detail.status_code == 200
    assert document_id in detail.json()["source_document_ids"]

    # Chat over the populated base answers from the wiki with a wiki citation.
    session_id = client.post("/chat/sessions").json()["session_id"]
    answer = client.post(
        f"/chat/sessions/{session_id}/messages",
        json={"question": "Como funcionam os pagamentos?"},
    )
    assert answer.status_code == 200
    body = answer.json()
    assert body["status"] == "ok"
    assert body["answered_from"] == "wiki"  # primary retrieval path (R3.4)
    assert body["answer"]
    assert len(body["sources"]) == 1
    source = body["sources"][0]
    assert source["kind"] == "wiki_page"  # citation is the wiki page (R3.5)
    assert source["page_id"] == page_id
    assert source["page_title"] == "Pagamentos"


# --------------------------------------------------------------------------- #
# Scenario 2 — single-source removal purges the wiki page and chat grounding
# --------------------------------------------------------------------------- #
def test_removal_purges_single_source_page_and_chat_grounding(
    client: TestClient,
) -> None:
    """After indexing, deleting a single-source document removes its wiki page
    and the chat can no longer answer that topic from the wiki (R2.7, R4.3)."""
    document_id = _upload_indexed_txt(
        client,
        "logistica.txt",
        "Logistica\nA logistica cobre armazenagem e transporte.",
    )

    file_store = client.app_state["file_store"]  # type: ignore[attr-defined]
    assert file_store.exists(document_id)

    # The page exists before removal, and chat answers about it from the wiki.
    assert len(client.get("/wiki/pages").json()) == 1
    session_id = client.post("/chat/sessions").json()["session_id"]
    before = client.post(
        f"/chat/sessions/{session_id}/messages",
        json={"question": "O que a logistica cobre?"},
    )
    assert before.status_code == 200
    assert before.json()["answered_from"] == "wiki"

    # Remove the document (raw source + derived wiki page + fallback chunks).
    delete = client.delete(f"/documents/{document_id}")
    assert delete.status_code == 204

    # Metadata gone → status 404; raw source removed.
    assert client.get(f"/documents/{document_id}/status").status_code == 404
    assert not file_store.exists(document_id)

    # The single-source wiki page disappeared from the index (R2.7).
    assert client.get("/wiki/pages").json() == []

    # The base is now empty: chat about that topic no longer answers from wiki.
    session_id2 = client.post("/chat/sessions").json()["session_id"]
    after = client.post(
        f"/chat/sessions/{session_id2}/messages",
        json={"question": "O que a logistica cobre?"},
    )
    # With no wiki page and no chunk, the base is empty → guidance to upload.
    assert after.status_code == 409
    assert "arquivos" in after.json()["detail"].lower()


# --------------------------------------------------------------------------- #
# Scenario 3 — fallback path: wiki miss → chat answers from a chunk
# --------------------------------------------------------------------------- #
def test_chat_falls_back_to_chunk_when_wiki_misses(client: TestClient) -> None:
    """When the wiki cannot match a question but a relevant chunk exists, the
    chat answers ``from fallback`` and cites the chunk's document (R3.4, R3.5).

    To keep the fallback deterministic with the hash-based fake embeddings, the
    chunk's stored embedding is the embedding of the *exact* question text, so
    its cosine similarity to the query is 1.0 (>= the 0.7 threshold). The wiki
    holds no page at all, so the primary retrieval returns empty and the
    fallback is invoked; the base is non-empty because the vector store holds
    the chunk (``is_empty`` is wiki AND vector both empty).
    """
    vector_store = client.app_state["vector_store"]  # type: ignore[attr-defined]
    embedding = client.app_state["embedding"]  # type: ignore[attr-defined]

    # A fallback chunk from a document with no wiki page. Its embedding is the
    # question's embedding → cosine similarity 1.0 (>= 0.7). No wiki page exists,
    # so wiki retrieval returns empty and the fallback path is taken.
    question = "Qual a capital da Franca conforme o relatorio?"
    chunk_text = "A capital da Franca e Paris segundo o relatorio."
    vector_store.add_chunks(
        [
            ChunkRecord(
                chunk_id="doc-geo:0",
                document_id="doc-geo",
                document_name="geografia.txt",
                text=chunk_text,
                embedding=embedding.embed_text(question),
            )
        ]
    )

    session_id = client.post("/chat/sessions").json()["session_id"]
    answer = client.post(
        f"/chat/sessions/{session_id}/messages",
        json={"question": question},
    )
    assert answer.status_code == 200
    body = answer.json()
    assert body["status"] == "ok"
    assert body["answered_from"] == "fallback"  # wiki missed → fallback (R3.4)
    assert body["answer"]
    # The answer context carries the retrieved chunk text (grounded, R3.4).
    assert chunk_text in body["answer"]
    # The citation is the chunk's source document (R3.5).
    assert len(body["sources"]) == 1
    source = body["sources"][0]
    assert source["kind"] == "chunk"
    assert source["document_id"] == "doc-geo"
    assert source["document_name"] == "geografia.txt"
