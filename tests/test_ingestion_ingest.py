"""Unit tests for ``Servico_Ingestao.ingest`` (task 8.4).

Exercise the ingestion orchestration and, above all, the **atomic two-layer
rollback** guarantee of the design ("Ingestão", R2.6, R2.8, R2.10):

- full success -> document ``indexado``; the wiki has the compiled page and
  the vector store holds the document's chunks;
- empty extraction -> ``falha`` with the extraction reason; the wiki is
  unchanged (identical to the pre-ingestion snapshot) and no chunk exists;
- embedding failure -> both layers rolled back (wiki back to snapshot, no
  chunk for the document) and status ``falha`` with the embedding reason;
- vector-store write failure -> same atomic rollback, status ``falha`` with
  the write reason.

All collaborators are deterministic fakes / in-memory doubles (fake providers,
``InMemoryVectorStore``, a ``WikiStore`` over ``tmp_path``, a fake in-memory
``FileStore`` and a SQLite ``:memory:`` metadata store), so the tests are fully
deterministic and require no real model, network or ChromaDB.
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
from app.models.domain import ChunkRecord, Document
from app.providers.base import EmbeddingProvider
from app.providers.fakes import FakeEmbeddingProvider, FakeLlmProvider
from app.services.ingestion import (
    REASON_EMBEDDING,
    REASON_EXTRACTION,
    REASON_WRITE,
    Servico_Ingestao,
)
from app.stores.file_store import FileStore, StorageError
from app.stores.vector_store import InMemoryVectorStore
from app.stores.wiki_store import WikiStore


# --------------------------------------------------------------------------- #
# In-memory / failing test doubles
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


class FailingEmbeddingProvider(EmbeddingProvider):
    """Embedding provider that always raises, to drive the R2.8 failure path."""

    @property
    def dimension(self) -> int:
        return 16

    def embed_text(self, text: str) -> list[float]:
        raise RuntimeError("provedor de embedding indisponível")


class FailingVectorStore(InMemoryVectorStore):
    """Vector store whose ``add_chunks`` raises, to drive the R2.10 write path.

    Inherits the in-memory behaviour so ``delete_by_document`` (rollback) still
    works and can be observed.
    """

    def add_chunks(self, chunks: list[ChunkRecord]) -> None:
        raise RuntimeError("falha ao gravar no índice vetorial")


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


def _make_service(
    *,
    session_factory,
    wiki: WikiStore,
    file_store: DictFileStore,
    vector_store=None,
    embedding_provider=None,
) -> Servico_Ingestao:
    return Servico_Ingestao(
        llm_provider=FakeLlmProvider(),
        wiki_store=wiki,
        file_store=file_store,
        vector_store=vector_store if vector_store is not None else InMemoryVectorStore(),
        embedding_provider=(
            embedding_provider
            if embedding_provider is not None
            else FakeEmbeddingProvider()
        ),
        session_factory=session_factory,
    )


# --------------------------------------------------------------------------- #
# Success path
# --------------------------------------------------------------------------- #
def test_ingest_success_indexes_document(session_factory, wiki, file_store):
    """Full success: status indexado, wiki has a page, vector has the chunks."""
    _make_document(session_factory, file_store)
    vector = InMemoryVectorStore()
    service = _make_service(
        session_factory=session_factory,
        wiki=wiki,
        file_store=file_store,
        vector_store=vector,
    )

    service.ingest("doc-1")

    reloaded = _reload(session_factory, "doc-1")
    assert reloaded.status == DocumentStatus.INDEXADO
    assert reloaded.error_reason is None
    assert reloaded.chunk_count == 1
    # The curated wiki now has exactly one page for the document.
    assert wiki.list_page_ids(), "esperava ao menos uma página de wiki"
    # The fallback layer holds the document's chunk. Query with the exact chunk
    # text so the (deterministic) cosine similarity is maximal and the chunk is
    # returned above the threshold, confirming it was tagged with the doc id.
    assert not vector.is_empty()
    chunk_text = "Tópico Alpha\n\nConteúdo de exemplo sobre o tópico."
    results = vector.search(FakeEmbeddingProvider().embed_text(chunk_text))
    assert any(r.chunk.document_id == "doc-1" for r in results)


# --------------------------------------------------------------------------- #
# Empty-extraction failure path (no wiki edit, no chunk)
# --------------------------------------------------------------------------- #
def test_ingest_empty_extraction_fails_without_side_effects(
    session_factory, wiki, file_store
):
    """Empty text -> falha, wiki untouched (snapshot), no chunk written."""
    _make_document(
        session_factory, file_store, content=b"   \n\t  \n"  # whitespace only
    )
    vector = InMemoryVectorStore()
    service = _make_service(
        session_factory=session_factory,
        wiki=wiki,
        file_store=file_store,
        vector_store=vector,
    )

    assert wiki.is_empty()  # pre-condition: nothing compiled yet

    service.ingest("doc-1")

    reloaded = _reload(session_factory, "doc-1")
    assert reloaded.status == DocumentStatus.FALHA
    assert reloaded.error_reason == REASON_EXTRACTION
    assert reloaded.chunk_count == 0
    # No wiki edit and no chunk survived the failure.
    assert wiki.is_empty()
    assert vector.is_empty()
    # The immutable raw source is preserved for reprocessing.
    assert file_store.exists("doc-1")


# --------------------------------------------------------------------------- #
# Embedding failure path (atomic two-layer rollback)
# --------------------------------------------------------------------------- #
def test_ingest_embedding_failure_rolls_back_both_layers(
    session_factory, wiki, file_store
):
    """Embedding raises -> wiki reverted to snapshot AND no chunk for the doc."""
    _make_document(session_factory, file_store)
    snapshot_before = wiki.snapshot()
    vector = InMemoryVectorStore()
    service = _make_service(
        session_factory=session_factory,
        wiki=wiki,
        file_store=file_store,
        vector_store=vector,
        embedding_provider=FailingEmbeddingProvider(),
    )

    service.ingest("doc-1")

    reloaded = _reload(session_factory, "doc-1")
    assert reloaded.status == DocumentStatus.FALHA
    assert reloaded.error_reason == REASON_EMBEDDING
    assert reloaded.chunk_count == 0
    # Wiki layer: reverted exactly to the pre-ingestion snapshot.
    after = wiki.snapshot()
    assert after.pages == snapshot_before.pages
    assert after.index == snapshot_before.index
    assert after.log == snapshot_before.log
    assert wiki.is_empty()
    # Fallback layer: no chunk for the document.
    assert vector.is_empty()
    assert file_store.exists("doc-1")


# --------------------------------------------------------------------------- #
# Vector-store write failure path (atomic two-layer rollback)
# --------------------------------------------------------------------------- #
def test_ingest_vector_write_failure_rolls_back_both_layers(
    session_factory, wiki, file_store
):
    """add_chunks raises -> wiki reverted to snapshot AND no chunk for the doc."""
    _make_document(session_factory, file_store)
    snapshot_before = wiki.snapshot()
    vector = FailingVectorStore()
    service = _make_service(
        session_factory=session_factory,
        wiki=wiki,
        file_store=file_store,
        vector_store=vector,
    )

    service.ingest("doc-1")

    reloaded = _reload(session_factory, "doc-1")
    assert reloaded.status == DocumentStatus.FALHA
    assert reloaded.error_reason == REASON_WRITE
    assert reloaded.chunk_count == 0
    # Wiki layer reverted to the snapshot; fallback layer has no doc chunk.
    after = wiki.snapshot()
    assert after.pages == snapshot_before.pages
    assert after.index == snapshot_before.index
    assert after.log == snapshot_before.log
    assert wiki.is_empty()
    assert vector.is_empty()
    assert file_store.exists("doc-1")


# --------------------------------------------------------------------------- #
# Collaborator validation
# --------------------------------------------------------------------------- #
def test_ingest_requires_collaborators():
    """ingest raises a clear error when required collaborators are missing."""
    service = Servico_Ingestao(llm_provider=FakeLlmProvider())
    with pytest.raises(ValueError, match="ingest requer"):
        service.ingest("doc-x")
