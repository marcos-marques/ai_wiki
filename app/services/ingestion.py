"""Servico_Ingestao — knowledge compilation + fallback indexing.

This module hosts the ``Servico_Ingestao`` building blocks. It runs (per the
design) as a per-document background task with a 60s budget: after extracting
text it invokes the LLM to compile/update curated wiki pages (the core) and,
additionally, produces chunks + embeddings for the fallback vector layer.

This task (8.1) implements the two foundational, pure text operations:

- :func:`extract_text` — dispatches by file type (pypdf for PDF, python-docx
  for DOCX, direct decode for TXT/MD, the ``csv`` module for CSV) and returns
  the extracted text. Extraction failures raise :class:`ExtractionError`; an
  empty/whitespace-only result raises :class:`EmptyExtractionError` (a subclass
  of :class:`ExtractionError`). Both are the ingestion **failure path**: task
  8.4 (``ingest``) catches :class:`ExtractionError` and marks the document with
  status ``falha no processamento`` (R2.6), preserving the raw source without
  touching wiki pages or chunks.
- :func:`chunk_text` — splits text into fragments of at most
  ``MAX_CHUNK_CHARS`` (1000) characters for the fallback layer, with no loss
  and no duplication: ``"".join(chunk_text(text)) == text`` (Property 5, R2.2).
  Splitting never breaks a Unicode codepoint (Python ``str`` slicing operates
  on codepoints, not bytes).

The later tasks add ``compile_knowledge`` (8.3), ``ingest`` (8.4) and
``reprocess`` / ``remove_document`` (8.7) onto the ``Servico_Ingestao`` class
scaffolded here.

Design references: see design.md "Servico_Ingestao" and Requirements 2.1, 2.2,
2.6.
"""

from __future__ import annotations

import csv
import hashlib
import io
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from app.constants import INGESTION_TIMEOUT_SECONDS, MAX_CHUNK_CHARS
from app.enums import CompileAction, DocumentStatus, OperationType
from app.logging import LoggerLike, get_logger, log_handled_error
from app.models.db import DocumentORM, document_from_orm
from app.models.domain import ChunkRecord, OperationLogEntry, WikiPage
from app.providers.base import CompiledKnowledge

#: Central logger for the ingestion flow. Every handled ingestion failure is
#: recorded here with structured context (R6.4); the document status/reason and
#: all externally observable behaviour are unchanged.
_LOGGER = get_logger(__name__)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from sqlalchemy.orm import sessionmaker

    from app.models.domain import Document
    from app.providers.base import EmbeddingProvider, LlmProvider
    from app.stores.file_store import FileStore
    from app.stores.vector_store import VectorStore
    from app.stores.wiki_store import WikiSnapshot, WikiStore


# --------------------------------------------------------------------------- #
# Failure signalling
# --------------------------------------------------------------------------- #
class ExtractionError(Exception):
    """Raised when text extraction fails for a document.

    Signals the ingestion failure path (R2.6/R2.7): ``ingest`` catches this,
    preserves the immutable raw source, creates no chunks and edits no wiki
    pages, and marks the document ``falha no processamento`` with the message
    as the failure reason.
    """


class EmptyExtractionError(ExtractionError):
    """Raised when extraction yields no textual content (0 characters).

    Per R2.6, a document whose extracted text is empty (or whitespace only) is
    a failure, distinct from a hard extraction error, but handled the same way
    by ``ingest``.
    """


# --------------------------------------------------------------------------- #
# Failure reasons recorded on the document (design "Ingestão" table, R2.6-2.10)
# --------------------------------------------------------------------------- #
#: Extraction failed or produced 0 characters of text (R2.6).
REASON_EXTRACTION = "falha/erro na extração de texto"
#: The LLM knowledge-compilation step failed (R2.6, R2.10).
REASON_COMPILATION = "falha ao compilar as páginas de conhecimento"
#: Generating an embedding for a chunk failed (R2.8).
REASON_EMBEDDING = "falha na geração de embedding"
#: The 60s per-document processing budget was exceeded (R2.9).
REASON_TIMEOUT = "tempo limite de processamento excedido"
#: Writing to the wiki or the vector store failed (R2.10).
REASON_WRITE = "falha ao gravar na base de conhecimento"


class _IngestionFailure(Exception):
    """Internal control-flow signal carrying the ``error_reason`` to record.

    Raised by the per-step ``ingest`` helpers to funnel every failure mode
    (extraction, compilation, embedding, write, timeout) through a single
    handler that performs the atomic two-layer rollback and marks the document
    ``falha no processamento`` with :attr:`reason`.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# --------------------------------------------------------------------------- #
# Per-format extractors
# --------------------------------------------------------------------------- #
def _decode_text(content: bytes) -> str:
    """Decode raw bytes as UTF-8 with a permissive fallback.

    TXT/MD sources are read directly. UTF-8 is tried first; on failure we fall
    back to latin-1, which maps every byte to a codepoint and therefore never
    raises, so a mis-declared encoding still yields recoverable text rather
    than an extraction failure.
    """
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        return content.decode("latin-1")


def _extract_pdf(content: bytes) -> str:
    """Extract text from a PDF using pypdf (imported lazily)."""
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise ExtractionError(
            "dependência pypdf indisponível para extração de PDF"
        ) from exc

    try:
        reader = PdfReader(io.BytesIO(content))
        pages = [page.extract_text() or "" for page in reader.pages]
    except Exception as exc:  # noqa: BLE001 - pypdf raises a variety of errors
        raise ExtractionError(f"falha ao extrair texto do PDF: {exc}") from exc

    return "\n".join(pages)


def _extract_docx(content: bytes) -> str:
    """Extract text from a DOCX using python-docx (imported lazily)."""
    try:
        from docx import Document as DocxDocument
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise ExtractionError(
            "dependência python-docx indisponível para extração de DOCX"
        ) from exc

    try:
        document = DocxDocument(io.BytesIO(content))
        paragraphs = [paragraph.text for paragraph in document.paragraphs]
    except Exception as exc:  # noqa: BLE001 - python-docx raises varied errors
        raise ExtractionError(f"falha ao extrair texto do DOCX: {exc}") from exc

    return "\n".join(paragraphs)


def _extract_csv(content: bytes) -> str:
    """Extract text from a CSV, concatenating rows in a readable form.

    Cells of each row are joined by a tab and rows by a newline, producing a
    plain-text rendering suitable for chunking/embedding.
    """
    text = _decode_text(content)
    try:
        reader = csv.reader(io.StringIO(text))
        rows = ["\t".join(cell for cell in row) for row in reader]
    except csv.Error as exc:
        raise ExtractionError(f"falha ao interpretar o CSV: {exc}") from exc

    return "\n".join(rows)


# Dispatch table keyed by normalized (lowercased, dot-stripped) file type.
_EXTRACTORS = {
    "pdf": _extract_pdf,
    "docx": _extract_docx,
    "txt": _decode_text,
    "md": _decode_text,
    "csv": _extract_csv,
}


def extract_text(content: bytes, file_type: str) -> str:
    """Extract textual content from raw bytes, dispatching by ``file_type``.

    ``file_type`` is the normalized extension without a leading dot (e.g.
    ``"pdf"``, ``"docx"``, ``"txt"``, ``"md"``, ``"csv"``); it is matched
    case-insensitively.

    Returns the extracted text (R2.1). Raises:

    - :class:`ExtractionError` when the format is unsupported or the underlying
      parser fails.
    - :class:`EmptyExtractionError` when extraction succeeds but yields no
      textual content (empty or whitespace only) — the R2.6 empty-text failure.

    Both exceptions drive the ingestion failure path in task 8.4.
    """
    normalized = file_type.lower().lstrip(".")
    extractor = _EXTRACTORS.get(normalized)
    if extractor is None:
        raise ExtractionError(f"tipo de arquivo não suportado para extração: {file_type}")

    text = extractor(content)

    if not text.strip():
        raise EmptyExtractionError(
            "extração de texto vazia: o documento não contém conteúdo textual"
        )

    return text


# --------------------------------------------------------------------------- #
# Chunking
# --------------------------------------------------------------------------- #
def chunk_text(text: str, max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    """Split ``text`` into fragments of at most ``max_chars`` characters.

    The split is lossless and duplication-free: the ordered concatenation of
    the result reconstructs the original text exactly —
    ``"".join(chunk_text(text)) == text`` (Property 5, R2.2). Slicing operates
    on Python ``str`` (Unicode codepoints), so no codepoint is ever broken
    across a boundary.

    Edge cases:
    - Empty text yields an empty list (no chunks).
    - Text no longer than ``max_chars`` yields a single chunk.
    """
    if max_chars <= 0:
        raise ValueError("max_chars deve ser positivo")

    if not text:
        return []

    return [text[i : i + max_chars] for i in range(0, len(text), max_chars)]


# --------------------------------------------------------------------------- #
# Knowledge-compilation result
# --------------------------------------------------------------------------- #
@dataclass
class CompileResult:
    """Outcome of compiling a document's text into the curated wiki (R2.2, R2.3).

    Reports what :meth:`Servico_Ingestao.compile_knowledge` did to the wiki:

    - ``actions``: the concrete :class:`CompileAction`\\ s applied
      (``CREATE_PAGE``, ``UPDATE_PAGE``, ``STRENGTHEN_LINKS``,
      ``RECORD_CONTRADICTION`` or ``LOG_ONLY``).
    - ``affected_page_ids``: ids of the pages created or updated.
    - ``contradictions``: human-readable descriptions of any contradictions the
      LLM flagged against the existing knowledge.
    """

    actions: list[CompileAction] = field(default_factory=list)
    affected_page_ids: list[str] = field(default_factory=list)
    contradictions: list[str] = field(default_factory=list)


def _page_id_for_topic(topic: str) -> str:
    """Derive a stable, filesystem-safe page id from a ``topic``.

    A deterministic id keyed on the topic lets a later document about the same
    topic resolve to the *same* page, so its knowledge merges into (updates) the
    existing page instead of creating a duplicate.
    """
    digest = hashlib.sha256(topic.strip().lower().encode("utf-8")).hexdigest()
    return f"page-{digest[:16]}"


# --------------------------------------------------------------------------- #
# Servico_Ingestao (scaffold — later tasks add ingest/reprocess/etc.)
# --------------------------------------------------------------------------- #
class Servico_Ingestao:
    """Compiles knowledge from documents and indexes fallback chunks.

    Task 8.1 provides the pure text operations :meth:`extract_text` and
    :meth:`chunk_text`. Task 8.3 adds :meth:`compile_knowledge` — the core that
    invokes the injected :class:`LlmProvider` to compile a document's text into
    the curated wiki (create/update pages, strengthen cross-links, record
    contradictions or just log), delegating all persistence (page files, index,
    log) to the injected :class:`WikiStore`.

    Collaborators are injected via the constructor and default to ``None`` so
    the pure text helpers keep working without them; the orchestration methods
    validate that the collaborators they need are present. The remaining
    collaborators (FileStore, VectorStore, EmbeddingProvider) are wired in by
    the later ``ingest`` / ``reprocess`` / ``remove_document`` tasks.
    """

    def __init__(
        self,
        llm_provider: "LlmProvider | None" = None,
        wiki_store: "WikiStore | None" = None,
        file_store: "FileStore | None" = None,
        vector_store: "VectorStore | None" = None,
        embedding_provider: "EmbeddingProvider | None" = None,
        session_factory: "sessionmaker | None" = None,
        clock: Callable[[], float] = time.monotonic,
        timeout_seconds: float = INGESTION_TIMEOUT_SECONDS,
        logger: "LoggerLike | None" = None,
    ) -> None:
        self._llm = llm_provider
        self._wiki = wiki_store
        self._file_store = file_store
        self._vector = vector_store
        self._embedding = embedding_provider
        self._session_factory = session_factory
        # Central logger for handled ingestion failures (R6.4). Optional so
        # existing call sites/tests are unaffected; defaults to the module
        # logger.
        self._logger = logger or _LOGGER
        # A monotonic clock is injected so the 60s budget can be exercised
        # deterministically in tests (task 8.6) without real sleeps; the
        # deadline is checked between ingestion steps.
        self._clock = clock
        self._timeout_seconds = timeout_seconds

    def extract_text(self, document: "Document", content: bytes) -> str:
        """Extract text for ``document`` from its raw ``content`` (R2.1).

        Dispatches by ``document.type``. Raises :class:`ExtractionError` /
        :class:`EmptyExtractionError` on the ingestion failure path (R2.6).
        """
        return extract_text(content, document.type)

    def chunk_text(self, text: str) -> list[str]:
        """Split ``text`` into fallback chunks of <= ``MAX_CHUNK_CHARS`` (R2.2)."""
        return chunk_text(text)

    # ----------------------------------------------------------------------- #
    # Knowledge compilation (the core)
    # ----------------------------------------------------------------------- #
    def compile_knowledge(self, document: "Document", text: str) -> CompileResult:
        """Compile ``text`` into the curated wiki via the LLM (R2.1-R2.3).

        The core of the ingestion. It invokes the injected
        :class:`LlmProvider` with the extracted ``text`` and the knowledge
        already compiled (the existing pages, so the model can reconcile and
        cross-link), then maps the returned :class:`CompiledKnowledge` onto
        concrete WikiStore writes:

        - **No page yet for the topic** → :meth:`WikiStore.create_page`
          (``CREATE_PAGE``). ``document.id`` seeds ``source_document_ids``.
        - **Topic already has a page** → :meth:`WikiStore.update_page` merging
          the new content and cross-links (``UPDATE_PAGE``; and
          ``STRENGTHEN_LINKS`` when the merge adds cross-links). ``document.id``
          is added to ``source_document_ids`` if not already present.

        Whichever path runs, an ``INGEST`` entry is appended to the operation
        log with the LLM ``summary`` and the affected page (R2.3). Any
        contradictions the model surfaced (topics that already exist but whose
        content is being reconciled) are reported and flagged with
        ``RECORD_CONTRADICTION``. When the LLM yields no usable topic/content,
        nothing is written to the wiki and the run is a ``LOG_ONLY`` no-op.

        Persistence is fully delegated to the WikiStore; this method performs no
        direct file I/O, which keeps it deterministic and testable with
        :class:`FakeLlmProvider` and a WikiStore over a temporary directory.

        Raises:
            ValueError: if the LLM provider or WikiStore was not injected.
        """
        if self._llm is None:
            raise ValueError("compile_knowledge requer um LlmProvider injetado")
        if self._wiki is None:
            raise ValueError("compile_knowledge requer um WikiStore injetado")

        existing_pages = self._existing_knowledge()
        compiled = self._llm.compile_knowledge(text, existing_pages=existing_pages)

        result = CompileResult()

        topic = (compiled.topic or "").strip()
        content = (compiled.content or "").strip()
        # No usable knowledge learned: record a log-only no-op and return.
        if not topic or not content:
            self._append_ingest_log(
                document=document,
                affected_page_ids=[],
                summary=compiled.summary or "Nada novo compilado a partir do documento.",
            )
            result.actions.append(CompileAction.LOG_ONLY)
            return result

        page_id = _page_id_for_topic(topic)
        related_page_ids = self._resolve_related_page_ids(compiled.related_topics)

        if self._wiki.page_exists(page_id):
            self._update_existing_page(
                page_id=page_id,
                document=document,
                compiled=compiled,
                related_page_ids=related_page_ids,
                result=result,
            )
        else:
            self._create_new_page(
                page_id=page_id,
                document=document,
                compiled=compiled,
                related_page_ids=related_page_ids,
                result=result,
            )

        # Contradictions surfaced by the model against existing knowledge.
        contradictions = list(getattr(compiled, "contradictions", []) or [])
        if contradictions:
            result.contradictions.extend(contradictions)
            result.actions.append(CompileAction.RECORD_CONTRADICTION)

        self._append_ingest_log(
            document=document,
            affected_page_ids=list(result.affected_page_ids),
            summary=compiled.summary or f"Compilação do tópico '{topic}'.",
        )
        return result

    # ----------------------------------------------------------------------- #
    # ingest — orchestration with 60s budget + atomic two-layer rollback
    # ----------------------------------------------------------------------- #
    def ingest(self, document_id: str) -> None:
        """Run the full ingestion for ``document_id`` (R2.1-2.3, 2.6, 2.8-2.10).

        Orchestrates, under a 60s budget
        (:data:`INGESTION_TIMEOUT_SECONDS`):

        1. load the document metadata and read its raw bytes from the
           :class:`FileStore`;
        2. take a :meth:`WikiStore.snapshot` **before** any wiki edit so the
           whole wiki state can be reverted;
        3. extract text (:meth:`extract_text`);
        4. compile knowledge into the curated wiki (:meth:`compile_knowledge` —
           writes pages/index/log);
        5. chunk the text (:meth:`chunk_text`), embed each chunk with the
           :class:`EmbeddingProvider`, and write the resulting
           :class:`ChunkRecord`\\ s to the :class:`VectorStore` tagged with
           ``document_id``.

        **Atomicity (R2.8, R2.10).** On *any* failure — empty/failed extraction,
        compilation failure, embedding failure, write failure, or the 60s
        timeout — the two layers are rolled back atomically:
        :meth:`WikiStore.restore` reverts every page/index/log edit to the
        snapshot **and** :meth:`VectorStore.delete_by_document` removes any
        partially-written chunks. The document is then marked
        :data:`DocumentStatus.FALHA` with a specific ``error_reason``. The
        immutable raw source is preserved (never removed) so the document stays
        eligible for reprocessing (R4.5).

        **Success (R2.3).** On full success the document is marked
        :data:`DocumentStatus.INDEXADO` with ``chunk_count`` set to the number
        of indexed chunks.

        The 60s budget is enforced deterministically via an injected monotonic
        ``clock``: a deadline is computed at entry and checked between steps
        (and before writing embeddings). This keeps the timeout path testable
        without real sleeps (task 8.6).

        Raises:
            ValueError: if a required collaborator was not injected.
        """
        self._require_collaborators()

        document = self._load_document(document_id)
        content = self._file_store.read(document_id)

        # Snapshot the wiki BEFORE any edit so restore() is an exact reversal.
        snapshot = self._wiki.snapshot()
        deadline = self._clock() + self._timeout_seconds

        try:
            text = self._extract_with_reason(document, content)
            self._check_deadline(deadline)

            self._compile_with_reason(document, text)
            self._check_deadline(deadline)

            chunk_count = self._index_chunks_with_reason(
                document, text, deadline
            )
        except _IngestionFailure as failure:
            # Atomic two-layer rollback, then record the failure status.
            self._rollback(document_id, snapshot)
            self._mark_failed(document_id, failure.reason)
            return

        self._mark_indexed(document_id, chunk_count)

    # ----------------------------------------------------------------------- #
    # remove_document — purge derived content from both layers (R2.7)
    # ----------------------------------------------------------------------- #
    def remove_document(self, document_id: str) -> None:
        """Purge every trace of ``document_id`` derived into the knowledge base (R2.7).

        Removes the document's derived content from **both** layers:

        - the fallback vector layer, via
          :meth:`VectorStore.delete_by_document` — every chunk/embedding tagged
          with ``document_id`` is dropped;
        - the curated wiki core, via
          :meth:`WikiStore.remove_document_content` — pages whose *only* source
          is this document are removed, while pages with multiple sources keep
          their content and merely drop ``document_id`` from
          ``source_document_ids``.

        Content derived from **other** documents is preserved (R2.7): the wiki
        removal is selective and the vector deletion is scoped by
        ``document_id``. The immutable raw source is **not** removed here — per
        the design that is the responsibility of ``Servico_Upload.delete_document``;
        this method only purges the derived knowledge.

        Only the two collaborators it uses (VectorStore and WikiStore) are
        required; the LLM, FileStore, EmbeddingProvider and session factory are
        not needed to remove derived content.

        Raises:
            ValueError: if the VectorStore or WikiStore was not injected.
        """
        self._require_removal_collaborators()
        assert self._vector is not None
        assert self._wiki is not None
        self._vector.delete_by_document(document_id)
        self._wiki.remove_document_content(document_id)

    # ----------------------------------------------------------------------- #
    # reprocess — clean prior residue then restart ingestion (R4.5)
    # ----------------------------------------------------------------------- #
    def reprocess(self, document_id: str) -> None:
        """Restart ingestion for a failed document, clearing prior residue (R4.5).

        A document in status ``falha`` stays eligible for reprocessing. Before
        restarting, any residue a previous (partial or superseded) run may have
        left is purged from **both** layers using the same selective derived-
        content cleanup as :meth:`remove_document`
        (:meth:`VectorStore.delete_by_document` +
        :meth:`WikiStore.remove_document_content`), so a fresh run never merges
        onto stale chunks or wiki pages. Content derived from other documents is
        preserved.

        The document status is then reset to
        :data:`DocumentStatus.EM_PROCESSAMENTO` (the ``falha --> em_processamento``
        transition) and :meth:`ingest` is invoked to run the full ingestion
        again — reusing its snapshot/rollback, 60s timeout and final status
        handling (``indexado`` on success, ``falha`` with a reason otherwise).

        The immutable raw source (read by :meth:`ingest` from the FileStore) is
        never removed, which is what makes reprocessing possible.

        Raises:
            ValueError: if a required collaborator was not injected, or the
                document does not exist.
        """
        # ``ingest`` validates the full collaborator set; validate up front so
        # reprocess fails fast before touching either layer.
        self._require_collaborators()

        # 1. Clear any residue from a previous run (wiki pages + fallback chunks).
        assert self._vector is not None
        assert self._wiki is not None
        self._vector.delete_by_document(document_id)
        self._wiki.remove_document_content(document_id)

        # 2. Reset status to "em processamento" for the falha --> em_processamento
        #    transition, clearing any prior failure reason and chunk count.
        self._mark_processing(document_id)

        # 3. Restart the full ingestion (snapshot/rollback/timeout/status).
        self.ingest(document_id)

    def _require_removal_collaborators(self) -> None:
        """Validate the collaborators ``remove_document`` needs (VectorStore, WikiStore)."""
        missing = [
            name
            for name, value in (
                ("VectorStore", self._vector),
                ("WikiStore", self._wiki),
            )
            if value is None
        ]
        if missing:
            raise ValueError(
                "remove_document requer os colaboradores injetados: "
                + ", ".join(missing)
            )

    def _mark_processing(self, document_id: str) -> None:
        """Reset the document to EM_PROCESSAMENTO, clearing failure state (R4.5)."""
        self._update_document(
            document_id,
            status=DocumentStatus.EM_PROCESSAMENTO,
            error_reason=None,
            chunk_count=0,
        )

    # -- ingest helpers -----------------------------------------------------

    def _require_collaborators(self) -> None:
        """Validate that every collaborator ``ingest`` needs was injected."""
        missing = [
            name
            for name, value in (
                ("LlmProvider", self._llm),
                ("WikiStore", self._wiki),
                ("FileStore", self._file_store),
                ("VectorStore", self._vector),
                ("EmbeddingProvider", self._embedding),
                ("session_factory", self._session_factory),
            )
            if value is None
        ]
        if missing:
            raise ValueError(
                "ingest requer os colaboradores injetados: " + ", ".join(missing)
            )

    def _check_deadline(self, deadline: float) -> None:
        """Raise the timeout failure if the 60s budget has been exceeded (R2.9)."""
        if self._clock() > deadline:
            raise _IngestionFailure(REASON_TIMEOUT)

    def _extract_with_reason(self, document: "Document", content: bytes) -> str:
        """Extract text, mapping extraction failures to the R2.6 reason."""
        try:
            return self.extract_text(document, content)
        except ExtractionError as exc:
            raise _IngestionFailure(REASON_EXTRACTION) from exc

    def _compile_with_reason(self, document: "Document", text: str) -> None:
        """Compile knowledge into the wiki, mapping failures to the R2.6 reason."""
        try:
            self.compile_knowledge(document, text)
        except _IngestionFailure:
            raise
        except Exception as exc:  # noqa: BLE001 - any LLM/store failure is a failure
            raise _IngestionFailure(REASON_COMPILATION) from exc

    def _index_chunks_with_reason(
        self, document: "Document", text: str, deadline: float
    ) -> int:
        """Chunk + embed + write to the fallback layer, mapping failures.

        Embedding failures map to R2.8; write failures to R2.10. The deadline
        is re-checked before the (potentially costly) store write.
        """
        assert self._embedding is not None
        assert self._vector is not None

        chunks = self.chunk_text(text)

        records: list[ChunkRecord] = []
        for index, chunk in enumerate(chunks):
            self._check_deadline(deadline)
            try:
                embedding = self._embedding.embed_text(chunk)
            except Exception as exc:  # noqa: BLE001 - provider-specific errors
                raise _IngestionFailure(REASON_EMBEDDING) from exc
            records.append(
                ChunkRecord(
                    chunk_id=f"{document.id}:{index}",
                    document_id=document.id,
                    document_name=document.name,
                    text=chunk,
                    embedding=embedding,
                )
            )

        self._check_deadline(deadline)
        try:
            self._vector.add_chunks(records)
        except Exception as exc:  # noqa: BLE001 - store-specific errors
            raise _IngestionFailure(REASON_WRITE) from exc

        return len(records)

    def _rollback(self, document_id: str, snapshot: "WikiSnapshot") -> None:
        """Atomically revert both layers to the pre-ingestion state (R2.8/2.10).

        Restores the wiki to ``snapshot`` (undoing page/index/log edits) and
        removes every chunk tagged with ``document_id``. The raw source is left
        untouched.
        """
        assert self._wiki is not None
        assert self._vector is not None
        self._wiki.restore(snapshot)
        self._vector.delete_by_document(document_id)

    # -- document metadata access ------------------------------------------

    def _load_document(self, document_id: str) -> "Document":
        """Load the :class:`Document` metadata row, raising if absent."""
        assert self._session_factory is not None
        with self._session_factory() as session:
            row = session.get(DocumentORM, document_id)
            if row is None:
                raise ValueError(f"documento '{document_id}' não encontrado")
            return document_from_orm(row)

    def _mark_indexed(self, document_id: str, chunk_count: int) -> None:
        """Set the document status to INDEXADO with ``chunk_count`` (R2.3)."""
        self._update_document(
            document_id,
            status=DocumentStatus.INDEXADO,
            error_reason=None,
            chunk_count=chunk_count,
        )

    def _mark_failed(self, document_id: str, reason: str) -> None:
        """Set the document status to FALHA with ``reason`` (R2.6/2.8/2.9/2.10).

        Every handled ingestion failure funnels through here, so this is the
        single natural point to record the error centrally with structured
        context (R6.4): the ``reason`` is the error type/message and
        ``document_id`` the affected document. Logging is a side effect only;
        the failure status/reason persisted for the document are unchanged.
        """
        log_handled_error(
            self._logger,
            error_type=reason,
            message=reason,
            document_id=document_id,
        )
        self._update_document(
            document_id,
            status=DocumentStatus.FALHA,
            error_reason=reason,
            chunk_count=0,
        )

    def _update_document(
        self,
        document_id: str,
        status: DocumentStatus,
        error_reason: str | None,
        chunk_count: int,
    ) -> None:
        """Persist a status transition on the document metadata row."""
        assert self._session_factory is not None
        with self._session_factory() as session:
            row = session.get(DocumentORM, document_id)
            if row is None:  # pragma: no cover - defensive
                raise ValueError(f"documento '{document_id}' não encontrado")
            row.status = status.value
            row.error_reason = error_reason
            row.chunk_count = chunk_count
            session.add(row)
            session.commit()

    # -- compile_knowledge helpers -----------------------------------------

    def _existing_knowledge(self) -> list[CompiledKnowledge]:
        """Project the stored wiki pages into the LLM's ``existing_pages`` shape.

        Gives the model the knowledge already compiled so it can reconcile the
        new text with it (merge content, cross-link, flag contradictions).
        """
        assert self._wiki is not None
        pages: list[CompiledKnowledge] = []
        for page_id in self._wiki.list_page_ids():
            page = self._wiki.get_page(page_id)
            pages.append(
                CompiledKnowledge(
                    title=page.title,
                    topic=page.topic,
                    content=page.content,
                    related_topics=[],
                )
            )
        return pages

    def _resolve_related_page_ids(self, related_topics: list[str]) -> list[str]:
        """Map related topic names onto ids of pages that already exist.

        Only topics with an existing page become cross-links; unknown topics
        are ignored so a page never links to a non-existent target (keeping the
        wiki lint-clean). Order is preserved and duplicates collapsed.
        """
        assert self._wiki is not None
        resolved: list[str] = []
        seen: set[str] = set()
        for topic in related_topics or []:
            candidate = _page_id_for_topic(topic)
            if candidate in seen:
                continue
            if self._wiki.page_exists(candidate):
                seen.add(candidate)
                resolved.append(candidate)
        return resolved

    def _create_new_page(
        self,
        page_id: str,
        document: "Document",
        compiled: CompiledKnowledge,
        related_page_ids: list[str],
        result: CompileResult,
    ) -> None:
        """Create a brand-new wiki page for a topic seen for the first time."""
        assert self._wiki is not None
        now = datetime.now(timezone.utc)
        page = WikiPage(
            id=page_id,
            path=f"pages/{page_id}.md",
            title=compiled.title or compiled.topic,
            topic=compiled.topic,
            content=compiled.content.strip(),
            related_page_ids=related_page_ids,
            source_document_ids=[document.id],
            created_at=now,
            updated_at=now,
        )
        self._wiki.create_page(page)
        result.actions.append(CompileAction.CREATE_PAGE)
        if related_page_ids:
            result.actions.append(CompileAction.STRENGTHEN_LINKS)
        result.affected_page_ids.append(page_id)

    def _update_existing_page(
        self,
        page_id: str,
        document: "Document",
        compiled: CompiledKnowledge,
        related_page_ids: list[str],
        result: CompileResult,
    ) -> None:
        """Merge new knowledge into the existing page for a known topic."""
        assert self._wiki is not None
        page = self._wiki.get_page(page_id)

        merged_content = self._merge_content(page.content, compiled.content.strip())
        merged_links, links_grew = self._merge_links(
            page.related_page_ids, related_page_ids
        )

        self._wiki.update_page(
            page_id,
            content=merged_content,
            related_page_ids=merged_links,
        )

        # Track this document as a source of the (now multi-source) page.
        if document.id not in page.source_document_ids:
            refreshed = self._wiki.get_page(page_id)
            refreshed.source_document_ids = [
                *page.source_document_ids,
                document.id,
            ]
            refreshed.updated_at = datetime.now(timezone.utc)
            # Persist the updated source list through the store's writer.
            self._wiki._write_page_file(refreshed)  # noqa: SLF001 - intentional
            self._wiki._upsert_index_entry(refreshed)  # noqa: SLF001 - intentional

        result.actions.append(CompileAction.UPDATE_PAGE)
        if links_grew:
            result.actions.append(CompileAction.STRENGTHEN_LINKS)
        result.affected_page_ids.append(page_id)

    @staticmethod
    def _merge_content(existing: str, incoming: str) -> str:
        """Append ``incoming`` content to ``existing``, avoiding duplication.

        If the incoming content is already contained in the page, the page is
        left unchanged; otherwise the two are concatenated with a blank line so
        the merge is lossless and readable.
        """
        existing = existing.rstrip()
        incoming = incoming.strip()
        if not incoming or incoming in existing:
            return existing
        if not existing:
            return incoming
        return f"{existing}\n\n{incoming}"

    @staticmethod
    def _merge_links(
        existing: list[str], incoming: list[str]
    ) -> tuple[list[str], bool]:
        """Union of ``existing`` and ``incoming`` links, preserving order.

        Returns the merged list and whether any new link was added (which maps
        to a ``STRENGTHEN_LINKS`` action).
        """
        merged = list(existing)
        seen = set(existing)
        grew = False
        for link in incoming:
            if link not in seen:
                merged.append(link)
                seen.add(link)
                grew = True
        return merged, grew

    def _append_ingest_log(
        self,
        document: "Document",
        affected_page_ids: list[str],
        summary: str,
    ) -> None:
        """Append an INGEST entry to the wiki operation log (R2.3)."""
        assert self._wiki is not None
        self._wiki.append_log(
            OperationLogEntry(
                id=str(uuid.uuid4()),
                timestamp=datetime.now(timezone.utc),
                operation=OperationType.INGEST,
                document_id=document.id,
                affected_page_ids=affected_page_ids,
                summary=summary,
            )
        )


__all__ = [
    "ExtractionError",
    "EmptyExtractionError",
    "REASON_EXTRACTION",
    "REASON_COMPILATION",
    "REASON_EMBEDDING",
    "REASON_TIMEOUT",
    "REASON_WRITE",
    "extract_text",
    "chunk_text",
    "CompileResult",
    "Servico_Ingestao",
]
