"""Core domain data models for the IA Wiki backend (Pydantic 2.x).

These are the pure, validated domain objects that flow through the services and
stores. They are independent of the persistence layer (SQLAlchemy ORM lives in
:mod:`app.models.db`) so the domain logic can be exercised in isolation.

Covered models (per design "Data Models"):

- :class:`Document`            -- uploaded source metadata (SQLite ``documents``)
- :class:`WikiPage`            -- curated knowledge page (SQLite ``wiki_pages`` + Markdown)
- :class:`WikiIndexEntry`      -- one entry of the global index (``index.md``)
- :class:`WikiIndex`           -- the global index (table of contents)
- :class:`OperationLogEntry`   -- append-only operation log entry (``log.md``)
- :class:`ChunkRecord`         -- fallback vector record (ChromaDB)
- :class:`ChatSession`         -- a chat conversation
- :class:`ChatMessage`         -- a chat message (SQLite ``chat_messages``)
- :class:`SourceReference`     -- a cited source (wiki_page vs chunk)
- :class:`DocumentListItem`    -- serialized row for the document listing (R4.1)
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.constants import (
    MAX_CHUNK_CHARS,
    MAX_FILE_SIZE_BYTES,
    MAX_FILENAME_LENGTH,
    SUPPORTED_TYPES,
)
from app.enums import ChatRole, DocumentStatus, OperationType, SourceKind


def _utcnow() -> datetime:
    """Timezone-aware UTC timestamp used as a default factory."""
    return datetime.now(timezone.utc)


class _Base(BaseModel):
    """Shared model configuration."""

    model_config = ConfigDict(
        # Accept enum instances or their string values on input.
        use_enum_values=False,
        # Validate on assignment so mutations keep invariants.
        validate_assignment=True,
        extra="forbid",
    )


# --------------------------------------------------------------------------- #
# Document
# --------------------------------------------------------------------------- #
class Document(_Base):
    """Metadata for an uploaded source document (SQLite ``documents`` table).

    Validation mirrors the upload rules referenced by the design: supported
    type, filename length (<=255) and size (<=50MB). ``error_reason`` is only
    meaningful when ``status`` is FALHA.
    """

    id: str
    name: str = Field(min_length=1, max_length=MAX_FILENAME_LENGTH)
    type: str
    size_bytes: int = Field(ge=0, le=MAX_FILE_SIZE_BYTES)
    uploaded_at: datetime = Field(default_factory=_utcnow)
    storage_path: str
    status: DocumentStatus = DocumentStatus.EM_PROCESSAMENTO
    error_reason: str | None = None
    chunk_count: int = Field(default=0, ge=0)

    @field_validator("type")
    @classmethod
    def _type_supported(cls, value: str) -> str:
        normalized = value.lower().lstrip(".")
        if normalized not in SUPPORTED_TYPES:
            supported = ", ".join(sorted(SUPPORTED_TYPES))
            raise ValueError(
                f"tipo '{value}' não suportado; formatos aceitos: {supported}"
            )
        return normalized


# --------------------------------------------------------------------------- #
# WikiPage
# --------------------------------------------------------------------------- #
class WikiPage(_Base):
    """A curated knowledge page.

    Content lives in ``wiki/pages/<id>.md``; metadata is mirrored in SQLite.
    A page can derive from multiple documents (``source_document_ids``), which
    is essential for selective removal on document deletion.
    """

    id: str
    path: str
    title: str = Field(min_length=1)
    topic: str = ""
    content: str = ""
    related_page_ids: list[str] = Field(default_factory=list)
    source_document_ids: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)


# --------------------------------------------------------------------------- #
# Wiki index
# --------------------------------------------------------------------------- #
class WikiIndexEntry(_Base):
    """A single entry of the global wiki index (one per existing page)."""

    page_id: str
    title: str
    topic: str = ""
    path: str


class WikiIndex(_Base):
    """The global wiki index (table of contents)."""

    entries: list[WikiIndexEntry] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# Operation log
# --------------------------------------------------------------------------- #
class OperationLogEntry(_Base):
    """An append-only operation-log entry (ingest/update/lint/remove)."""

    id: str
    timestamp: datetime = Field(default_factory=_utcnow)
    operation: OperationType
    document_id: str | None = None
    affected_page_ids: list[str] = Field(default_factory=list)
    summary: str = ""


# --------------------------------------------------------------------------- #
# Chunk record (fallback vector layer)
# --------------------------------------------------------------------------- #
class ChunkRecord(_Base):
    """A fallback vector record derived from a raw source.

    ``text`` is bounded by MAX_CHUNK_CHARS (the chunking invariant is enforced
    at chunking time; here we assert the same upper bound defensively).
    """

    chunk_id: str
    document_id: str
    document_name: str
    text: str = Field(min_length=1, max_length=MAX_CHUNK_CHARS)
    embedding: list[float] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# Source reference (citations)
# --------------------------------------------------------------------------- #
class SourceReference(_Base):
    """A cited source in a chat answer.

    Two shapes, discriminated by :class:`SourceKind`:

    - ``WIKI_PAGE``: ``page_id`` / ``page_title`` identify the cited page.
    - ``CHUNK``:     ``document_id`` / ``document_name`` identify the raw source.

    The validator enforces that the fields relevant to the ``kind`` are
    present, so a reference is always self-describing and round-trips through
    serialization without ambiguity.
    """

    kind: SourceKind
    page_id: str | None = None
    page_title: str | None = None
    document_id: str | None = None
    document_name: str | None = None

    @model_validator(mode="after")
    def _check_shape(self) -> "SourceReference":
        if self.kind == SourceKind.WIKI_PAGE:
            if not self.page_id or not self.page_title:
                raise ValueError(
                    "SourceReference com kind=wiki_page requer page_id e page_title"
                )
        elif self.kind == SourceKind.CHUNK:
            if not self.document_id or not self.document_name:
                raise ValueError(
                    "SourceReference com kind=chunk requer document_id e document_name"
                )
        return self

    # -- serialization helpers ------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        """Serialize to a plain JSON-ready dict.

        Only the fields relevant to the ``kind`` are emitted, keeping the
        wire/stored form compact and unambiguous.
        """
        if self.kind == SourceKind.WIKI_PAGE:
            return {
                "kind": SourceKind.WIKI_PAGE.value,
                "page_id": self.page_id,
                "page_title": self.page_title,
            }
        return {
            "kind": SourceKind.CHUNK.value,
            "document_id": self.document_id,
            "document_name": self.document_name,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SourceReference":
        """Rebuild a :class:`SourceReference` from :meth:`to_dict` output."""
        kind = SourceKind(data["kind"])
        if kind == SourceKind.WIKI_PAGE:
            return cls(
                kind=kind,
                page_id=data.get("page_id"),
                page_title=data.get("page_title"),
            )
        return cls(
            kind=kind,
            document_id=data.get("document_id"),
            document_name=data.get("document_name"),
        )

    @classmethod
    def for_wiki_page(cls, page_id: str, page_title: str) -> "SourceReference":
        """Convenience constructor for a wiki-page citation."""
        return cls(kind=SourceKind.WIKI_PAGE, page_id=page_id, page_title=page_title)

    @classmethod
    def for_chunk(cls, document_id: str, document_name: str) -> "SourceReference":
        """Convenience constructor for a fallback-chunk citation."""
        return cls(
            kind=SourceKind.CHUNK,
            document_id=document_id,
            document_name=document_name,
        )


def serialize_source_references(refs: list[SourceReference]) -> list[dict[str, Any]]:
    """Serialize a list of source references to JSON-ready dicts."""
    return [ref.to_dict() for ref in refs]


def deserialize_source_references(
    data: list[dict[str, Any]] | None,
) -> list[SourceReference]:
    """Rebuild a list of source references from serialized dicts."""
    if not data:
        return []
    return [SourceReference.from_dict(item) for item in data]


# --------------------------------------------------------------------------- #
# Chat
# --------------------------------------------------------------------------- #
class ChatMessage(_Base):
    """A single chat message. ``sources`` is only populated for assistant messages."""

    id: str
    session_id: str
    role: ChatRole
    content: str
    sources: list[SourceReference] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=_utcnow)

    @model_validator(mode="after")
    def _sources_only_for_assistant(self) -> "ChatMessage":
        if self.role == ChatRole.USER and self.sources:
            raise ValueError("mensagens do usuário não podem ter referências de origem")
        return self


class ChatSession(_Base):
    """A chat conversation. History is queried separately, ordered and capped."""

    id: str
    created_at: datetime = Field(default_factory=_utcnow)


class SessionSummary(_Base):
    """A persisted chat session projected for the conversations sidebar (R5.6, R5.7).

    Carries the title (provisional or derived from the first question) plus the
    creation and last-activity timestamps used to order the listing by
    ``updated_at`` descending.
    """

    session_id: str
    title: str
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)


# --------------------------------------------------------------------------- #
# Document listing (R4.1 serialization)
# --------------------------------------------------------------------------- #
class DocumentListItem(_Base):
    """A serialized document row for the listing shown by the Interface_Web.

    Guarantees the presence of name, type, size, upload date and status for
    every document (R4.1). ``error_reason`` is included so the UI can surface a
    reprocess affordance on failure (R4.5).
    """

    id: str
    name: str
    type: str
    size_bytes: int
    uploaded_at: datetime
    status: DocumentStatus
    error_reason: str | None = None
    chunk_count: int = 0

    @classmethod
    def from_document(cls, document: Document) -> "DocumentListItem":
        """Project a :class:`Document` onto the listing shape."""
        return cls(
            id=document.id,
            name=document.name,
            type=document.type,
            size_bytes=document.size_bytes,
            uploaded_at=document.uploaded_at,
            status=document.status,
            error_reason=document.error_reason,
            chunk_count=document.chunk_count,
        )


def serialize_document_list(documents: list[Document]) -> list[dict[str, Any]]:
    """Serialize a set of documents into the listing payload (R4.1).

    Each item includes name, type, size, upload date and processing status.
    """
    return [
        DocumentListItem.from_document(doc).model_dump(mode="json")
        for doc in documents
    ]


__all__ = [
    "Document",
    "WikiPage",
    "WikiIndexEntry",
    "WikiIndex",
    "OperationLogEntry",
    "ChunkRecord",
    "SourceReference",
    "serialize_source_references",
    "deserialize_source_references",
    "ChatMessage",
    "ChatSession",
    "SessionSummary",
    "DocumentListItem",
    "serialize_document_list",
]
