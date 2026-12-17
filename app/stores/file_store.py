"""FileStore abstraction and local filesystem backend.

The ``FileStore`` is the persistence boundary for the raw uploaded sources
(``Fonte_Bruta``). Per the design, raw sources live under ``storage/raw/`` as
``<document_id>.<ext>`` and are **immutable** once written: a document is
stored exactly once, read back by its identifier and eventually removed.

Any storage failure is signaled by raising :class:`StorageError`. This lets the
caller (``Servico_Upload``) isolate the affected file and reject only that one,
while continuing to process the remaining files in a batch (R1.9).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from app import config


class StorageError(Exception):
    """Raised when a FileStore persistence operation fails.

    Signals a storage-layer failure (write, read or remove) so the caller can
    isolate the affected document without aborting the whole operation.
    """


class FileStore(ABC):
    """Abstract interface for immutable raw-source persistence.

    Implementations persist a document's bytes exactly once, expose read and
    remove by ``document_id`` and MUST raise :class:`StorageError` on any
    failure so callers can isolate the affected file.
    """

    @abstractmethod
    def store(self, document_id: str, extension: str, content: bytes) -> str:
        """Persist ``content`` for ``document_id`` immutably.

        Returns the storage path/reference recorded in the document metadata.
        Raises :class:`StorageError` on failure, including any attempt to
        overwrite an already-stored document (sources are immutable).
        """

    @abstractmethod
    def read(self, document_id: str) -> bytes:
        """Return the raw bytes previously stored for ``document_id``.

        Raises :class:`StorageError` if the document is not present or cannot
        be read.
        """

    @abstractmethod
    def remove(self, document_id: str) -> None:
        """Remove the raw source stored for ``document_id``.

        Idempotent: removing an absent document is a no-op. Raises
        :class:`StorageError` if an existing file cannot be removed.
        """

    @abstractmethod
    def exists(self, document_id: str) -> bool:
        """Return whether a raw source is stored for ``document_id``."""


class LocalFileStore(FileStore):
    """Filesystem-backed :class:`FileStore` writing to ``storage/raw/``.

    Files are stored as ``<document_id>.<ext>``. Writes are atomic (temp file
    + rename) and refuse to overwrite an existing document to preserve source
    immutability.
    """

    def __init__(self, raw_dir: Path | None = None) -> None:
        self._raw_dir = Path(raw_dir) if raw_dir is not None else config.RAW_DIR
        try:
            self._raw_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:  # pragma: no cover - environment dependent
            raise StorageError(
                f"não foi possível preparar o diretório de armazenamento: {exc}"
            ) from exc

    # -- internal helpers ---------------------------------------------------

    @staticmethod
    def _normalize_extension(extension: str) -> str:
        return extension[1:] if extension.startswith(".") else extension

    def _path_for(self, document_id: str, extension: str) -> Path:
        return self._raw_dir / f"{document_id}.{self._normalize_extension(extension)}"

    def _find_existing(self, document_id: str) -> Path | None:
        matches = sorted(self._raw_dir.glob(f"{document_id}.*"))
        return matches[0] if matches else None

    # -- FileStore interface ------------------------------------------------

    def store(self, document_id: str, extension: str, content: bytes) -> str:
        if self.exists(document_id):
            raise StorageError(
                f"fonte bruta já armazenada para o documento {document_id}; "
                "as fontes são imutáveis e não podem ser sobrescritas"
            )

        target = self._path_for(document_id, extension)
        tmp = target.with_suffix(target.suffix + ".tmp")
        try:
            tmp.write_bytes(content)
            tmp.replace(target)
        except OSError as exc:
            # Best-effort cleanup of a partial temp file, then signal failure.
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise StorageError(
                f"falha ao armazenar a fonte bruta do documento {document_id}: {exc}"
            ) from exc

        return str(target)

    def read(self, document_id: str) -> bytes:
        existing = self._find_existing(document_id)
        if existing is None:
            raise StorageError(
                f"nenhuma fonte bruta armazenada para o documento {document_id}"
            )
        try:
            return existing.read_bytes()
        except OSError as exc:
            raise StorageError(
                f"falha ao ler a fonte bruta do documento {document_id}: {exc}"
            ) from exc

    def remove(self, document_id: str) -> None:
        existing = self._find_existing(document_id)
        if existing is None:
            return
        try:
            existing.unlink()
        except OSError as exc:
            raise StorageError(
                f"falha ao remover a fonte bruta do documento {document_id}: {exc}"
            ) from exc

    def exists(self, document_id: str) -> bool:
        return self._find_existing(document_id) is not None


__all__ = ["FileStore", "LocalFileStore", "StorageError"]
