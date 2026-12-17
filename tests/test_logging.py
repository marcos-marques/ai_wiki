"""Unit tests for the central error logger and its service integration (R6.4).

Covers the central logger in ``app/logging.py`` directly and confirms it is
invoked at the handled-error points of upload, ingestion and chat, with the
structured context the design's *Logging transversal* section prescribes
(identifier of the affected document/session, the error type and the message).

The dedicated example test for handled-error logging is task 11.2; these are
the minimal unit tests that lock in the wiring without changing any externally
observable behaviour (the friendly user-facing messages and the returned
statuses/results are asserted to be unchanged).

Design references: design.md "Error Handling" -> "Logging transversal",
Requirement 6.4.
"""

from __future__ import annotations

import logging
from itertools import count
from pathlib import Path

import pytest

from app.logging import (
    CONTEXT_FIELD,
    ROOT_LOGGER_NAME,
    get_logger,
    log_handled_error,
)
from app.models.db import init_db, make_engine, make_session_factory
from app.providers.fakes import FakeEmbeddingProvider, FakeLlmProvider
from app.services.chat import LLM_UNAVAILABLE_MESSAGE, Servico_Chat
from app.services.ingestion import REASON_EXTRACTION, Servico_Ingestao
from app.services.upload import (
    IncomingFile,
    Servico_Upload,
    _STORAGE_FAILURE_MESSAGE,
)
from app.stores.file_store import FileStore, StorageError
from app.stores.vector_store import InMemoryVectorStore
from app.stores.wiki_store import WikiStore


# --------------------------------------------------------------------------- #
# Test doubles
# --------------------------------------------------------------------------- #
class FakeLogger:
    """Minimal logger recording every ``error`` call (structural ``LoggerLike``)."""

    def __init__(self) -> None:
        self.errors: list[tuple[str, dict]] = []

    def error(self, msg: str, *args, **kwargs) -> None:
        # The central logger nests the structured fields under a single
        # namespaced ``extra`` key (CONTEXT_FIELD); unwrap it for convenient
        # assertions.
        extra = kwargs.get("extra", {})
        self.errors.append((msg, extra.get(CONTEXT_FIELD, {})))


class AlwaysFailFileStore(FileStore):
    """FileStore whose ``store`` always raises :class:`StorageError`."""

    def store(self, document_id: str, extension: str, content: bytes) -> str:
        raise StorageError(f"falha simulada para {document_id}")

    def read(self, document_id: str) -> bytes:  # pragma: no cover - unused
        raise StorageError("não encontrado")

    def remove(self, document_id: str) -> None:  # pragma: no cover - unused
        return None

    def exists(self, document_id: str) -> bool:  # pragma: no cover - unused
        return False


class RaisingLlm(FakeLlmProvider):
    """LLM whose ``generate_answer`` always raises — the chat failure path."""

    def generate_answer(self, question: str, context: str, history: str = "") -> str:
        raise RuntimeError("modelo indisponível")


def _sequential_ids():
    counter = count()
    return lambda: f"id-{next(counter):06d}"


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture()
def session_factory():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    return make_session_factory(engine)


# --------------------------------------------------------------------------- #
# get_logger
# --------------------------------------------------------------------------- #
def test_get_logger_namespaces_under_root():
    logger = get_logger("app.services.upload")
    assert logger.name == f"{ROOT_LOGGER_NAME}.app.services.upload"


def test_get_logger_without_name_returns_root():
    assert get_logger().name == ROOT_LOGGER_NAME


def test_get_logger_does_not_double_prefix():
    already = f"{ROOT_LOGGER_NAME}.foo"
    assert get_logger(already).name == already


# --------------------------------------------------------------------------- #
# log_handled_error
# --------------------------------------------------------------------------- #
def test_log_handled_error_records_structured_context():
    fake = FakeLogger()
    log_handled_error(
        fake,
        error_type="storage_failure",
        message="disco cheio",
        document_id="doc-1",
        filename="a.txt",
    )

    assert len(fake.errors) == 1
    msg, extra = fake.errors[0]
    # The id, type and message are folded into the human-readable message...
    assert "storage_failure" in msg
    assert "doc-1" in msg
    assert "disco cheio" in msg
    # ...and attached as structured extra fields.
    assert extra["error_type"] == "storage_failure"
    assert extra["document_id"] == "doc-1"
    assert extra["session_id"] is None
    assert extra["filename"] == "a.txt"


def test_log_handled_error_emits_error_level_via_caplog(caplog):
    logger = get_logger("test.caplog")
    with caplog.at_level(logging.ERROR, logger=logger.name):
        log_handled_error(
            logger,
            error_type="llm_failure",
            message="tempo esgotado",
            session_id="sess-9",
        )

    assert any(
        record.levelno == logging.ERROR
        and "llm_failure" in record.getMessage()
        and "sess-9" in record.getMessage()
        for record in caplog.records
    )


# --------------------------------------------------------------------------- #
# Upload integration — storage failure (R1.9 + R6.4)
# --------------------------------------------------------------------------- #
def test_upload_storage_failure_logs_handled_error(session_factory):
    logger = FakeLogger()
    service = Servico_Upload(
        AlwaysFailFileStore(), session_factory, logger=logger
    )

    [result] = service.upload_batch(
        [IncomingFile(filename="notes.txt", size_bytes=5, content=b"hello")]
    )

    # External behaviour unchanged: the file is rejected with the friendly
    # storage-failure message and no metadata is recorded.
    assert result.accepted is False
    assert result.reason == _STORAGE_FAILURE_MESSAGE

    # The handled error was logged with structured context (R6.4).
    assert len(logger.errors) == 1
    _msg, extra = logger.errors[0]
    assert extra["error_type"] == "storage_failure"
    assert extra["filename"] == "notes.txt"
    assert extra["document_id"] is not None


# --------------------------------------------------------------------------- #
# Ingestion integration — mark_failed funnel (R2.6 + R6.4)
# --------------------------------------------------------------------------- #
def test_ingestion_mark_failed_logs_handled_error():
    logger = FakeLogger()
    service = Servico_Ingestao(logger=logger)

    # _mark_failed is the single funnel for every ingestion failure reason;
    # exercising it directly is enough to confirm the logging integration.
    service._mark_failed = service._mark_failed  # keep the real method
    # Patch out the DB write so we test only the logging side effect.
    service._update_document = lambda *a, **k: None  # type: ignore[assignment]

    service._mark_failed("doc-42", REASON_EXTRACTION)

    assert len(logger.errors) == 1
    _msg, extra = logger.errors[0]
    assert extra["error_type"] == REASON_EXTRACTION
    assert extra["document_id"] == "doc-42"


# --------------------------------------------------------------------------- #
# Chat integration — llm failure (R3.6/R6.2 + R6.4)
# --------------------------------------------------------------------------- #
def test_chat_llm_failure_logs_handled_error(session_factory, tmp_path: Path):
    logger = FakeLogger()
    wiki = WikiStore(base_dir=tmp_path / "wiki")
    vector = InMemoryVectorStore()
    embedding = FakeEmbeddingProvider()

    # Seed a wiki page so the base is non-empty and retrieval is sufficient,
    # forcing the flow to reach LLM generation (which then fails).
    from datetime import datetime, timezone

    from app.models.domain import WikiPage

    now = datetime(2024, 1, 1, tzinfo=timezone.utc)
    wiki.create_page(
        WikiPage(
            id="page-1",
            path="",
            title="Assunto",
            topic="assunto",
            content="conteúdo relevante sobre o assunto",
            related_page_ids=[],
            source_document_ids=["doc-1"],
            created_at=now,
            updated_at=now,
        )
    )

    service = Servico_Chat(
        session_factory=session_factory,
        id_generator=_sequential_ids(),
        wiki_store=wiki,
        vector_store=vector,
        embedding_provider=embedding,
        llm_provider=RaisingLlm(),
        answer_timeout_seconds=0.0,  # no real timeout; the LLM raises first
        logger=logger,
    )

    session_id = service.new_session()
    response = service.ask(session_id, "qual é o assunto?")

    # External behaviour unchanged: friendly retry message, llm_failure status.
    assert response.status == "llm_failure"
    assert response.message == LLM_UNAVAILABLE_MESSAGE

    # The handled error was logged with the session context (R6.4).
    assert len(logger.errors) == 1
    _msg, extra = logger.errors[0]
    assert extra["error_type"] == "llm_failure"
    assert extra["session_id"] == session_id
