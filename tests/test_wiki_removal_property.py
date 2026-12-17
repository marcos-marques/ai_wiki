"""Property-based test for selective removal of derived wiki content (task 6.6).

Feature: ai-wiki, Property 7: Remoção de um Documento purga chunks e conteúdo
de wiki derivado.

Scope of this task (per tasks.md 6.6): the **wiki** slice of Property 7 —
:meth:`WikiStore.remove_document_content`. Removing a document ``D`` from a
wiki whose pages derive from multiple documents SHALL:

- remove every page whose only source is ``D``
  (``source_document_ids == [D]``), including its index entry;
- keep every multi-source page but drop ``D`` from its ``source_document_ids``,
  preserving the page's content (derived from the other documents);
- leave untouched every page that does not reference ``D`` at all.

The chunk/fallback slice of the same property is exercised separately in task
8.8.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from app.models import WikiPage
from app.stores.wiki_store import WikiStore

# --------------------------------------------------------------------------- #
# Generators
# --------------------------------------------------------------------------- #
# A small universe of document ids; pages draw a non-empty subset as sources.
_DOC_IDS = ["doc-a", "doc-b", "doc-c", "doc-d"]

# Text used for title/topic/content. Constrained to letters, digits and spaces
# so the content round-trips through the filesystem byte-for-byte: this
# property is about *which* pages survive removal and that surviving content is
# preserved, not about newline normalization on write/read. Carriage returns
# get translated by text-mode file IO, which is an orthogonal concern.
_SAFE_TEXT = st.text(
    alphabet=st.characters(
        whitelist_categories=("Lu", "Ll", "Nd"),
        whitelist_characters=" ",
    ),
    max_size=60,
)


@st.composite
def wiki_scenarios(draw):
    """Generate a wiki population plus the document ``D`` to remove.

    Returns a tuple ``(pages, doc_to_remove)`` where:

    - ``pages`` is a list of :class:`WikiPage` with **unique** ids, each with a
      non-empty subset of ``_DOC_IDS`` as ``source_document_ids``;
    - ``doc_to_remove`` is one of ``_DOC_IDS`` (it may or may not be referenced
      by any page, which lets us also cover the no-op case).
    """
    n_pages = draw(st.integers(min_value=0, max_value=6))
    # Unique page ids so there is no collision when writing files.
    page_ids = draw(
        st.lists(
            st.uuids().map(str),
            min_size=n_pages,
            max_size=n_pages,
            unique=True,
        )
    )

    pages: list[WikiPage] = []
    for page_id in page_ids:
        sources = draw(
            st.lists(
                st.sampled_from(_DOC_IDS),
                min_size=1,
                max_size=len(_DOC_IDS),
                unique=True,
            )
        )
        content = draw(_SAFE_TEXT)
        title = draw(_SAFE_TEXT.filter(lambda s: len(s) >= 1))
        topic = draw(_SAFE_TEXT)
        pages.append(
            WikiPage(
                id=page_id,
                path=f"pages/{page_id}.md",
                title=title,
                topic=topic,
                content=content,
                source_document_ids=sources,
            )
        )

    doc_to_remove = draw(st.sampled_from(_DOC_IDS))
    return pages, doc_to_remove


# --------------------------------------------------------------------------- #
# Property 7 (wiki slice)
# --------------------------------------------------------------------------- #
@given(scenario=wiki_scenarios())
def test_remove_document_content_purges_single_source_and_preserves_rest(scenario):
    """Feature: ai-wiki, Property 7: Remoção de um Documento purga chunks e
    conteúdo de wiki derivado.

    For any wiki with pages derived from multiple documents, removing a
    document ``D`` removes exactly the pages sourced solely from ``D``, drops
    ``D`` from multi-source pages while preserving their content, and leaves
    every page that does not reference ``D`` untouched. The index mirrors the
    surviving pages exactly.
    """
    pages, doc = scenario

    # Isolate each example in its own temp dir. We do NOT use the tmp_path
    # fixture directly with @given: the test body re-executes per example, so
    # we create a fresh directory inside the body.
    with tempfile.TemporaryDirectory() as base:
        store = WikiStore(base_dir=Path(base))

        # Snapshot the pre-removal state (id -> page) for before/after checks.
        before: dict[str, WikiPage] = {p.id: p for p in pages}
        for page in pages:
            store.create_page(page)

        # Classify pages against the document being removed.
        expected_removed = {
            pid for pid, p in before.items() if p.source_document_ids == [doc]
        }
        expected_updated = {
            pid
            for pid, p in before.items()
            if doc in p.source_document_ids and p.source_document_ids != [doc]
        }
        expected_untouched = {
            pid for pid, p in before.items() if doc not in p.source_document_ids
        }

        store.remove_document_content(doc)

        surviving_ids = set(store.list_page_ids())
        index_ids = {e.page_id for e in store.read_index().entries}

        # 1. Single-source pages of D are gone (page file + index entry).
        for pid in expected_removed:
            assert not store.page_exists(pid)
            assert pid not in surviving_ids
            assert pid not in index_ids

        # 2. Multi-source pages survive with D dropped and content preserved.
        for pid in expected_updated:
            assert store.page_exists(pid)
            assert pid in index_ids
            after = store.get_page(pid)
            original = before[pid]
            assert doc not in after.source_document_ids
            assert after.source_document_ids == [
                s for s in original.source_document_ids if s != doc
            ]
            # Content (derived from the other documents) is preserved intact.
            assert after.content == original.content
            assert after.title == original.title
            assert after.topic == original.topic

        # 3. Pages that never referenced D are left fully intact.
        for pid in expected_untouched:
            assert store.page_exists(pid)
            assert pid in index_ids
            after = store.get_page(pid)
            original = before[pid]
            assert after.source_document_ids == original.source_document_ids
            assert after.content == original.content
            assert after.title == original.title
            assert after.topic == original.topic

        # The surviving set is exactly updated + untouched, and the index
        # entry set mirrors the surviving pages one-to-one.
        assert surviving_ids == expected_updated | expected_untouched
        assert index_ids == surviving_ids
