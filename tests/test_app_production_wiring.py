"""Regression tests for the production wiring of ``create_app`` (bug fix).

Before the fix, ``create_app()`` only registered the routers and never composed
the real collaborators, so the actual server answered every endpoint with HTTP
500 (``RuntimeError: ... não configurada; sobrescreva ... via
app.dependency_overrides``) and the metadata schema was never created
(``init_db`` was never called).

These tests exercise the app built by ``create_app()`` **without** any
``dependency_overrides`` — i.e. the real production wiring — and assert the core
endpoints answer 2xx instead of 500. Storage is redirected to a temporary
directory (via monkeypatching ``app.config``) so the real project ``storage/``
is never touched.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config


@pytest.fixture()
def prod_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """A TestClient over the real production wiring, isolated to ``tmp_path``.

    ``build_production_dependencies`` reads the storage paths from ``app.config``
    at call time, so redirecting the config attributes to ``tmp_path`` keeps the
    real project storage untouched and makes the test deterministic.
    """
    storage = tmp_path / "storage"
    monkeypatch.setattr(config, "STORAGE_DIR", storage)
    monkeypatch.setattr(config, "RAW_DIR", storage / "raw")
    monkeypatch.setattr(config, "WIKI_DIR", storage / "wiki")
    monkeypatch.setattr(config, "WIKI_PAGES_DIR", storage / "wiki" / "pages")
    monkeypatch.setattr(config, "WIKI_INDEX_PATH", storage / "wiki" / "index.md")
    monkeypatch.setattr(config, "WIKI_LOG_PATH", storage / "wiki" / "log.md")
    monkeypatch.setattr(config, "VECTOR_DIR", storage / "vector")
    monkeypatch.setattr(config, "DB_PATH", storage / "metadata.db")

    # Imported here so the monkeypatched config is in effect during wiring.
    from app.main import create_app

    app = create_app()
    return TestClient(app)


def test_health_ok(prod_client: TestClient) -> None:
    """GET /health must answer 200 with the production wiring."""
    response = prod_client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_list_documents_returns_empty_list(prod_client: TestClient) -> None:
    """GET /documents must answer 200 (not 500) and start as an empty list.

    This is the exact endpoint the bug report hit: previously it raised
    ``RuntimeError`` (session_factory não configurada) → HTTP 500.
    """
    response = prod_client.get("/documents")
    assert response.status_code == 200
    assert response.json() == []


def test_create_chat_session(prod_client: TestClient) -> None:
    """POST /chat/sessions must answer 201 with a session id."""
    response = prod_client.post("/chat/sessions")
    assert response.status_code == 201
    body = response.json()
    assert isinstance(body.get("session_id"), str)
    assert body["session_id"]


def test_list_wiki_pages_returns_empty_list(prod_client: TestClient) -> None:
    """GET /wiki/pages must answer 200 and start empty."""
    response = prod_client.get("/wiki/pages")
    assert response.status_code == 200
    assert response.json() == []
