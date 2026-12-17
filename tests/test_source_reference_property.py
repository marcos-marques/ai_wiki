"""Property-based tests for SourceReference serialization (task 2.3).

Feature: ai-wiki, Property 11: Referências de origem correspondem às fontes
efetivamente usadas.

Scope of this task (per tasks.md 2.3): the *serialization* of
:class:`SourceReference` — the piece that guarantees a citation is always
self-describing and round-trips without ambiguity, preserving both the ``kind``
discriminator (wiki_page vs chunk) and the identifying fields of the actual
source it describes. The full end-to-end assembly of references from the source
context provided to the LLM is re-exercised later in the Servico_Chat task
(10.10).
"""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from app.enums import SourceKind
from app.models import (
    SourceReference,
    deserialize_source_references,
    serialize_source_references,
)

# --------------------------------------------------------------------------- #
# Generators
# --------------------------------------------------------------------------- #
# Identifying fields must be non-empty: the model validator requires a truthy
# page_id/page_title (wiki_page) or document_id/document_name (chunk). We
# constrain the generators to the valid input space rather than filtering.
_ids = st.text(min_size=1, max_size=40)


@st.composite
def wiki_page_refs(draw) -> SourceReference:
    """A well-formed wiki_page reference."""
    return SourceReference.for_wiki_page(
        page_id=draw(_ids),
        page_title=draw(_ids),
    )


@st.composite
def chunk_refs(draw) -> SourceReference:
    """A well-formed chunk reference."""
    return SourceReference.for_chunk(
        document_id=draw(_ids),
        document_name=draw(_ids),
    )


def source_refs() -> st.SearchStrategy[SourceReference]:
    """An arbitrary SourceReference of either kind."""
    return st.one_of(wiki_page_refs(), chunk_refs())


# --------------------------------------------------------------------------- #
# Property 11 (serialization slice)
# --------------------------------------------------------------------------- #
@given(ref=source_refs())
def test_source_reference_roundtrip_preserves_kind_and_identity(ref):
    """Feature: ai-wiki, Property 11: Referências de origem correspondem às
    fontes efetivamente usadas.

    Serializing then deserializing an arbitrary reference of either kind
    preserves the kind discriminator and the identifying fields of the actual
    source, so the reference keeps describing exactly that source.
    """
    restored = SourceReference.from_dict(ref.to_dict())

    assert restored == ref
    assert restored.kind == ref.kind

    if ref.kind == SourceKind.WIKI_PAGE:
        assert restored.page_id == ref.page_id
        assert restored.page_title == ref.page_title
        # A wiki_page reference never leaks chunk-shaped identity.
        assert restored.document_id is None
        assert restored.document_name is None
    else:
        assert restored.document_id == ref.document_id
        assert restored.document_name == ref.document_name
        # A chunk reference never leaks wiki_page-shaped identity.
        assert restored.page_id is None
        assert restored.page_title is None


@given(ref=source_refs())
def test_serialized_source_reference_carries_only_kind_relevant_fields(ref):
    """Feature: ai-wiki, Property 11: Referências de origem correspondem às
    fontes efetivamente usadas.

    The serialized wire form is compact and unambiguous: it always names the
    kind and only the identifying fields relevant to that kind.
    """
    data = ref.to_dict()

    assert data["kind"] == ref.kind.value
    if ref.kind == SourceKind.WIKI_PAGE:
        assert set(data) == {"kind", "page_id", "page_title"}
        assert data["page_id"] == ref.page_id
        assert data["page_title"] == ref.page_title
    else:
        assert set(data) == {"kind", "document_id", "document_name"}
        assert data["document_id"] == ref.document_id
        assert data["document_name"] == ref.document_name


@given(refs=st.lists(source_refs(), max_size=10))
def test_source_reference_list_roundtrip_preserves_order_and_identity(refs):
    """Feature: ai-wiki, Property 11: Referências de origem correspondem às
    fontes efetivamente usadas.

    A list of mixed-kind references round-trips through the list-level
    serialization helpers preserving order, kinds and identifying fields — the
    set of citations stays exactly the set of sources it was built from.
    """
    restored = deserialize_source_references(serialize_source_references(refs))

    assert restored == refs
    assert [r.kind for r in restored] == [r.kind for r in refs]
