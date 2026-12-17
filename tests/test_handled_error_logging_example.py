"""Example test for handled-error logging on the ingestion flow (task 11.2, R6.4).

This is a focused, deterministic **example** test (not a property test) that
demonstrates *end to end* that a representative handled error records **exactly
one** structured log entry with the context Requirement 6.4 prescribes — the
identifier of the affected document, the error type and a (non-empty) message —
while the externally observable behaviour of the service is preserved.

Scenario (chosen to be non-redundant with ``tests/test_logging.py``): a real,
end-to-end ``Servico_Ingestao.ingest`` run on a document whose text extraction
yields nothing (whitespace only → :data:`REASON_EXTRACTION`). Unlike
``test_logging.py``'s ingestion test — which pokes the ``_mark_failed`` funnel
directly — this drives the *whole* orchestration (load → snapshot → extract →
fail → atomic rollback → mark failed) with a **fake logger injected**, then
asserts both:

- the logging side effect: exactly one handled error was recorded, carrying
  ``error_type == REASON_EXTRACTION``, ``document_id`` equal to the document's
  id, and a non-empty ``message`` (R6.4); and
- the unchanged external behaviour: the document ends ``falha`` with the
  extraction reason and no chunks, and the two-layer rollback leaves the wiki
  and the fallback vector store empty (the raw source is preserved).

Collaborators are the deterministic in-memory doubles used across the ingestion
tests (``DictFileStore``, ``FakeLlmProvider``, ``FakeEmbeddingProvider``,
``InMemoryVectorStore``, a ``WikiStore`` over ``tmp_path`` and a SQLite
``:memory:`` metadata store), so the test needs no real model, network or
ChromaDB.

Design references: design.md "Error Handling" -> "Logging transversal",
Requirements 6.4 (and 2.6/2.8/2.10 for the preserved rollback behaviour).
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.enums import DocumentStatus
from app.logging import CONTEXT_FIELD
from app.models.db import (
    DocumentORM,
    document_from_orm,
    document_to_orm,
    init_db,
    make_engine,
    make_session_factory,
)
from app.models.domain import Document
from app.providers.fakes import FakeEmbeddingProvider, FakeLlmProvider
from app.services.ingestion import REASON_EXTRACTION, Servico_Ingestao
from app.stores.file_store import FileStore, StorageError
from app.stores.vector_store import InMemoryVectorStore
from app.stores.wiki_store import WikiStore


# --------------------------------------------------------------------------- #
# Test doubles
# --------------------------------------------------------------------------- #
class FakeLogger:
    """Minimal injectable logger capturing every ``error`` call (LoggerLike).

    Records the human-readable message and the structured context the central
    logger nests under :data:`CONTEXT_FIELD`, so assertions can inspect the
    exact fields recorded for a handled error.
    """

    def __init__(self) -> None:
        self.errors: list[tuple[str, dict]] = []

    def error(self, msg: str, *args, **kwargs) -> None:
        extra = kwargs.get("extra", {})
        self.errors.append((msg, extra.get(CONTEXT_FIELD, {})))


class DictFileStore(FileStore):
    """A trivial in-memory :class:`FileStore` backed by a dict."""

    def __init__(self) -> None:
        self._data: dict[str, bytes] = {}

    def store(self, document_id: str, extension: str, content: bytes) -> str:
        self._data[document_id] = content
        return f"mem://{document_id}.{extension}"

    def read(self, document_id: str) -> bytes:
        try:
            return self._data[document_id]
        except KeyError as exc:  # pragma: no cover - defensive
            raise StorageError(f"sem fonte para {document_id}") from exc

    def remove(self, document_id: str) -> None:  # pragma: no cover - unused
        self._data.pop(document_id, None)

    def exists(self, document_id: str) -> bool:
        return document_id in self._data


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture()
def session_factory():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    return make_session_factory(engine)


@pytest.fixture()
def wiki(tmp_path: Path) -> WikiStore:
    return WikiStore(base_dir=tmp_path / "wiki")


@pytest.fixture()
def file_store() -> DictFileStore:
    return DictFileStore()


def _make_document(
    session_factory,
    file_store: DictFileStore,
    *,
    doc_id: str = "doc-vazio",
    name: str = "vazio.txt",
    file_type: str = "txt",
    content: bytes = b"   \n\t  \n",  # whitespace only -> empty extraction
) -> Document:
    """Persist a document row + its raw bytes, returning the domain object."""
    document = Document(
        id=doc_id,
        name=name,
        type=file_type,
        size_bytes=len(content),
        uploaded_at=datetime.now(timezone.utc),
        storage_path=f"mem://{doc_id}.{file_type}",
        status=DocumentStatus.EM_PROCESSAMENTO,
    )
    with session_factory() as session:
        session.add(document_to_orm(document))
        session.commit()
    file_store.store(doc_id, file_type, content)
    return document


def _reload(session_factory, doc_id: str) -> Document:
    with session_factory() as session:
        return document_from_orm(session.get(DocumentORM, doc_id))


# --------------------------------------------------------------------------- #
# Example: end-to-end ingest failure records exactly one handled error (R6.4)
# --------------------------------------------------------------------------- #
def test_ingest_extraction_failure_logs_exactly_one_handled_error(
    session_factory, wiki, file_store
):
    """A representative handled error logs exactly one structured record (R6.4).

    End-to-end ``ingest`` on a document that extracts to nothing fails with
    :data:`REASON_EXTRACTION`; a single handled-error record is emitted with the
    document id, the error type and a non-empty message, and the external
    behaviour (falha status, atomic rollback) is unchanged.
    """
    document = _make_document(session_factory, file_store)
    logger = FakeLogger()
    vector = InMemoryVectorStore()

    service = Servico_Ingestao(
        llm_provider=FakeLlmProvider(),
        wiki_store=wiki,
        file_store=file_store,
        vector_store=vector,
        embedding_provider=FakeEmbeddingProvider(),
        session_factory=session_factory,
        logger=logger,
    )

    # Pre-condition: nothing compiled yet, so rollback leaves an empty wiki.
    assert wiki.is_empty()

    service.ingest(document.id)

    # --- Logging side effect: exactly one structured handled error (R6.4) --- #
    assert len(logger.errors) == 1
    msg, context = logger.errors[0]
    assert context["error_type"] == REASON_EXTRACTION
    assert context["document_id"] == document.id
    # A non-empty technical message is recorded (folded into the human-readable
    # line and available as the structured message field).
    assert msg.strip()
    assert isinstance(context.get("session_id"), (str, type(None)))

    # --- External behaviour unchanged: falha + atomic two-layer rollback --- #
    reloaded = _reload(session_factory, document.id)
    assert reloaded.status == DocumentStatus.FALHA
    assert reloaded.error_reason == REASON_EXTRACTION
    assert reloaded.chunk_count == 0
    # Both layers are clean and the immutable raw source is preserved.
    assert wiki.is_empty()
    assert vector.is_empty()
    assert file_store.exists(document.id)
