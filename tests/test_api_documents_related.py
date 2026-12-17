"""Integration tests for ``GET /documents/{id}/related``.

Exercises the "documentos diretamente relacionados" endpoint that lets the
frontend chat scope selector auto-include related documents.

Documents relate *through* wiki pages: for a document D we find its derived
pages, follow their cross-links (``related_page_ids``) and gather the sources
of those neighbour pages (excluding D itself). Only the **direct** relation is
resolved — no transitive traversal.

The fixture wires a real :class:`WikiStore` (under ``tmp_path``) and a real
sqlite DB, overriding the shared wiki seam (``wiki_api.get_wiki_store``, the
same one the endpoint depends on) and the documents' ``get_session_factory``.

Scenario seeded:
- three documents ``d1``, ``d2``, ``d3`` in the DB;
- page ``p1`` derived from ``d1`` cross-links page ``p2`` (derived from ``d2``)
  but NOT ``p3`` (derived from ``d3``).

Assertions:
- ``GET /documents/d1/related`` → ``[{id: d2, name: ...}]`` (excludes d1 and d3);
- ``404`` for an unknown document id;
- ``[]`` when a document has no related documents.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import documents as documents_api
from app.api import wiki as wiki_api
from app.main import create_app
from app.models.db import (
    DocumentORM,
    init_db,
    make_engine,
    make_session_factory,
)
from app.models.domain import WikiPage
from app.stores.wiki_store import WikiStore


def _doc_row(doc_id: str, name: str) -> DocumentORM:
    return DocumentORM(
        id=doc_id,
        name=name,
        type="txt",
        size_bytes=10,
        uploaded_at=datetime.now(timezone.utc),
        storage_path=f"raw/{doc_id}.txt",
        status="indexado",
        error_reason=None,
        chunk_count=1,
    )


def _page(page_id: str, sources: list[str], related: list[str]) -> WikiPage:
    return WikiPage(
        id=page_id,
        path=f"pages/{page_id}.md",
        title=f"Título {page_id}",
        topic="tópico",
        content=f"Conteúdo {page_id}",
        related_page_ids=related,
        source_document_ids=sources,
    )


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    engine = make_engine(str(tmp_path / "metadata.db"))
    init_db(engine)
    session_factory = make_session_factory(engine)

    wiki_store = WikiStore(base_dir=tmp_path / "wiki")

    # Seed three documents.
    with session_factory() as session:
        session.add(_doc_row("d1", "Documento Um"))
        session.add(_doc_row("d2", "Documento Dois"))
        session.add(_doc_row("d3", "Documento Três"))
        session.commit()

    # p1 (from d1) cross-links p2 (from d2) but not p3 (from d3).
    wiki_store.create_page(_page("p1", sources=["d1"], related=["p2"]))
    wiki_store.create_page(_page("p2", sources=["d2"], related=[]))
    wiki_store.create_page(_page("p3", sources=["d3"], related=[]))

    app = create_app()
    app.dependency_overrides[documents_api.get_session_factory] = lambda: session_factory
    app.dependency_overrides[wiki_api.get_wiki_store] = lambda: wiki_store

    test_client = TestClient(app)
    test_client.app_state = {  # type: ignore[attr-defined]
        "session_factory": session_factory,
        "wiki_store": wiki_store,
    }
    return test_client


def test_related_returns_only_directly_related_documents(client: TestClient) -> None:
    response = client.get("/documents/d1/related")
    assert response.status_code == 200
    body = response.json()

    assert body == [{"id": "d2", "name": "Documento Dois"}]
    # d1 (self) and d3 (not cross-linked) are excluded.
    ids = {item["id"] for item in body}
    assert "d1" not in ids
    assert "d3" not in ids


def test_related_404_for_unknown_document(client: TestClient) -> None:
    response = client.get("/documents/desconhecido/related")
    assert response.status_code == 404


def test_related_empty_when_no_relation(client: TestClient) -> None:
    # d2's page (p2) has no cross-links → no related documents.
    response = client.get("/documents/d2/related")
    assert response.status_code == 200
    assert response.json() == []


def test_related_excludes_ids_no_longer_present_as_documents(client: TestClient) -> None:
    # Remove d2 from the DB while its wiki page still exists: the related id is
    # resolved by the wiki store but filtered out because it is not a document.
    session_factory = client.app_state["session_factory"]  # type: ignore[attr-defined]
    with session_factory() as session:
        row = session.get(DocumentORM, "d2")
        session.delete(row)
        session.commit()

    response = client.get("/documents/d1/related")
    assert response.status_code == 200
    assert response.json() == []
