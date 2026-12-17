"""Unit tests for Servico_Upload.upload_batch (task 4.4).

Covers independent per-file processing (R1.8), storage-failure isolation
(R1.9), persistence-before-metadata with status ``em processamento`` (R1.1,
R2.4) and one-result-per-file ordering.

Uses an in-memory FileStore that can fail selectively (to exercise R1.9) and an
in-memory sqlite session factory for metadata.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.constants import MAX_FILE_SIZE_BYTES, MAX_FILENAME_LENGTH, MAX_FILES_PER_BATCH
from app.enums import DocumentStatus
from app.models.db import (
    DocumentORM,
    init_db,
    make_engine,
    make_session_factory,
)
from app.services.upload import (
    BatchSizeError,
    IncomingFile,
    Servico_Upload,
)
from app.stores.file_store import FileStore, StorageError


# --- test doubles ----------------------------------------------------------- #


class FakeFileStore(FileStore):
    """In-memory FileStore that can fail selectively by filename or id.

    ``fail_for`` is a set of substrings; if the ``document_id`` OR the stored
    extension-carrying content match... we instead key failures by the value
    the caller passes. To keep it simple, callers pre-register which *contents*
    (by bytes) should fail via ``fail_on_content``.
    """

    def __init__(
        self,
        fail_on_content: set[bytes] | None = None,
    ) -> None:
        self._data: dict[str, bytes] = {}
        self._fail_on_content = fail_on_content or set()
        self.store_calls: list[tuple[str, str, bytes]] = []

    def store(self, document_id: str, extension: str, content: bytes) -> str:
        self.store_calls.append((document_id, extension, content))
        if content in self._fail_on_content:
            raise StorageError(f"falha simulada de armazenamento para {document_id}")
        self._data[document_id] = content
        return f"memory://{document_id}.{extension}"

    def read(self, document_id: str) -> bytes:
        if document_id not in self._data:
            raise StorageError(f"não encontrado: {document_id}")
        return self._data[document_id]

    def remove(self, document_id: str) -> None:
        self._data.pop(document_id, None)

    def exists(self, document_id: str) -> bool:
        return document_id in self._data


# --- fixtures --------------------------------------------------------------- #


@pytest.fixture()
def session_factory():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    return make_session_factory(engine)


def _stored_documents(session_factory) -> list[DocumentORM]:
    with session_factory() as session:
        return list(session.scalars(select(DocumentORM)).all())


def _txt(name: str, body: bytes = b"hello") -> IncomingFile:
    return IncomingFile(filename=name, size_bytes=len(body), content=body)


# --- batch-size gate (R1.2, R1.3) ------------------------------------------- #


def test_empty_batch_raises_batch_size_error(session_factory):
    service = Servico_Upload(FakeFileStore(), session_factory)
    with pytest.raises(BatchSizeError):
        service.upload_batch([])


def test_oversized_batch_raises_batch_size_error(session_factory):
    service = Servico_Upload(FakeFileStore(), session_factory)
    files = [_txt(f"f{i}.txt") for i in range(MAX_FILES_PER_BATCH + 1)]
    with pytest.raises(BatchSizeError):
        service.upload_batch(files)


# --- happy path: accepted files persist + record metadata (R1.1, R2.4) ------ #


def test_accepted_file_is_persisted_and_metadata_recorded(session_factory):
    store = FakeFileStore()
    service = Servico_Upload(store, session_factory)

    [result] = service.upload_batch([_txt("notes.txt", b"content")])

    assert result.accepted is True
    assert result.document_id is not None
    assert result.reason is None
    assert result.filename == "notes.txt"

    # Bytes were persisted to the store.
    assert store.exists(result.document_id)
    assert store.read(result.document_id) == b"content"

    # Metadata row recorded with status "em processamento".
    rows = _stored_documents(session_factory)
    assert len(rows) == 1
    row = rows[0]
    assert row.id == result.document_id
    assert row.name == "notes.txt"
    assert row.type == "txt"
    assert row.size_bytes == len(b"content")
    assert row.status == DocumentStatus.EM_PROCESSAMENTO.value


# --- mixed batch: valid + invalid, one result per file in order (R1.8) ------ #


def test_mixed_batch_reports_one_result_per_file_in_order(session_factory):
    store = FakeFileStore()
    service = Servico_Upload(store, session_factory)

    long_name = "a" * (MAX_FILENAME_LENGTH + 1) + ".pdf"
    files = [
        _txt("ok1.txt"),                                           # accepted
        IncomingFile(filename="virus.exe", size_bytes=10),         # bad format
        IncomingFile(filename=long_name, size_bytes=10),           # name too long
        IncomingFile(filename="big.pdf", size_bytes=MAX_FILE_SIZE_BYTES + 1),  # too big
        _txt("ok2.md", b"# title"),                                # accepted
    ]

    results = service.upload_batch(files)

    # One result per file, same order/correspondence.
    assert len(results) == len(files)
    assert [r.filename for r in results] == [f.filename for f in files]

    accepted = [r.accepted for r in results]
    assert accepted == [True, False, False, False, True]

    # Accepted ones carry a document_id; rejected ones carry a reason.
    assert results[0].document_id is not None and results[0].reason is None
    assert results[4].document_id is not None and results[4].reason is None
    for idx in (1, 2, 3):
        assert results[idx].document_id is None
        assert results[idx].reason is not None

    # Metadata recorded ONLY for the two accepted files.
    rows = _stored_documents(session_factory)
    recorded_ids = {row.id for row in rows}
    assert recorded_ids == {results[0].document_id, results[4].document_id}


# --- storage failure isolates only the affected file (R1.9) ----------------- #


def test_storage_failure_isolates_only_the_affected_file(session_factory):
    # The second valid file's content is configured to fail on store().
    good1 = _txt("a.txt", b"AAA")
    doomed = _txt("b.txt", b"FAIL-ME")
    good2 = _txt("c.txt", b"CCC")

    store = FakeFileStore(fail_on_content={b"FAIL-ME"})
    service = Servico_Upload(store, session_factory)

    results = service.upload_batch([good1, doomed, good2])

    assert [r.accepted for r in results] == [True, False, True]

    # The doomed file is rejected with a storage-failure reason, no metadata.
    assert results[1].document_id is None
    assert results[1].reason is not None
    assert "armazenamento" in results[1].reason.lower()

    # The other two persisted and recorded metadata.
    rows = _stored_documents(session_factory)
    assert len(rows) == 2
    recorded_names = {row.name for row in rows}
    assert recorded_names == {"a.txt", "c.txt"}

    # Storage was attempted for all three valid files (independent processing).
    attempted_content = {call[2] for call in store.store_calls}
    assert {b"AAA", b"FAIL-ME", b"CCC"} <= attempted_content


# --- enqueue is called only for accepted files ------------------------------ #


def test_enqueue_ingestion_called_only_for_accepted_files(session_factory):
    enqueued: list[str] = []
    store = FakeFileStore(fail_on_content={b"FAIL-ME"})
    service = Servico_Upload(store, session_factory, enqueue_ingestion=enqueued.append)

    files = [
        _txt("ok.txt", b"AAA"),                              # accepted
        IncomingFile(filename="bad.exe", size_bytes=10),     # rejected (format)
        _txt("boom.txt", b"FAIL-ME"),                        # rejected (storage)
    ]

    results = service.upload_batch(files)

    accepted_ids = [r.document_id for r in results if r.accepted]
    assert len(accepted_ids) == 1
    # enqueue called exactly once, with the accepted document's id.
    assert enqueued == accepted_ids


def test_enqueue_defaults_to_noop(session_factory):
    # No enqueue hook provided: upload still succeeds without error.
    service = Servico_Upload(FakeFileStore(), session_factory)
    [result] = service.upload_batch([_txt("x.txt")])
    assert result.accepted is True
