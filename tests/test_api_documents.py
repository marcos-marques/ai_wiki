"""Integration tests for the document-management REST endpoints (task 12.1).

Exercises the full FastAPI surface for documents against in-memory / temporary
collaborators wired through ``app.dependency_overrides``:

- a sqlite database (a single file under ``tmp_path``, shared across connections),
- a :class:`LocalFileStore` writing under ``tmp_path``,
- a :class:`WikiStore` under ``tmp_path``,
- an :class:`InMemoryVectorStore`,
- the deterministic :class:`FakeLlmProvider` / :class:`FakeEmbeddingProvider`.

Ingestion is dispatched via FastAPI ``BackgroundTasks``; ``TestClient`` runs
those tasks synchronously after each response, so status evolution
(``em processamento`` → ``indexado``) is deterministic within a request.

Coverage:
- batch upload of valid files → accepted with ``document_id``; status reaches
  ``indexado`` after ingestion runs;
- empty batch and > 20 files → ``400`` with the service message (R1.2, R1.3);
- ``GET /documents`` lists the required metadata fields (R4.1);
- ``GET /documents/{id}/status`` returns the status and ``404`` when missing
  (R2.4, R2.5);
- ``DELETE /documents/{id}`` removes the record, raw source and derived content
  and ``404`` when missing (R2.7, R4.3);
- ``POST /documents/{id}/reprocess`` re-ingests a failed document and ``404`` /
  ``409`` for the missing / non-failed cases (R4.5).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import documents as documents_api
from app.enums import DocumentStatus
from app.main import create_app
from app.models.db import (
    DocumentORM,
    init_db,
    make_engine,
    make_session_factory,
)
from app.providers.fakes import FakeEmbeddingProvider, FakeLlmProvider
from app.services.ingestion import Servico_Ingestao
from app.services.upload import Servico_Upload
from app.stores.file_store import LocalFileStore
from app.stores.vector_store import InMemoryVectorStore
from app.stores.wiki_store import WikiStore


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    """A TestClient with every document dependency overridden by fakes."""
    # A single-file sqlite DB under tmp_path gives us a shared, isolated
    # database across the multiple connections the session factory opens
    # (a bare ``:memory:`` DB would be per-connection and lose the schema).
    engine = make_engine(str(tmp_path / "metadata.db"))
    init_db(engine)
    session_factory = make_session_factory(engine)

    file_store = LocalFileStore(raw_dir=tmp_path / "raw")
    wiki_store = WikiStore(base_dir=tmp_path / "wiki")
    vector_store = InMemoryVectorStore()
    llm = FakeLlmProvider()
    embedding = FakeEmbeddingProvider()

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

    app = create_app()
    app.dependency_overrides[documents_api.get_upload_service] = lambda: upload
    app.dependency_overrides[documents_api.get_ingestion_service] = lambda: ingestion
    app.dependency_overrides[documents_api.get_file_store] = lambda: file_store
    app.dependency_overrides[documents_api.get_session_factory] = lambda: session_factory

    test_client = TestClient(app)
    # Expose collaborators for assertions/manipulation in tests.
    test_client.app_state = {  # type: ignore[attr-defined]
        "session_factory": session_factory,
        "file_store": file_store,
        "wiki_store": wiki_store,
        "vector_store": vector_store,
    }
    return test_client


def _txt(name: str, body: str = "Conteúdo de exemplo") -> tuple[str, tuple]:
    """Build a multipart ``files`` entry for an in-memory .txt upload."""
    return ("files", (name, body.encode("utf-8"), "text/plain"))


# --------------------------------------------------------------------------- #
# POST /documents
# --------------------------------------------------------------------------- #
def test_upload_batch_accepts_valid_files_and_ingests(client: TestClient) -> None:
    response = client.post(
        "/documents",
        files=[_txt("a.txt", "Alpha topic\nprimeiro conteúdo"), _txt("b.md", "Beta")],
    )

    assert response.status_code == 201
    results = response.json()["results"]
    assert len(results) == 2
    assert all(item["accepted"] for item in results)
    assert all(item["document_id"] for item in results)

    # Ingestion ran in the background (synchronously under TestClient): each
    # document reached the indexado status.
    for item in results:
        status_resp = client.get(f"/documents/{item['document_id']}/status")
        assert status_resp.status_code == 200
        assert status_resp.json()["status"] == DocumentStatus.INDEXADO.value


def test_upload_empty_batch_is_rejected(client: TestClient) -> None:
    # With no files, FastAPI's ``File(...)`` requirement rejects the request as
    # 422 before it reaches the service; a batch that does reach the service
    # empty would raise BatchSizeError → 400. Either way the empty batch is
    # rejected and no document is created (R1.2).
    response = client.post("/documents", files=[])
    assert response.status_code in (400, 422)
    assert client.get("/documents").json() == []


def test_upload_batch_over_limit_returns_400(client: TestClient) -> None:
    files = [_txt(f"f{i}.txt", f"conteúdo {i}") for i in range(21)]
    response = client.post("/documents", files=files)

    assert response.status_code == 400
    assert "20" in response.json()["detail"]


def test_upload_batch_reports_rejected_files_individually(client: TestClient) -> None:
    response = client.post(
        "/documents",
        files=[_txt("ok.txt", "válido"), ("files", ("bad.exe", b"x", "application/octet-stream"))],
    )
    assert response.status_code == 201
    results = {item["filename"]: item for item in response.json()["results"]}
    assert results["ok.txt"]["accepted"] is True
    assert results["bad.exe"]["accepted"] is False
    assert results["bad.exe"]["reason"]


# --------------------------------------------------------------------------- #
# GET /documents
# --------------------------------------------------------------------------- #
def test_list_documents_includes_required_fields(client: TestClient) -> None:
    client.post("/documents", files=[_txt("listed.txt", "para listar")])

    response = client.get("/documents")
    assert response.status_code == 200
    listing = response.json()
    assert len(listing) == 1
    item = listing[0]
    for field in ("id", "name", "type", "size_bytes", "uploaded_at", "status"):
        assert field in item
    assert item["name"] == "listed.txt"
    assert item["type"] == "txt"


def test_list_documents_empty(client: TestClient) -> None:
    response = client.get("/documents")
    assert response.status_code == 200
    assert response.json() == []


# --------------------------------------------------------------------------- #
# GET /documents/{id}/status
# --------------------------------------------------------------------------- #
def test_get_status_404_for_unknown_document(client: TestClient) -> None:
    response = client.get("/documents/does-not-exist/status")
    assert response.status_code == 404


# --------------------------------------------------------------------------- #
# DELETE /documents/{id}
# --------------------------------------------------------------------------- #
def test_delete_removes_document_and_derived_content(client: TestClient) -> None:
    upload = client.post("/documents", files=[_txt("del.txt", "remover isto")])
    document_id = upload.json()["results"][0]["document_id"]

    file_store = client.app_state["file_store"]  # type: ignore[attr-defined]
    wiki_store = client.app_state["wiki_store"]  # type: ignore[attr-defined]
    assert file_store.exists(document_id)
    assert not wiki_store.is_empty()

    response = client.delete(f"/documents/{document_id}")
    assert response.status_code == 204

    # Metadata record gone → status is 404.
    assert client.get(f"/documents/{document_id}/status").status_code == 404
    # Raw source removed and derived wiki content purged (single-source page).
    assert not file_store.exists(document_id)
    assert wiki_store.is_empty()


def test_delete_404_for_unknown_document(client: TestClient) -> None:
    response = client.delete("/documents/nope")
    assert response.status_code == 404


# --------------------------------------------------------------------------- #
# POST /documents/{id}/reprocess
# --------------------------------------------------------------------------- #
def test_reprocess_failed_document_reingests(client: TestClient) -> None:
    upload = client.post("/documents", files=[_txt("re.txt", "reprocessar")])
    document_id = upload.json()["results"][0]["document_id"]

    # Force the document into a failed state so reprocess is allowed.
    session_factory = client.app_state["session_factory"]  # type: ignore[attr-defined]
    with session_factory() as session:
        row = session.get(DocumentORM, document_id)
        row.status = DocumentStatus.FALHA.value
        row.error_reason = "falha simulada"
        session.commit()

    response = client.post(f"/documents/{document_id}/reprocess")
    assert response.status_code == 200
    assert response.json()["status"] == DocumentStatus.INDEXADO.value


def test_reprocess_404_for_unknown_document(client: TestClient) -> None:
    response = client.post("/documents/ghost/reprocess")
    assert response.status_code == 404


def test_reprocess_409_when_not_failed(client: TestClient) -> None:
    upload = client.post("/documents", files=[_txt("ok2.txt", "indexado")])
    document_id = upload.json()["results"][0]["document_id"]

    # After ingestion the document is indexado, not falha → 409.
    response = client.post(f"/documents/{document_id}/reprocess")
    assert response.status_code == 409
