"""Deterministic example test for the 60s ingestion timeout (task 8.6).

Exercises the R2.9 failure path of ``Servico_Ingestao.ingest``: when the
per-document processing exceeds the 60s budget, the ingestion must fail with
``error_reason == REASON_TIMEOUT`` and roll back **both** layers atomically —
the wiki reverts to its pre-ingestion snapshot (no page/index/log residue for
the document) and the fallback vector store holds no chunk for the document —
while the immutable raw source is preserved for reprocessing (R4.5).

The timeout is forced **deterministically, without real sleeps**, by injecting
a fake monotonic clock into the service. ``ingest`` computes a deadline at
entry (``clock() + timeout_seconds``) and re-checks it between steps via
``_check_deadline``; a clock that advances past that deadline on the check made
right after the (simulated slow) first step makes the elapsed time exceed the
budget and drives the timeout branch.

All collaborators are deterministic in-memory doubles (fake providers,
``InMemoryVectorStore``, a ``WikiStore`` over ``tmp_path``, an in-memory
``FileStore`` and a SQLite ``:memory:`` metadata store), mirroring
``tests/test_ingestion_ingest.py``, so the test needs no real model, network or
ChromaDB.

Design references: design.md "Ingestão (Servico_Ingestao)" timeout row and
Testing Strategy ("timeout de ingestão de 60s com etapa lenta simulada"),
Requirement 2.9.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.enums import DocumentStatus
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
from app.services.ingestion import REASON_TIMEOUT, Servico_Ingestao
from app.stores.file_store import FileStore, StorageError
from app.stores.vector_store import InMemoryVectorStore
from app.stores.wiki_store import WikiStore


# --------------------------------------------------------------------------- #
# In-memory test doubles
# --------------------------------------------------------------------------- #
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
        except KeyError as exc:
            raise StorageError(f"sem fonte para {document_id}") from exc

    def remove(self, document_id: str) -> None:
        self._data.pop(document_id, None)

    def exists(self, document_id: str) -> bool:
        return document_id in self._data


class SlowClock:
    """A deterministic fake monotonic clock that simulates a slow step.

    ``ingest`` calls the clock once to compute the deadline
    (``deadline = clock() + timeout_seconds``) and then again on each
    ``_check_deadline``. This clock returns increasing values so that the first
    deadline check (made right after the extraction step) already reports an
    elapsed time greater than the 60s budget — as if that step had taken longer
    than the whole budget — driving the R2.9 timeout branch. No real time
    elapses.
    """

    def __init__(self, timeout_seconds: float) -> None:
        # Returned on the very first call: the ingestion baseline.
        # deadline = 0.0 + timeout_seconds == timeout_seconds.
        self._values = iter(
            [
                0.0,  # entry: baseline for the deadline computation
                timeout_seconds + 1.0,  # first _check_deadline: budget exceeded
            ]
        )
        self._last = timeout_seconds + 1.0

    def __call__(self) -> float:
        try:
            self._last = next(self._values)
        except StopIteration:
            # Any further checks keep reporting "past the deadline".
            pass
        return self._last


# --------------------------------------------------------------------------- #
# Fixtures / helpers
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
    doc_id: str = "doc-1",
    name: str = "fonte.txt",
    file_type: str = "txt",
    content: bytes = "Tópico Alpha\n\nConteúdo de exemplo sobre o tópico.".encode(
        "utf-8"
    ),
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
# Timeout example (R2.9): slow step -> falha (timeout) + two-layer rollback
# --------------------------------------------------------------------------- #
def test_ingest_timeout_fails_with_reason_and_rolls_back_both_layers(
    session_factory, wiki, file_store
):
    """A simulated slow step exceeds the 60s budget -> falha (timeout)+rollback.

    Verifies (R2.9):
    - the document is ``FALHA`` with ``error_reason == REASON_TIMEOUT``;
    - the wiki was reverted to the pre-ingestion snapshot (no page/residue for
      the document);
    - the fallback vector store holds no chunk for the document;
    - the immutable raw source is preserved.
    """
    _make_document(session_factory, file_store)
    snapshot_before = wiki.snapshot()
    vector = InMemoryVectorStore()

    service = Servico_Ingestao(
        llm_provider=FakeLlmProvider(),
        wiki_store=wiki,
        file_store=file_store,
        vector_store=vector,
        embedding_provider=FakeEmbeddingProvider(),
        session_factory=session_factory,
        clock=SlowClock(timeout_seconds=60.0),
        timeout_seconds=60.0,
    )

    assert wiki.is_empty()  # pre-condition: nothing compiled yet

    service.ingest("doc-1")

    reloaded = _reload(session_factory, "doc-1")
    assert reloaded.status == DocumentStatus.FALHA
    assert reloaded.error_reason == REASON_TIMEOUT
    assert reloaded.chunk_count == 0

    # Wiki layer: reverted exactly to the pre-ingestion snapshot (no residue).
    after = wiki.snapshot()
    assert after.pages == snapshot_before.pages
    assert after.index == snapshot_before.index
    assert after.log == snapshot_before.log
    assert wiki.is_empty()

    # Fallback layer: no chunk for the document.
    assert vector.is_empty()

    # The immutable raw source is preserved for reprocessing (R4.5).
    assert file_store.exists("doc-1")
