"""SQLAlchemy 2.0 ORM models and engine/session setup for IA Wiki metadata.

Defines the SQLite schema for the three metadata tables described in the
design:

- ``documents``     -- uploaded source metadata + processing status (R4.1)
- ``wiki_pages``    -- curated page metadata (content lives in ``wiki/pages/``)
- ``chat_messages`` -- chat history, with serialized source references (R3.5)
- ``chat_sessions`` -- persisted conversations for the sidebar (R5.6, R5.7)

List (JSON) columns (``related_page_ids``, ``source_document_ids``,
``sources``) are stored as JSON text since SQLite has no native array type.
The ``sources`` column of ``chat_messages`` uses the compact SourceReference
serialization (wiki_page vs chunk) from :mod:`app.models.domain`.

Conversion helpers map between ORM rows and the pure domain models so services
and stores can work with validated domain objects.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    DateTime,
    Integer,
    String,
    Text,
    create_engine,
    inspect,
    text,
)
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    sessionmaker,
)

from app.config import DB_PATH
from app.enums import ChatRole, DocumentStatus
from app.models.domain import (
    ChatMessage,
    ChatSession,
    Document,
    SessionSummary,
    SourceReference,
    WikiPage,
    deserialize_source_references,
    serialize_source_references,
)


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- #
# ORM models
# --------------------------------------------------------------------------- #
class DocumentORM(Base):
    """Row of the ``documents`` table."""

    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    type: Mapped[str] = mapped_column(String(16), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=DocumentStatus.EM_PROCESSAMENTO.value
    )
    error_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class WikiPageORM(Base):
    """Row of the ``wiki_pages`` table (metadata; content on disk)."""

    __tablename__ = "wiki_pages"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    path: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    topic: Mapped[str] = mapped_column(Text, nullable=False, default="")
    related_page_ids: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    source_document_ids: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


class ChatMessageORM(Base):
    """Row of the ``chat_messages`` table."""

    __tablename__ = "chat_messages"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    # Per-session monotonic insertion counter. Chat history must be presented
    # strictly in insertion order, but ``created_at`` can collide at microsecond
    # resolution when the USER and ASSISTANT messages of one exchange are written
    # back to back, and the random-UUID ``id`` is not a chronological tiebreaker.
    # ``seq`` is assigned deterministically at append time (max(seq)+1 for the
    # session), giving a DB-agnostic, collision-free ordering key.
    seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0, index=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # Serialized list[SourceReference] via the compact SourceReference form.
    sources: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


class ChatSessionORM(Base):
    """Row of the ``chat_sessions`` table (persisted conversation metadata)."""

    __tablename__ = "chat_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    # Indexed to order the sidebar listing by most recent activity (R5.7).
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, index=True
    )


# --------------------------------------------------------------------------- #
# ORM <-> domain conversion
# --------------------------------------------------------------------------- #
def document_to_orm(document: Document) -> DocumentORM:
    return DocumentORM(
        id=document.id,
        name=document.name,
        type=document.type,
        size_bytes=document.size_bytes,
        uploaded_at=document.uploaded_at,
        storage_path=document.storage_path,
        status=(
            document.status.value
            if isinstance(document.status, DocumentStatus)
            else document.status
        ),
        error_reason=document.error_reason,
        chunk_count=document.chunk_count,
    )


def document_from_orm(row: DocumentORM) -> Document:
    return Document(
        id=row.id,
        name=row.name,
        type=row.type,
        size_bytes=row.size_bytes,
        uploaded_at=row.uploaded_at,
        storage_path=row.storage_path,
        status=DocumentStatus(row.status),
        error_reason=row.error_reason,
        chunk_count=row.chunk_count,
    )


def wiki_page_to_orm(page: WikiPage) -> WikiPageORM:
    return WikiPageORM(
        id=page.id,
        path=page.path,
        title=page.title,
        topic=page.topic,
        related_page_ids=list(page.related_page_ids),
        source_document_ids=list(page.source_document_ids),
        created_at=page.created_at,
        updated_at=page.updated_at,
    )


def wiki_page_from_orm(row: WikiPageORM, content: str = "") -> WikiPage:
    return WikiPage(
        id=row.id,
        path=row.path,
        title=row.title,
        topic=row.topic,
        content=content,
        related_page_ids=list(row.related_page_ids or []),
        source_document_ids=list(row.source_document_ids or []),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def chat_message_to_orm(message: ChatMessage) -> ChatMessageORM:
    return ChatMessageORM(
        id=message.id,
        session_id=message.session_id,
        role=message.role.value if isinstance(message.role, ChatRole) else message.role,
        content=message.content,
        sources=serialize_source_references(message.sources),
        created_at=message.created_at,
    )


def chat_message_from_orm(row: ChatMessageORM) -> ChatMessage:
    sources: list[SourceReference] = deserialize_source_references(row.sources)
    return ChatMessage(
        id=row.id,
        session_id=row.session_id,
        role=ChatRole(row.role),
        content=row.content,
        sources=sources,
        created_at=row.created_at,
    )


def chat_session_to_orm(session: ChatSession, title: str) -> ChatSessionORM:
    return ChatSessionORM(
        id=session.id,
        title=title,
        created_at=session.created_at,
        updated_at=session.created_at,
    )


def chat_session_from_orm(row: ChatSessionORM) -> ChatSession:
    return ChatSession(id=row.id, created_at=row.created_at)


def session_summary_from_orm(row: ChatSessionORM) -> SessionSummary:
    return SessionSummary(
        session_id=row.id,
        title=row.title,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


# --------------------------------------------------------------------------- #
# Engine / session setup
# --------------------------------------------------------------------------- #
def make_engine(db_path: str | None = None, echo: bool = False):
    """Create a SQLAlchemy engine for the SQLite metadata database.

    Pass ``"sqlite:///:memory:"`` (or a path) to override the default on-disk
    location, which is handy for tests.
    """
    if db_path is None:
        url = f"sqlite:///{DB_PATH}"
    elif db_path.startswith("sqlite:"):
        url = db_path
    else:
        url = f"sqlite:///{db_path}"
    return create_engine(url, echo=echo, future=True)


def make_session_factory(engine) -> sessionmaker:
    """Create a configured ``sessionmaker`` bound to ``engine``."""
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


def _column_default_literal(column) -> str | None:
    """Return a SQL literal for a NOT NULL column's ``ADD COLUMN`` DEFAULT.

    SQLite refuses ``ALTER TABLE ADD COLUMN`` for a NOT NULL column on a table
    that already has rows unless a DEFAULT is supplied. We derive that default
    from the ORM column's Python-side ``default`` when it is a simple scalar,
    otherwise we fall back to a type-appropriate zero value (0 for integers,
    empty string for text). This only affects legacy pre-migration rows.
    """
    default = getattr(column, "default", None)
    if default is not None and getattr(default, "is_scalar", False):
        value = default.arg
        if isinstance(value, bool):
            return "1" if value else "0"
        if isinstance(value, (int, float)):
            return str(value)
        if isinstance(value, str):
            escaped = value.replace("'", "''")
            return f"'{escaped}'"

    # Fall back based on the affinity of the compiled type.
    type_name = str(column.type).upper()
    if any(token in type_name for token in ("INT", "REAL", "FLOAT", "NUMERIC", "DECIMAL")):
        return "0"
    if any(token in type_name for token in ("CHAR", "TEXT", "CLOB", "STRING")):
        return "''"
    # JSON and other types default to an empty text literal.
    return "''"


def _add_missing_columns(engine) -> None:
    """Additively migrate existing SQLite tables to match the ORM schema.

    ``Base.metadata.create_all`` only creates missing *tables*; it never adds
    columns to a table that already exists. This helper inspects each mapped
    table and issues ``ALTER TABLE ... ADD COLUMN`` for any ORM column that is
    absent from the persisted schema. It is idempotent (already-present columns
    are skipped) and tolerates duplicate-column races.
    """
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())

    for table_name, table in Base.metadata.tables.items():
        # Only tables that already exist can be migrated. Fresh tables were
        # just created by create_all with the full, current schema.
        if table_name not in existing_tables:
            continue

        existing_columns = {col["name"] for col in inspector.get_columns(table_name)}

        for column in table.columns:
            if column.name in existing_columns:
                continue

            type_ddl = column.type.compile(dialect=engine.dialect)
            clause = f'"{column.name}" {type_ddl}'
            if not column.nullable:
                default_literal = _column_default_literal(column)
                clause += " NOT NULL"
                if default_literal is not None:
                    clause += f" DEFAULT {default_literal}"

            statement = f'ALTER TABLE "{table_name}" ADD COLUMN {clause}'
            try:
                with engine.begin() as conn:
                    conn.execute(text(statement))
            except Exception as exc:  # noqa: BLE001
                # Tolerate a concurrent migration that already added the column.
                if "duplicate column" in str(exc).lower():
                    continue
                raise


def init_db(engine) -> None:
    """Create metadata tables and additively migrate any existing ones.

    Fresh databases get the full schema from ``create_all``. Databases created
    before newer columns (e.g. ``chat_messages.seq``) were introduced are
    upgraded in place via a lightweight, idempotent ADD COLUMN migration so
    that queries ordering by those columns keep working. Safe to call
    repeatedly.
    """
    Base.metadata.create_all(engine)
    _add_missing_columns(engine)


__all__ = [
    "Base",
    "DocumentORM",
    "WikiPageORM",
    "ChatMessageORM",
    "ChatSessionORM",
    "document_to_orm",
    "document_from_orm",
    "wiki_page_to_orm",
    "wiki_page_from_orm",
    "chat_message_to_orm",
    "chat_message_from_orm",
    "chat_session_to_orm",
    "chat_session_from_orm",
    "session_summary_from_orm",
    "make_engine",
    "make_session_factory",
    "init_db",
]
