"""Unit tests for the core domain models and SQLite metadata schema.

Covers task 2.1: model validation, SourceReference serialization
(wiki_page vs chunk), document-listing serialization (R4.1) and ORM
round-trips against an in-memory SQLite database.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.constants import MAX_CHUNK_CHARS, MAX_FILE_SIZE_BYTES, MAX_FILENAME_LENGTH
from app.enums import ChatRole, DocumentStatus, OperationType, SourceKind
from app.models import (
    ChatMessage,
    ChunkRecord,
    Document,
    OperationLogEntry,
    SourceReference,
    WikiIndex,
    WikiIndexEntry,
    WikiPage,
    deserialize_source_references,
    serialize_document_list,
    serialize_source_references,
)
from app.models.db import (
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


# --------------------------------------------------------------------------- #
# Document validation
# --------------------------------------------------------------------------- #
def _doc(**overrides) -> Document:
    base = dict(
        id="doc-1",
        name="report.pdf",
        type="pdf",
        size_bytes=1024,
        storage_path="storage/raw/doc-1.pdf",
    )
    base.update(overrides)
    return Document(**base)


def test_document_defaults_to_processing_status():
    doc = _doc()
    assert doc.status == DocumentStatus.EM_PROCESSAMENTO
    assert doc.chunk_count == 0
    assert doc.error_reason is None


def test_document_type_normalized_and_validated():
    doc = _doc(type=".PDF")
    assert doc.type == "pdf"


def test_document_rejects_unsupported_type():
    with pytest.raises(ValidationError):
        _doc(type="exe")


def test_document_rejects_oversized_file():
    with pytest.raises(ValidationError):
        _doc(size_bytes=MAX_FILE_SIZE_BYTES + 1)


def test_document_rejects_overlong_name():
    with pytest.raises(ValidationError):
        _doc(name="a" * (MAX_FILENAME_LENGTH + 1))


# --------------------------------------------------------------------------- #
# SourceReference validation + serialization
# --------------------------------------------------------------------------- #
def test_source_reference_wiki_page_serialization_roundtrip():
    ref = SourceReference.for_wiki_page(page_id="p-1", page_title="Topic A")
    data = ref.to_dict()
    assert data == {
        "kind": "wiki_page",
        "page_id": "p-1",
        "page_title": "Topic A",
    }
    assert SourceReference.from_dict(data) == ref


def test_source_reference_chunk_serialization_roundtrip():
    ref = SourceReference.for_chunk(document_id="d-1", document_name="report.pdf")
    data = ref.to_dict()
    assert data == {
        "kind": "chunk",
        "document_id": "d-1",
        "document_name": "report.pdf",
    }
    assert SourceReference.from_dict(data) == ref


def test_wiki_page_reference_requires_page_fields():
    with pytest.raises(ValidationError):
        SourceReference(kind=SourceKind.WIKI_PAGE, page_id="p-1")  # missing title


def test_chunk_reference_requires_document_fields():
    with pytest.raises(ValidationError):
        SourceReference(kind=SourceKind.CHUNK, document_id="d-1")  # missing name


def test_serialize_and_deserialize_source_reference_list():
    refs = [
        SourceReference.for_wiki_page("p-1", "A"),
        SourceReference.for_chunk("d-1", "report.pdf"),
    ]
    serialized = serialize_source_references(refs)
    assert deserialize_source_references(serialized) == refs


def test_deserialize_empty_source_references():
    assert deserialize_source_references(None) == []
    assert deserialize_source_references([]) == []


# --------------------------------------------------------------------------- #
# ChunkRecord validation
# --------------------------------------------------------------------------- #
def test_chunk_record_rejects_overlong_text():
    with pytest.raises(ValidationError):
        ChunkRecord(
            chunk_id="c-1",
            document_id="d-1",
            document_name="report.pdf",
            text="x" * (MAX_CHUNK_CHARS + 1),
        )


# --------------------------------------------------------------------------- #
# ChatMessage validation
# --------------------------------------------------------------------------- #
def test_user_message_cannot_carry_sources():
    with pytest.raises(ValidationError):
        ChatMessage(
            id="m-1",
            session_id="s-1",
            role=ChatRole.USER,
            content="oi",
            sources=[SourceReference.for_wiki_page("p-1", "A")],
        )


def test_assistant_message_carries_sources():
    msg = ChatMessage(
        id="m-1",
        session_id="s-1",
        role=ChatRole.ASSISTANT,
        content="resposta",
        sources=[SourceReference.for_chunk("d-1", "report.pdf")],
    )
    assert len(msg.sources) == 1


# --------------------------------------------------------------------------- #
# Wiki index / log models
# --------------------------------------------------------------------------- #
def test_wiki_index_holds_entries():
    index = WikiIndex(
        entries=[WikiIndexEntry(page_id="p-1", title="A", path="wiki/pages/p-1.md")]
    )
    assert index.entries[0].page_id == "p-1"


def test_operation_log_entry_defaults():
    entry = OperationLogEntry(id="op-1", operation=OperationType.INGEST)
    assert entry.affected_page_ids == []
    assert entry.document_id is None


# --------------------------------------------------------------------------- #
# Document listing serialization (R4.1)
# --------------------------------------------------------------------------- #
def test_serialize_document_list_includes_required_fields():
    docs = [
        _doc(id="d-1", name="a.pdf", type="pdf", size_bytes=10),
        _doc(
            id="d-2",
            name="b.csv",
            type="csv",
            size_bytes=20,
            status=DocumentStatus.INDEXADO,
            chunk_count=3,
        ),
    ]
    listing = serialize_document_list(docs)
    assert len(listing) == 2
    for item in listing:
        # R4.1: name, type, size, upload date and processing status present.
        assert {"name", "type", "size_bytes", "uploaded_at", "status"} <= item.keys()
    assert listing[1]["status"] == DocumentStatus.INDEXADO.value
    assert listing[1]["chunk_count"] == 3


# --------------------------------------------------------------------------- #
# ORM schema + round-trips
# --------------------------------------------------------------------------- #
@pytest.fixture()
def session_factory():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    return make_session_factory(engine)


def test_document_orm_roundtrip(session_factory):
    doc = _doc(status=DocumentStatus.INDEXADO, chunk_count=5, error_reason=None)
    with session_factory() as session:
        session.add(document_to_orm(doc))
        session.commit()
    with session_factory() as session:
        from app.models.db import DocumentORM

        row = session.get(DocumentORM, "doc-1")
        restored = document_from_orm(row)
    assert restored.id == doc.id
    assert restored.status == DocumentStatus.INDEXADO
    assert restored.chunk_count == 5
    assert restored.type == "pdf"


def test_wiki_page_orm_roundtrip_preserves_lists(session_factory):
    page = WikiPage(
        id="p-1",
        path="wiki/pages/p-1.md",
        title="Topic A",
        topic="A",
        content="# A\n",
        related_page_ids=["p-2", "p-3"],
        source_document_ids=["d-1", "d-2"],
    )
    with session_factory() as session:
        session.add(wiki_page_to_orm(page))
        session.commit()
    with session_factory() as session:
        from app.models.db import WikiPageORM

        row = session.get(WikiPageORM, "p-1")
        restored = wiki_page_from_orm(row, content="# A\n")
    assert restored.related_page_ids == ["p-2", "p-3"]
    assert restored.source_document_ids == ["d-1", "d-2"]
    assert restored.title == "Topic A"


def test_chat_message_orm_roundtrip_preserves_sources(session_factory):
    msg = ChatMessage(
        id="m-1",
        session_id="s-1",
        role=ChatRole.ASSISTANT,
        content="resposta",
        sources=[
            SourceReference.for_wiki_page("p-1", "A"),
            SourceReference.for_chunk("d-1", "report.pdf"),
        ],
        created_at=datetime(2024, 1, 1, tzinfo=timezone.utc),
    )
    with session_factory() as session:
        session.add(chat_message_to_orm(msg))
        session.commit()
    with session_factory() as session:
        from app.models.db import ChatMessageORM

        row = session.get(ChatMessageORM, "m-1")
        restored = chat_message_from_orm(row)
    assert restored.role == ChatRole.ASSISTANT
    assert restored.sources == msg.sources
