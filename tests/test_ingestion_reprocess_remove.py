"""Unit tests for ``Servico_Ingestao.reprocess`` and ``remove_document`` (task 8.7).

Exercise the two lifecycle operations of the design's state machine
("Ingestão", R2.7 removal and R4.5 reprocessing):

- ``remove_document`` purges the document's derived content from **both**
  layers — its chunks from the fallback vector layer and its single-source
  page from the curated wiki — while **preserving** the chunks and pages
  derived from *other* documents (R2.7). The immutable raw source is left
  untouched (its removal is Servico_Upload's responsibility).
- ``reprocess`` of a failed document clears any prior residue and restarts the
  full ingestion, so a document that previously failed ends up ``indexado``
  with its page compiled and its chunks indexed (R4.5).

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
from app.providers.fakes import FakeEmbeddingProvider, FakeLlmProvider
from app.services.ingestion import Servico_Ingestao
from app.stores.file_store import FileStore, StorageError
from app.stores.vector_store import InMemoryVectorStore
from app.stores.wiki_store import WikiStore


# --------------------------------------------------------------------------- #
# In-memory test doubles / fixtures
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


def _persist_document(
    session_factory,
    file_store: DictFileStore,
    *,
    doc_id: str,
    content: bytes,
    name: str = "fonte.txt",
    file_type: str = "txt",
    status: DocumentStatus = DocumentStatus.EM_PROCESSAMENTO,
) -> Document:
    """Persist a document row + its raw bytes, returning the domain object."""
    document = Document(
        id=doc_id,
        name=name,
        type=file_type,
        size_bytes=len(content),
        uploaded_at=datetime.now(timezone.utc),
        storage_path=f"mem://{doc_id}.{file_type}",
        status=status,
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
    *, session_factory, wiki, file_store, vector_store
) -> Servico_Ingestao:
    return Servico_Ingestao(
        llm_provider=FakeLlmProvider(),
        wiki_store=wiki,
        file_store=file_store,
        vector_store=vector_store,
        embedding_provider=FakeEmbeddingProvider(),
        session_factory=session_factory,
    )


def _doc_ids_in_vector(vector: InMemoryVectorStore, text: str) -> set[str]:
    """Document ids whose chunk matches ``text`` at maximal similarity."""
    query = FakeEmbeddingProvider().embed_text(text)
    return {result.chunk.document_id for result in vector.search(query)}


# --------------------------------------------------------------------------- #
# remove_document — purges the document's derived content, preserves others'
# --------------------------------------------------------------------------- #
def test_remove_document_purges_chunks_and_single_source_page(
    session_factory, wiki, file_store
):
    """remove_document drops the doc's chunks + single-source page, keeps others'."""
    vector = InMemoryVectorStore()
    service = _make_service(
        session_factory=session_factory,
        wiki=wiki,
        file_store=file_store,
        vector_store=vector,
    )

    # Two documents about DISTINCT topics -> two distinct single-source pages.
    text_a = "Fotossintese\n\nConteudo exclusivo sobre fotossintese das plantas."
    text_b = "Gravidade\n\nConteudo exclusivo sobre a gravidade de Newton."
    _persist_document(session_factory, file_store, doc_id="doc-a", content=text_a.encode("utf-8"))
    _persist_document(session_factory, file_store, doc_id="doc-b", content=text_b.encode("utf-8"))

    service.ingest("doc-a")
    service.ingest("doc-b")

    # Both are indexed with content in both layers.
    assert _reload(session_factory, "doc-a").status == DocumentStatus.INDEXADO
    assert _reload(session_factory, "doc-b").status == DocumentStatus.INDEXADO
    pages_before = set(wiki.list_page_ids())
    assert len(pages_before) == 2
    assert "doc-a" in _doc_ids_in_vector(vector, text_a)
    assert "doc-b" in _doc_ids_in_vector(vector, text_b)

    # Remove document A.
    service.remove_document("doc-a")

    # Fallback layer: A's chunks are gone, B's remain.
    assert "doc-a" not in _doc_ids_in_vector(vector, text_a)
    assert "doc-b" in _doc_ids_in_vector(vector, text_b)

    # Wiki layer: A's single-source page is gone, B's page is preserved.
    pages_after = set(wiki.list_page_ids())
    assert len(pages_after) == 1
    remaining_page = wiki.get_page(next(iter(pages_after)))
    assert remaining_page.source_document_ids == ["doc-b"]
    assert "Gravidade" in remaining_page.title or "Gravidade" in remaining_page.content

    # The immutable raw source is NOT removed by remove_document.
    assert file_store.exists("doc-a")


def test_remove_document_preserves_multi_source_page(
    session_factory, wiki, file_store
):
    """A page fed by two documents keeps its content; only the source id is dropped."""
    vector = InMemoryVectorStore()
    service = _make_service(
        session_factory=session_factory,
        wiki=wiki,
        file_store=file_store,
        vector_store=vector,
    )

    # Two documents about the SAME topic -> a single, multi-source page.
    topic = "Osmose"
    text_a = f"{topic}\n\nA osmose e o movimento de agua atraves de membrana."
    text_b = f"{topic}\n\nA osmose depende do gradiente de concentracao."
    _persist_document(session_factory, file_store, doc_id="doc-a", content=text_a.encode("utf-8"))
    _persist_document(session_factory, file_store, doc_id="doc-b", content=text_b.encode("utf-8"))

    service.ingest("doc-a")
    service.ingest("doc-b")

    page_ids = wiki.list_page_ids()
    assert len(page_ids) == 1
    page_id = page_ids[0]
    assert set(wiki.get_page(page_id).source_document_ids) == {"doc-a", "doc-b"}

    # Remove document A: the shared page must survive (content from B remains).
    service.remove_document("doc-a")

    assert wiki.page_exists(page_id), "página multi-fonte deveria ser preservada"
    page = wiki.get_page(page_id)
    assert page.source_document_ids == ["doc-b"]
    # Fallback: A's chunks gone, B's chunks preserved.
    assert "doc-a" not in _doc_ids_in_vector(vector, text_a)
    assert "doc-b" in _doc_ids_in_vector(vector, text_b)


def test_remove_document_requires_collaborators():
    """remove_document raises a clear error when required collaborators are missing."""
    service = Servico_Ingestao(llm_provider=FakeLlmProvider())
    with pytest.raises(ValueError, match="remove_document requer"):
        service.remove_document("doc-x")


# --------------------------------------------------------------------------- #
# reprocess — clears residue and reindexes a failed document (R4.5)
# --------------------------------------------------------------------------- #
def test_reprocess_failed_document_clears_residue_and_reindexes(
    session_factory, wiki, file_store
):
    """A document in ``falha`` is reprocessed to ``indexado`` with a fresh run."""
    vector = InMemoryVectorStore()
    service = _make_service(
        session_factory=session_factory,
        wiki=wiki,
        file_store=file_store,
        vector_store=vector,
    )

    text = "Termodinamica\n\nA primeira lei trata da conservacao de energia."
    # Persist the document already in FALHA (as if a previous run failed).
    _persist_document(
        session_factory,
        file_store,
        doc_id="doc-1",
        content=text.encode("utf-8"),
        status=DocumentStatus.FALHA,
    )

    # Simulate leftover residue from the earlier partial run: a stale chunk.
    vector.add_chunks(
        [
            ChunkRecord(
                chunk_id="doc-1:stale",
                document_id="doc-1",
                document_name="fonte.txt",
                text="residuo antigo",
                embedding=FakeEmbeddingProvider().embed_text("residuo antigo"),
            )
        ]
    )
    assert not vector.is_empty()

    service.reprocess("doc-1")

    # Status went falha --> em_processamento --> indexado.
    reloaded = _reload(session_factory, "doc-1")
    assert reloaded.status == DocumentStatus.INDEXADO
    assert reloaded.error_reason is None
    assert reloaded.chunk_count >= 1

    # The wiki has the compiled page for the document.
    assert wiki.list_page_ids(), "esperava página compilada após reprocessar"

    # The fresh chunk is present and the stale residue was purged (only the
    # deterministic chunk ids from this run remain).
    assert "doc-1" in _doc_ids_in_vector(vector, text)
    query = FakeEmbeddingProvider().embed_text("residuo antigo")
    assert all(
        r.chunk.chunk_id != "doc-1:stale" for r in vector.search(query)
    ), "resíduo anterior deveria ter sido limpo antes de reprocessar"


def test_reprocess_preserves_other_documents(session_factory, wiki, file_store):
    """Reprocessing one document leaves another indexed document intact."""
    vector = InMemoryVectorStore()
    service = _make_service(
        session_factory=session_factory,
        wiki=wiki,
        file_store=file_store,
        vector_store=vector,
    )

    text_ok = "Botanica\n\nO estudo das plantas e suas estruturas."
    text_fail = "Astronomia\n\nO estudo dos corpos celestes e do cosmos."
    _persist_document(session_factory, file_store, doc_id="doc-ok", content=text_ok.encode("utf-8"))
    _persist_document(
        session_factory,
        file_store,
        doc_id="doc-fail",
        content=text_fail.encode("utf-8"),
        status=DocumentStatus.FALHA,
    )

    service.ingest("doc-ok")
    assert _reload(session_factory, "doc-ok").status == DocumentStatus.INDEXADO
    pages_ok = set(wiki.list_page_ids())

    service.reprocess("doc-fail")

    # The previously-indexed document is untouched, both are now indexed.
    assert _reload(session_factory, "doc-ok").status == DocumentStatus.INDEXADO
    assert _reload(session_factory, "doc-fail").status == DocumentStatus.INDEXADO
    assert pages_ok.issubset(set(wiki.list_page_ids()))
    assert "doc-ok" in _doc_ids_in_vector(vector, text_ok)
    assert "doc-fail" in _doc_ids_in_vector(vector, text_fail)


def test_reprocess_requires_collaborators():
    """reprocess raises a clear error when required collaborators are missing."""
    service = Servico_Ingestao(llm_provider=FakeLlmProvider())
    with pytest.raises(ValueError, match="ingest requer"):
        service.reprocess("doc-x")
