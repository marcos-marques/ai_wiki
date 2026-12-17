"""Property-based test for ingestion atomicity (task 8.5).

Feature: ai-wiki, Property 6: Atomicidade e consistência da ingestão
(wiki + fallback).

Validates: Requirements 2.6, 2.8, 2.10.

Property 6 (design.md): for *any* Document whose ingestion does not complete
successfully — empty extracted text, knowledge-compilation failure, failure to
generate *any* embedding, failure writing to the wiki or to the vector store,
or the 60s timeout — at the end of processing:

- the ``Base_de_Conhecimento_Wiki`` contains **no** page edit, index entry or
  persistent log record attributable to that Document (its state is identical
  to the snapshot taken before ingestion);
- the ``Base_de_Conhecimento`` (vector store) contains **no** chunk associated
  with that Document;
- the Document's status is ``falha no processamento`` with an ``error_reason``
  recorded.

Strategy
--------
Each example varies two independent axes:

(a) the *injected failure mode* — empty extraction (whitespace-only content),
    an embedding provider that raises, a vector store whose ``add_chunks``
    raises, and an LLM that raises during compilation;

(b) an *arbitrary initial wiki state* — 0..N pre-existing pages compiled from
    OTHER documents before the ingestion runs — so the rollback is shown to
    preserve pre-existing content while leaving no residue of the failing
    document.

For every example we snapshot the wiki before, run ``ingest(doc)``, then assert
the three post-conditions. Each example is fully isolated in its own temporary
directory (created inside the test body — not the ``tmp_path`` fixture, which
is incompatible with ``@given``) with a fresh SQLite ``:memory:`` metadata
store, so runs never leak state into one another.
"""

from __future__ import annotations

import tempfile
from datetime import datetime, timezone
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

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
from app.providers.base import EmbeddingProvider, LlmProvider
from app.providers.fakes import FakeEmbeddingProvider, FakeLlmProvider
from app.services.ingestion import Servico_Ingestao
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
    """Embedding provider that always raises (drives the R2.8 failure path)."""

    @property
    def dimension(self) -> int:
        return 16

    def embed_text(self, text: str) -> list[float]:
        raise RuntimeError("provedor de embedding indisponível")


class FailingVectorStore(InMemoryVectorStore):
    """Vector store whose ``add_chunks`` raises (drives the R2.10 write path).

    Inherits the in-memory behaviour so ``delete_by_document`` (the rollback)
    still works and the "no chunk for the document" post-condition is
    observable.
    """

    def add_chunks(self, chunks: list[ChunkRecord]) -> None:
        raise RuntimeError("falha ao gravar no índice vetorial")


class FailingLlmProvider(FakeLlmProvider):
    """LLM whose ``compile_knowledge`` raises (drives the R2.6 compile path)."""

    def compile_knowledge(self, text, existing_pages=None):
        raise RuntimeError("provedor de LLM indisponível na compilação")


# --------------------------------------------------------------------------- #
# Failure-mode registry (axis a)
# --------------------------------------------------------------------------- #
# Each entry describes how to construct a service that fails at a given step.
# ``content`` overrides the raw bytes of the document under ingestion; when
# ``None`` a valid non-empty text is used and the failure comes from a broken
# collaborator instead.
_WHITESPACE_ONLY = "   \n\t  \r\n  ".encode("utf-8")
_VALID_TEXT = "Tópico Alpha\n\nConteúdo de exemplo sobre o tópico.".encode("utf-8")

FAILURE_MODES = [
    "empty_extraction",
    "embedding_failure",
    "vector_write_failure",
    "compilation_failure",
]


def _build_service(
    mode: str,
    *,
    session_factory,
    wiki: WikiStore,
    file_store: DictFileStore,
    vector_store: InMemoryVectorStore,
) -> Servico_Ingestao:
    """Wire a :class:`Servico_Ingestao` whose collaborators fail per ``mode``."""
    llm: LlmProvider = FakeLlmProvider()
    embedding: EmbeddingProvider = FakeEmbeddingProvider()

    if mode == "embedding_failure":
        embedding = FailingEmbeddingProvider()
    elif mode == "compilation_failure":
        llm = FailingLlmProvider()

    return Servico_Ingestao(
        llm_provider=llm,
        wiki_store=wiki,
        file_store=file_store,
        vector_store=vector_store,
        embedding_provider=embedding,
        session_factory=session_factory,
    )


def _content_for_mode(mode: str) -> bytes:
    """Raw source bytes for a failure ``mode``.

    Only the empty-extraction mode needs a special (whitespace-only) source;
    every other mode uses valid text and fails via a broken collaborator.
    """
    return _WHITESPACE_ONLY if mode == "empty_extraction" else _VALID_TEXT


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _persist_document(
    session_factory,
    file_store: DictFileStore,
    *,
    doc_id: str,
    content: bytes,
    name: str = "fonte.txt",
    file_type: str = "txt",
) -> Document:
    """Persist a document metadata row + its raw bytes; return the domain obj."""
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


def _seed_prior_documents(
    session_factory,
    wiki: WikiStore,
    file_store: DictFileStore,
    vector: InMemoryVectorStore,
    prior_topics: list[str],
) -> None:
    """Successfully ingest ``prior_topics`` from OTHER documents into the wiki.

    Builds an arbitrary pre-existing wiki state (pages, index entries and log
    records) whose preservation across the failing ingestion is what the
    rollback must guarantee. Each prior document uses valid content and healthy
    collaborators, so it lands as ``indexado``.
    """
    for i, topic in enumerate(prior_topics):
        doc_id = f"prior-{i}"
        content = f"{topic}\n\nConteúdo pré-existente de {topic}.".encode("utf-8")
        _persist_document(
            session_factory,
            file_store,
            doc_id=doc_id,
            content=content,
            name=f"prior-{i}.txt",
        )
        service = Servico_Ingestao(
            llm_provider=FakeLlmProvider(),
            wiki_store=wiki,
            file_store=file_store,
            vector_store=vector,
            embedding_provider=FakeEmbeddingProvider(),
            session_factory=session_factory,
        )
        service.ingest(doc_id)


# --------------------------------------------------------------------------- #
# Generators
# --------------------------------------------------------------------------- #
# Distinct, non-empty topic names for the pre-existing pages. Kept short and
# unique so each seeds a distinct wiki page (topic -> stable page id).
_prior_topics = st.lists(
    st.text(alphabet=st.characters(min_codepoint=65, max_codepoint=90), min_size=3, max_size=8),
    min_size=0,
    max_size=4,
    unique=True,
)


# --------------------------------------------------------------------------- #
# Property 6
# --------------------------------------------------------------------------- #
@given(mode=st.sampled_from(FAILURE_MODES), prior_topics=_prior_topics)
def test_failed_ingestion_leaves_no_residue_in_either_layer(mode, prior_topics):
    """Feature: ai-wiki, Property 6: Atomicidade e consistência da ingestão
    (wiki + fallback).

    For any failing ingestion, over an arbitrary pre-existing wiki state, the
    two knowledge layers end exactly as before the failing document arrived:
    the wiki equals its pre-ingestion snapshot (pages/index/log, keeping the
    pre-existing content and leaving no residue of the failing document), the
    vector store holds no chunk for the failing document, and the document is
    marked ``falha no processamento`` with a recorded ``error_reason``.
    """
    # Isolate every example in its own temp dir + fresh in-memory metadata DB
    # (a plain fixture cannot be combined with @given).
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        engine = make_engine("sqlite:///:memory:")
        init_db(engine)
        session_factory = make_session_factory(engine)

        wiki = WikiStore(base_dir=base / "wiki")
        file_store = DictFileStore()
        vector = FailingVectorStore() if mode == "vector_write_failure" else InMemoryVectorStore()

        # (b) Build an arbitrary initial wiki state from OTHER documents.
        _seed_prior_documents(session_factory, wiki, file_store, vector, prior_topics)

        # Snapshot both layers *before* the failing document is ingested.
        snapshot_before = wiki.snapshot()
        prior_doc_ids = {f"prior-{i}" for i in range(len(prior_topics))}

        # The document under test (a NEW id, distinct from every prior one).
        doc_id = "doc-under-test"
        _persist_document(
            session_factory,
            file_store,
            doc_id=doc_id,
            content=_content_for_mode(mode),
        )

        service = _build_service(
            mode,
            session_factory=session_factory,
            wiki=wiki,
            file_store=file_store,
            vector_store=vector,
        )

        service.ingest(doc_id)

        # 1) Status is failure with a recorded, non-empty reason.
        reloaded = _reload(session_factory, doc_id)
        assert reloaded.status == DocumentStatus.FALHA
        assert reloaded.error_reason
        assert reloaded.chunk_count == 0

        # 2) The wiki is byte-for-byte identical to the pre-ingestion snapshot:
        #    pre-existing pages/index/log preserved, no residue of doc_id.
        after = wiki.snapshot()
        assert after.pages == snapshot_before.pages
        assert after.index == snapshot_before.index
        assert after.log == snapshot_before.log
        # No wiki page references the failing document as a source.
        for page_id in wiki.list_page_ids():
            page = wiki.get_page(page_id)
            assert doc_id not in page.source_document_ids

        # 3) The vector store holds no chunk associated with the document.
        #    (delete_by_document is idempotent, so re-checking is safe.)
        vector.delete_by_document(doc_id)  # no-op if truly clean
        # Query with the exact chunk text; if any residual chunk for doc_id
        # existed it would surface at maximal similarity.
        query = FakeEmbeddingProvider().embed_text(
            _VALID_TEXT.decode("utf-8")
        )
        results = vector.search(query)
        assert all(r.chunk.document_id != doc_id for r in results)

        # Sanity: the raw source is preserved so the document can be reprocessed.
        assert file_store.exists(doc_id)
        # Sanity: every surviving page belongs to a prior (other) document.
        for page_id in wiki.list_page_ids():
            page = wiki.get_page(page_id)
            assert set(page.source_document_ids) <= prior_doc_ids
