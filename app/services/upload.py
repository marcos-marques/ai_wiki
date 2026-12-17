"""Servico_Upload — file validation building blocks.

This module implements the validation core of ``Servico_Upload``: batch-size
validation (1..20) and per-file validation in strict precedence order
(formato → nome → tamanho). ``upload_batch`` (full independent per-file
processing, persistence and ingestion enqueue) is implemented in a later task
(4.4); the pieces here are structured so that task can build on top of them.

Design references (see design.md "Servico_Upload"):
- Batch size check (1..20) precedes per-file processing (R1.2, R1.3).
- Per-file validation order: formato → nome (<=255) → tamanho (<=50MB), each
  with its own specific message (R1.4-R1.7). Precedence matters: an unsupported
  format is reported as a format error even if it is also oversized.
- Supported formats: PDF, DOCX, TXT, Markdown, CSV (R1.10).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Protocol

from app.constants import (
    MAX_FILE_SIZE_BYTES,
    MAX_FILENAME_LENGTH,
    MAX_FILES_PER_BATCH,
    SUPPORTED_TYPES,
)
from app.enums import DocumentStatus
from app.logging import LoggerLike, get_logger, log_handled_error
from app.models.db import document_to_orm
from app.models.domain import Document
from app.stores.file_store import FileStore, StorageError

#: Central logger for the upload flow. Handled errors are recorded here with
#: structured context (R6.4); the friendly user-facing rejection message is
#: unchanged.
_LOGGER = get_logger(__name__)


class RejectionRule(str, Enum):
    """Which validation rule rejected a file (or the batch).

    Lets callers/tests assert *which* rule fired without matching on message
    text. ``None`` (no rejection) is represented by the file being accepted.
    """

    BATCH_EMPTY = "batch_empty"          # R1.2 — no files selected
    BATCH_TOO_LARGE = "batch_too_large"  # R1.3 — more than 20 files
    UNSUPPORTED_FORMAT = "unsupported_format"  # R1.5 — not a Fonte_Suportada
    FILENAME_TOO_LONG = "filename_too_long"    # R1.6 — name > 255 chars
    FILE_TOO_LARGE = "file_too_large"          # R1.7 — size > 50MB


@dataclass(frozen=True)
class IncomingFile:
    """A single file presented to the upload service for validation.

    ``size_bytes`` is the declared/known size of the payload. ``content`` is
    optional at validation time (the batch endpoint may stream bytes lazily);
    when provided it is authoritative and its length is used as the size.
    """

    filename: str
    size_bytes: int
    content: bytes | None = None

    @property
    def effective_size(self) -> int:
        """Size used for validation: the byte length when content is present."""
        if self.content is not None:
            return len(self.content)
        return self.size_bytes

    @property
    def extension(self) -> str:
        """Lowercased extension without the leading dot (``""`` if none)."""
        name = self.filename
        dot = name.rfind(".")
        if dot == -1 or dot == len(name) - 1:
            return ""
        return name[dot + 1 :].lower()


@dataclass(frozen=True)
class ValidationOutcome:
    """Result of validating a single :class:`IncomingFile`.

    - ``accepted`` is ``True`` when every rule passes.
    - On rejection, ``rule`` identifies the failing rule and ``reason`` carries
      the user-facing, rule-specific message (R1.5-R1.7).
    - ``file_type`` holds the normalized (lowercased, dot-stripped) extension
      when the file is accepted, so the caller can record it as metadata (R1.4).
    """

    accepted: bool
    rule: RejectionRule | None = None
    reason: str | None = None
    file_type: str | None = None

    @classmethod
    def accept(cls, file_type: str) -> "ValidationOutcome":
        return cls(accepted=True, file_type=file_type)

    @classmethod
    def reject(cls, rule: RejectionRule, reason: str) -> "ValidationOutcome":
        return cls(accepted=False, rule=rule, reason=reason)


class BatchSizeError(Exception):
    """Raised when the batch size is outside the allowed 1..20 range.

    Carries the specific :class:`RejectionRule` and user-facing message so the
    API layer can reject the whole operation before per-file processing
    (R1.2, R1.3).
    """

    def __init__(self, rule: RejectionRule, message: str) -> None:
        super().__init__(message)
        self.rule = rule
        self.message = message


# --- messages --------------------------------------------------------------- #

def _supported_formats_message() -> str:
    formats = ", ".join(sorted(SUPPORTED_TYPES))
    return f"formato não suportado; formatos aceitos: {formats}"


_EMPTY_BATCH_MESSAGE = "ao menos um arquivo deve ser selecionado"
_BATCH_LIMIT_MESSAGE = (
    f"limite máximo de {MAX_FILES_PER_BATCH} arquivos por operação"
)
_FILENAME_LIMIT_MESSAGE = (
    f"o nome do arquivo excede o limite de {MAX_FILENAME_LENGTH} caracteres"
)
_SIZE_LIMIT_MESSAGE = (
    f"o arquivo excede o tamanho máximo permitido de "
    f"{MAX_FILE_SIZE_BYTES // (1024 * 1024)} MB"
)


# --- batch-size validation (runs BEFORE per-file processing) ---------------- #

def validate_batch_size(file_count: int) -> None:
    """Validate the batch size against the allowed 1..20 range (R1.2, R1.3).

    Called before any per-file processing. Rejects the whole operation by
    raising :class:`BatchSizeError`:

    - empty batch (0 files) → "ao menos um arquivo deve ser selecionado" (R1.2)
    - more than ``MAX_FILES_PER_BATCH`` files → limit message (R1.3)

    A valid batch size returns ``None`` and processing continues per-file.
    """
    if file_count <= 0:
        raise BatchSizeError(RejectionRule.BATCH_EMPTY, _EMPTY_BATCH_MESSAGE)
    if file_count > MAX_FILES_PER_BATCH:
        raise BatchSizeError(RejectionRule.BATCH_TOO_LARGE, _BATCH_LIMIT_MESSAGE)


# --- per-file validation (strict precedence: formato → nome → tamanho) ------ #

def validate_file(file: IncomingFile) -> ValidationOutcome:
    """Validate a single file in strict precedence order (R1.4-R1.7).

    Order is significant and short-circuits on the first failing rule:

    1. **formato** — the extension must be a ``Fonte_Suportada`` (R1.5).
    2. **nome** — the filename must be at most 255 characters (R1.6).
    3. **tamanho** — the payload must be at most 50 MB (R1.7).

    Because format is checked first, an unsupported file that is *also*
    oversized is reported as a format error, not a size error. A file that
    passes all rules is accepted with its normalized ``file_type`` (R1.4).
    """
    # 1. formato
    extension = file.extension
    if extension not in SUPPORTED_TYPES:
        return ValidationOutcome.reject(
            RejectionRule.UNSUPPORTED_FORMAT, _supported_formats_message()
        )

    # 2. nome
    if len(file.filename) > MAX_FILENAME_LENGTH:
        return ValidationOutcome.reject(
            RejectionRule.FILENAME_TOO_LONG, _FILENAME_LIMIT_MESSAGE
        )

    # 3. tamanho
    if file.effective_size > MAX_FILE_SIZE_BYTES:
        return ValidationOutcome.reject(
            RejectionRule.FILE_TOO_LARGE, _SIZE_LIMIT_MESSAGE
        )

    return ValidationOutcome.accept(file_type=extension)


# --- storage-failure message ------------------------------------------------ #

_STORAGE_FAILURE_MESSAGE = "falha no armazenamento do arquivo"


# --- per-file batch result -------------------------------------------------- #

@dataclass(frozen=True)
class UploadResultItem:
    """Outcome of processing a single file within an ``upload_batch`` call.

    One item is produced per input file, in the same order (R1.8):

    - ``accepted`` is ``True`` when the file passed validation *and* was
      persisted; ``document_id`` then carries the generated identifier.
    - ``accepted`` is ``False`` when the file was rejected (validation or a
      storage failure); ``reason`` carries the user-facing message and no
      metadata is recorded for it (R1.9).
    """

    filename: str
    accepted: bool
    document_id: str | None = None
    reason: str | None = None

    @classmethod
    def accept(cls, filename: str, document_id: str) -> "UploadResultItem":
        return cls(filename=filename, accepted=True, document_id=document_id)

    @classmethod
    def reject(cls, filename: str, reason: str) -> "UploadResultItem":
        return cls(filename=filename, accepted=False, reason=reason)


# --- injected collaborators (structural typing for testability) ------------- #

class SessionFactory(Protocol):
    """Minimal structural type for a SQLAlchemy ``sessionmaker``.

    ``upload_batch`` only needs a context-managed session exposing ``add`` and
    ``commit``, so tests can supply either a real in-memory sqlite session
    factory or a lightweight fake.
    """

    def __call__(self):  # pragma: no cover - structural typing only
        ...


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# --- Servico_Upload --------------------------------------------------------- #

class Servico_Upload:
    """Receives, validates, persists and catalogs uploaded files.

    Each file in a batch is processed independently (R1.8): a rejection (by
    validation or by a storage failure) isolates only that file and never
    prevents the remaining files from being processed (R1.9). Accepted files
    are persisted to the :class:`FileStore` *before* their metadata is
    recorded, so a storage failure leaves no metadata behind. Metadata is
    written with an initial status of ``em processamento`` and the ingestion
    is enqueued (R2.4).

    Collaborators are injected for testability:

    - ``file_store`` — the raw-source persistence boundary (may raise
      :class:`StorageError`).
    - ``session_factory`` — a callable yielding a context-managed metadata
      session (``with session_factory() as session: session.add(...);
      session.commit()``).
    - ``enqueue_ingestion`` — optional hook called with the ``document_id`` of
      each accepted file to schedule background ingestion. Defaults to a no-op;
      the actual ingestion is implemented elsewhere.
    """

    def __init__(
        self,
        file_store: FileStore,
        session_factory: SessionFactory,
        enqueue_ingestion: Callable[[str], None] | None = None,
        logger: LoggerLike | None = None,
    ) -> None:
        self._file_store = file_store
        self._session_factory = session_factory
        self._enqueue_ingestion = enqueue_ingestion or (lambda _document_id: None)
        # Central logger for handled errors (R6.4). Optional so existing call
        # sites and tests are unaffected; defaults to the module logger.
        self._logger = logger or _LOGGER

    def validate_file(self, file: IncomingFile) -> ValidationOutcome:
        """Validate a single file (delegates to :func:`validate_file`)."""
        return validate_file(file)

    def upload_batch(self, files: Sequence[IncomingFile]) -> list[UploadResultItem]:
        """Validate the batch, then process each file independently.

        Order of operations (R1.1, R1.8, R1.9, R2.4):

        1. ``validate_batch_size(len(files))`` — an invalid batch size raises
           :class:`BatchSizeError`, rejecting the whole operation before any
           per-file work (the endpoint translates it into an operation-level
           rejection).
        2. For each file, independently:
           a. ``validate_file`` — on rejection, emit a rejected result with the
              rule-specific reason and record nothing.
           b. otherwise generate a ``document_id`` and persist the bytes via
              the FileStore. A :class:`StorageError` rejects only this file
              (storage-failure reason), writes no metadata and lets the rest
              continue (R1.9).
           c. on successful persistence, record the ``Document`` metadata with
              status ``em processamento``, enqueue the ingestion and emit an
              accepted result carrying the ``document_id`` (R2.4).
        3. Return one :class:`UploadResultItem` per file, in input order (R1.8).
        """
        validate_batch_size(len(files))

        results: list[UploadResultItem] = []
        for file in files:
            results.append(self._process_one(file))
        return results

    # -- per-file processing ------------------------------------------------

    def _process_one(self, file: IncomingFile) -> UploadResultItem:
        outcome = self.validate_file(file)
        if not outcome.accepted:
            # (a) validation rejection — record nothing.
            return UploadResultItem.reject(
                file.filename, outcome.reason or "arquivo rejeitado"
            )

        document_id = uuid.uuid4().hex
        file_type = outcome.file_type or file.extension
        content = file.content if file.content is not None else b""

        # (b) persist BEFORE recording metadata; isolate storage failures.
        try:
            storage_path = self._file_store.store(document_id, file_type, content)
        except StorageError as exc:
            # Handled error (R6.4): record the storage failure with structured
            # context; the user still sees only the friendly rejection message.
            log_handled_error(
                self._logger,
                error_type="storage_failure",
                message=str(exc) or _STORAGE_FAILURE_MESSAGE,
                document_id=document_id,
                filename=file.filename,
            )
            return UploadResultItem.reject(file.filename, _STORAGE_FAILURE_MESSAGE)

        # (c) persistence OK — record metadata (status=em processamento) and
        # enqueue the ingestion.
        document = Document(
            id=document_id,
            name=file.filename,
            type=file_type,
            size_bytes=file.effective_size,
            uploaded_at=_utcnow(),
            storage_path=storage_path,
            status=DocumentStatus.EM_PROCESSAMENTO,
        )
        with self._session_factory() as session:
            session.add(document_to_orm(document))
            session.commit()

        self._enqueue_ingestion(document_id)
        return UploadResultItem.accept(file.filename, document_id)


__all__ = [
    "IncomingFile",
    "ValidationOutcome",
    "RejectionRule",
    "BatchSizeError",
    "UploadResultItem",
    "Servico_Upload",
    "validate_file",
    "validate_batch_size",
]
