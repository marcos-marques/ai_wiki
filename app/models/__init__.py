"""Domain data models and persistence layer.

Exposes the pure Pydantic domain models (:mod:`app.models.domain`) and the
SQLAlchemy ORM models + engine/session helpers (:mod:`app.models.db`).
"""

from __future__ import annotations

from app.models.db import (
    Base,
    ChatMessageORM,
    DocumentORM,
    WikiPageORM,
    chat_message_from_orm,
    chat_message_to_orm,
    document_from_orm,
    document_to_orm,
    init_db,
    make_engine,
    make_session_factory,
    wiki_page_from_orm,
    wiki_page_to_orm,
)
from app.models.domain import (
    ChatMessage,
    ChatSession,
    ChunkRecord,
    Document,
    DocumentListItem,
    OperationLogEntry,
    SourceReference,
    WikiIndex,
    WikiIndexEntry,
    WikiPage,
    deserialize_source_references,
    serialize_document_list,
    serialize_source_references,
)

__all__ = [
    # Domain models
    "Document",
    "WikiPage",
    "WikiIndexEntry",
    "WikiIndex",
    "OperationLogEntry",
    "ChunkRecord",
    "SourceReference",
    "ChatMessage",
    "ChatSession",
    "DocumentListItem",
    "serialize_source_references",
    "deserialize_source_references",
    "serialize_document_list",
    # ORM + persistence
    "Base",
    "DocumentORM",
    "WikiPageORM",
    "ChatMessageORM",
    "document_to_orm",
    "document_from_orm",
    "wiki_page_to_orm",
    "wiki_page_from_orm",
    "chat_message_to_orm",
    "chat_message_from_orm",
    "make_engine",
    "make_session_factory",
    "init_db",
]
