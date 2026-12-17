"""Property-based test for the document-listing completeness (task 2.2).

Feature: ai-wiki, Property 16: Completude da listagem de Documentos

*Para qualquer* conjunto de Documentos, a listagem produzida pela Interface_Web
SHALL incluir, para cada Documento, seu nome, tipo, tamanho, data de envio e
status de processamento.

**Validates: Requirements 4.1**
"""

from __future__ import annotations

from datetime import datetime, timezone

from hypothesis import given
from hypothesis import strategies as st

from app.constants import MAX_FILE_SIZE_BYTES, MAX_FILENAME_LENGTH, SUPPORTED_TYPES
from app.enums import DocumentStatus
from app.models import Document, serialize_document_list

# Fields the listing MUST expose for every document (R4.1):
# name, type, size, upload date and processing status.
REQUIRED_FIELDS = frozenset(
    {"name", "type", "size_bytes", "uploaded_at", "status"}
)


@st.composite
def documents(draw: st.DrawFn) -> Document:
    """Generate an arbitrary, valid :class:`Document`.

    Generators are constrained to the domain's input space so every draw is a
    valid document: a supported type, a non-empty bounded name, a size within
    the allowed range and any lifecycle status.
    """
    status = draw(st.sampled_from(list(DocumentStatus)))
    doc_type = draw(st.sampled_from(sorted(SUPPORTED_TYPES)))
    name = draw(
        st.text(min_size=1, max_size=MAX_FILENAME_LENGTH).filter(
            lambda s: len(s.strip()) > 0
        )
    )
    size_bytes = draw(st.integers(min_value=0, max_value=MAX_FILE_SIZE_BYTES))
    uploaded_at = draw(
        st.datetimes(
            min_value=datetime(2000, 1, 1),
            max_value=datetime(2100, 1, 1),
            timezones=st.just(timezone.utc),
        )
    )
    # error_reason only carries meaning on failure; keep it self-consistent.
    error_reason = (
        draw(st.text(min_size=1, max_size=200))
        if status == DocumentStatus.FALHA
        else None
    )
    chunk_count = (
        draw(st.integers(min_value=1, max_value=1000))
        if status == DocumentStatus.INDEXADO
        else 0
    )
    doc_id = draw(st.text(min_size=1, max_size=40).filter(lambda s: s.strip()))
    return Document(
        id=doc_id,
        name=name,
        type=doc_type,
        size_bytes=size_bytes,
        uploaded_at=uploaded_at,
        storage_path=f"storage/raw/{doc_id}.{doc_type}",
        status=status,
        error_reason=error_reason,
        chunk_count=chunk_count,
    )


@given(docs=st.lists(documents(), max_size=25))
def test_listing_is_complete_for_every_document(docs: list[Document]) -> None:
    """The serialized listing has exactly one complete entry per document.

    Feature: ai-wiki, Property 16: Completude da listagem de Documentos
    Validates: Requirements 4.1
    """
    listing = serialize_document_list(docs)

    # One entry per document, in order (bijective correspondence).
    assert len(listing) == len(docs)

    for item, doc in zip(listing, docs):
        # Every required field is present for every document (R4.1).
        assert REQUIRED_FIELDS <= item.keys()

        # And each field faithfully reflects the source document, so the
        # listing is not merely present but correct.
        assert item["name"] == doc.name
        assert item["type"] == doc.type
        assert item["size_bytes"] == doc.size_bytes
        assert item["status"] == doc.status.value
        # uploaded_at is serialized (mode="json"); it must be non-empty and
        # decode back to the original instant.
        assert item["uploaded_at"]
        assert datetime.fromisoformat(item["uploaded_at"]) == doc.uploaded_at
