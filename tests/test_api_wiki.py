"""Integration tests for the wiki REST endpoints (task 12.3).

Exercises the FastAPI wiki surface against a real :class:`WikiStore` backed by a
temporary directory, wired through ``app.dependency_overrides`` — mirroring
``test_api_documents`` and ``test_api_chat``.

Coverage:
- ``GET /wiki/pages`` on an empty wiki → 200 with an empty list;
- ``GET /wiki/pages`` after creating pages → 200 listing every index entry
  (page_id, title, topic, path) (R2, R3);
- ``GET /wiki/pages/{id}`` for an existing page → 200 with id, title, topic,
  content, cross-links and source documents (R3.5, R5.5);
- ``GET /wiki/pages/{id}`` for a missing page → 404 (WikiStoreError);
- ``POST /wiki/lint`` over a healthy wiki → 200 with an empty report
  (no issues, ``fixed_count == 0``) (R7.6);
- ``POST /wiki/lint`` over a wiki with a broken cross-link → 200 with issues
  and ``fixed_count > 0`` (R7.4).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import wiki as wiki_api
from app.main import create_app
from app.models.domain import WikiPage
from app.stores.wiki_store import WikiStore


@pytest.fixture()
def wiki_store(tmp_path: Path) -> WikiStore:
    return WikiStore(base_dir=tmp_path / "wiki")


@pytest.fixture()
def client(wiki_store: WikiStore) -> TestClient:
    """A TestClient with the wiki store overridden by the tmp_path-backed one."""
    app = create_app()
    app.dependency_overrides[wiki_api.get_wiki_store] = lambda: wiki_store

    test_client = TestClient(app)
    test_client.wiki_store = wiki_store  # type: ignore[attr-defined]
    return test_client


def _page(page_id: str, **overrides) -> WikiPage:
    data = {
        "id": page_id,
        "path": f"pages/{page_id}.md",
        "title": f"Título {page_id}",
        "topic": "tópico",
        "content": f"Conteúdo da página {page_id}",
        "related_page_ids": [],
        "source_document_ids": ["doc-1"],
    }
    data.update(overrides)
    return WikiPage(**data)


# --------------------------------------------------------------------------- #
# GET /wiki/pages
# --------------------------------------------------------------------------- #
def test_list_pages_empty_wiki_returns_empty_list(client: TestClient) -> None:
    response = client.get("/wiki/pages")
    assert response.status_code == 200
    assert response.json() == []


def test_list_pages_returns_index_entries(client: TestClient) -> None:
    store: WikiStore = client.wiki_store  # type: ignore[attr-defined]
    store.create_page(_page("p1", title="Pagamentos", topic="Financeiro"))
    store.create_page(_page("p2", title="Reembolsos", topic="Financeiro"))

    response = client.get("/wiki/pages")
    assert response.status_code == 200
    body = response.json()

    assert len(body) == 2
    by_id = {entry["page_id"]: entry for entry in body}
    assert set(by_id) == {"p1", "p2"}
    assert by_id["p1"]["title"] == "Pagamentos"
    assert by_id["p1"]["topic"] == "Financeiro"
    assert by_id["p1"]["path"]  # storage path present
    assert by_id["p2"]["title"] == "Reembolsos"


# --------------------------------------------------------------------------- #
# GET /wiki/pages/{id}
# --------------------------------------------------------------------------- #
def test_get_existing_page_returns_full_content(client: TestClient) -> None:
    store: WikiStore = client.wiki_store  # type: ignore[attr-defined]
    store.create_page(
        _page(
            "p1",
            title="Pagamentos",
            topic="Financeiro",
            content="O fluxo aceita cartão e boleto.",
            related_page_ids=[],
            source_document_ids=["doc-1", "doc-2"],
        )
    )

    response = client.get("/wiki/pages/p1")
    assert response.status_code == 200
    body = response.json()

    assert body["id"] == "p1"
    assert body["title"] == "Pagamentos"
    assert body["topic"] == "Financeiro"
    assert body["content"] == "O fluxo aceita cartão e boleto."
    assert body["related_page_ids"] == []
    assert body["source_document_ids"] == ["doc-1", "doc-2"]


def test_get_missing_page_returns_404(client: TestClient) -> None:
    response = client.get("/wiki/pages/inexistente")
    assert response.status_code == 404
    assert response.json()["detail"]


# --------------------------------------------------------------------------- #
# POST /wiki/lint
# --------------------------------------------------------------------------- #
def test_lint_healthy_wiki_returns_empty_report(client: TestClient) -> None:
    store: WikiStore = client.wiki_store  # type: ignore[attr-defined]
    # Two pages that cross-link each other correctly: integrity is intact.
    store.create_page(_page("p1", related_page_ids=["p2"]))
    store.create_page(_page("p2", related_page_ids=["p1"]))

    response = client.post("/wiki/lint")
    assert response.status_code == 200
    body = response.json()

    assert body["issues"] == []
    assert body["fixed_count"] == 0


def test_lint_broken_link_reports_and_fixes(client: TestClient) -> None:
    store: WikiStore = client.wiki_store  # type: ignore[attr-defined]
    # p1 cross-links a page that does not exist → a broken link Lint repairs.
    store.create_page(_page("p1", related_page_ids=["nao-existe"]))

    response = client.post("/wiki/lint")
    assert response.status_code == 200
    body = response.json()

    assert body["fixed_count"] > 0
    assert len(body["issues"]) > 0
    assert any(issue["kind"] == "broken_link" for issue in body["issues"])
    assert all(
        {"kind", "page_id", "detail", "auto_fixed"} <= issue.keys()
        for issue in body["issues"]
    )

    # Idempotence: a second run over the now-repaired wiki finds nothing (R7.6).
    second = client.post("/wiki/lint")
    assert second.status_code == 200
    assert second.json() == {"issues": [], "fixed_count": 0}


# --------------------------------------------------------------------------- #
# GET /wiki/pages/{id} — resolved cross-links (task 20.4, R8.3)
# --------------------------------------------------------------------------- #
def test_get_page_resolves_related_to_page_id_title_topic(client: TestClient) -> None:
    """``related`` resolves each cross-link id to ``{page_id, title, topic}`` (R8.3).

    P2 cross-links P1; both are in the index. The detail response for P2 must
    expose P1 under ``related`` with its title/topic resolved from the index,
    alongside the raw ``related_page_ids`` kept for backward compatibility.
    """
    store: WikiStore = client.wiki_store  # type: ignore[attr-defined]
    store.create_page(_page("p1", title="Pagamentos", topic="Financeiro"))
    store.create_page(
        _page("p2", title="Reembolsos", topic="Financeiro", related_page_ids=["p1"])
    )

    response = client.get("/wiki/pages/p2")
    assert response.status_code == 200
    body = response.json()

    assert body["related_page_ids"] == ["p1"]
    assert body["related"] == [
        {"page_id": "p1", "title": "Pagamentos", "topic": "Financeiro"}
    ]


def test_get_page_omits_dangling_related_ids(client: TestClient) -> None:
    """Cross-links pointing at ids absent from the index are omitted (R8.3).

    P2 references both P1 (present) and a dangling id (never created). Only the
    resolvable P1 appears in ``related``; the dangling id is skipped rather than
    fabricated, while ``related_page_ids`` still records both raw ids.
    """
    store: WikiStore = client.wiki_store  # type: ignore[attr-defined]
    store.create_page(_page("p1", title="Pagamentos", topic="Financeiro"))
    store.create_page(
        _page("p2", related_page_ids=["p1", "fantasma"])
    )

    response = client.get("/wiki/pages/p2")
    assert response.status_code == 200
    body = response.json()

    assert set(body["related_page_ids"]) == {"p1", "fantasma"}
    assert [entry["page_id"] for entry in body["related"]] == ["p1"]
    assert body["related"][0]["title"] == "Pagamentos"
    assert body["related"][0]["topic"] == "Financeiro"
