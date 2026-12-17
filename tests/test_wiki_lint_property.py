"""Property-based tests for wiki integrity after Lint (task 6.5).

Feature: ai-wiki, Property 14: Integridade da wiki após Lint.

Design statement (design.md, Property 14):

    Para qualquer estado da Base_de_Conhecimento_Wiki, após a execução da
    operação de Lint o índice global (index.md) SHALL conter exatamente uma
    entrada para cada página de wiki existente e nenhum cross-link interno SHALL
    apontar para uma página inexistente; além disso, executar o Lint novamente
    sobre o estado já corrigido não SHALL produzir novas correções
    (idempotência).

Validates: Requirements 2.1, 2.2, 2.3.

Strategy
--------
Each example generates an arbitrary wiki state:

- a set of pages with distinct ids, each carrying ``related_page_ids`` that may
  reference existing *or* non-existent page ids (broken links) and may repeat
  ids (stale/duplicate cross-refs);
- an optionally *corrupted* index built directly on disk: entries for existing
  pages may be dropped (missing entries), orphan entries for non-existent pages
  may be added, and existing entries may be duplicated.

We then run ``lint()`` and assert the three invariants of Property 14 hold:
(a) exactly one index entry per existing page and none for a non-existent page;
(b) no internal cross-link points to a non-existent page; and
(c) idempotence — a second ``lint()`` over the corrected state reports nothing.

The WikiStore is filesystem-backed, so each example is isolated in its own
temporary directory created *inside* the test body (``@given`` re-executes the
body many times, so a function-scoped ``tmp_path`` fixture must not be used
directly with ``@given``).
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.models.domain import WikiIndex, WikiIndexEntry, WikiPage
from app.stores.wiki_store import WikiStore

# --------------------------------------------------------------------------- #
# Generators
# --------------------------------------------------------------------------- #
# Page ids are simple, distinct, filesystem-safe tokens so that the on-disk
# ``pages/<id>.md`` layout is unambiguous.
_page_ids = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyz0123456789",
    min_size=1,
    max_size=8,
)

# Ids that are guaranteed *not* to be real pages: the "x-" prefix is never used
# by the generated page ids above (which are lowercase alnum without "-").
_nonexistent_ids = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyz0123456789",
    min_size=1,
    max_size=8,
).map(lambda s: f"x-{s}")


@st.composite
def wiki_states(draw):
    """Generate an arbitrary (possibly corrupted) wiki state.

    Returns a tuple ``(pages, corrupt_index)`` where ``pages`` is a list of
    :class:`WikiPage` with distinct ids and ``corrupt_index`` is either ``None``
    (leave the index as maintained by ``create_page``) or a
    :class:`WikiIndex` to overwrite ``index.md`` with, modelling the three
    index-corruption modes.
    """
    ids = draw(st.lists(_page_ids, min_size=0, max_size=6, unique=True))

    pages: list[WikiPage] = []
    for page_id in ids:
        # related_page_ids mixes real ids, non-existent ids and duplicates.
        related = draw(
            st.lists(
                st.one_of(
                    st.sampled_from(ids) if ids else _nonexistent_ids,
                    _nonexistent_ids,
                ),
                min_size=0,
                max_size=5,
            )
        )
        pages.append(
            WikiPage(
                id=page_id,
                path=f"pages/{page_id}.md",
                title=f"Título {page_id}",
                topic=draw(st.sampled_from(["", "tópico-a", "tópico-b"])),
                content=f"Conteúdo da página {page_id}",
                related_page_ids=related,
                source_document_ids=["doc-1"],
            )
        )

    corrupt_index: WikiIndex | None = None
    if draw(st.booleans()):
        entries: list[WikiIndexEntry] = []
        # Start from real pages, optionally dropping some (missing entries) and
        # duplicating some (stale duplicate entries).
        for page in pages:
            keep = draw(st.booleans())
            if keep:
                entry = WikiIndexEntry(
                    page_id=page.id,
                    title=page.title,
                    topic=page.topic,
                    path=f"pages/{page.id}.md",
                )
                entries.append(entry)
                if draw(st.booleans()):
                    # Duplicate this entry.
                    entries.append(entry)
        # Add orphan entries pointing to non-existent pages.
        orphans = draw(st.lists(_nonexistent_ids, min_size=0, max_size=3, unique=True))
        for orphan_id in orphans:
            entries.append(
                WikiIndexEntry(
                    page_id=orphan_id,
                    title=f"Órfã {orphan_id}",
                    topic="",
                    path=f"pages/{orphan_id}.md",
                )
            )
        corrupt_index = WikiIndex(entries=entries)

    return pages, corrupt_index


def _build_store(base_dir: Path, pages, corrupt_index) -> WikiStore:
    """Create a WikiStore on ``base_dir`` populated with the generated state."""
    store = WikiStore(base_dir=base_dir)
    for page in pages:
        store.create_page(page)
    if corrupt_index is not None:
        # Overwrite index.md with the corrupted index, bypassing the CRUD path.
        store._write_index(corrupt_index)
    return store


# --------------------------------------------------------------------------- #
# Property 14
# --------------------------------------------------------------------------- #
@settings(suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(state=wiki_states())
def test_lint_restores_wiki_integrity_and_is_idempotent(state):
    """Feature: ai-wiki, Property 14: Integridade da wiki após Lint.

    For any generated wiki state (arbitrary pages with broken/duplicate
    cross-links and an optionally corrupted index), after ``lint()``:

    (a) ``index.md`` holds exactly one entry per existing page and no entry for
        a non-existent page;
    (b) no page's ``related_page_ids`` points to a non-existent page; and
    (c) running ``lint()`` again over the corrected state produces no new
        corrections (empty report, ``fixed_count == 0``) — idempotence.
    """
    pages, corrupt_index = state

    # Each example gets its own isolated temporary wiki directory. @given
    # re-runs this body many times, so we create the directory here rather than
    # relying on a function-scoped tmp_path fixture.
    with tempfile.TemporaryDirectory() as tmp:
        base_dir = Path(tmp) / "wiki"
        store = _build_store(base_dir, pages, corrupt_index)

        existing_ids = set(store.list_page_ids())

        # First lint: repairs the state.
        store.lint()

        # (a) Index integrity: exactly one entry per existing page, none extra.
        index = store.read_index()
        index_ids = [e.page_id for e in index.entries]
        assert sorted(index_ids) == sorted(existing_ids), (
            "index deve conter exatamente uma entrada por página existente"
        )
        assert len(index_ids) == len(set(index_ids)), (
            "index não pode conter entradas duplicadas"
        )

        # (b) No internal cross-link points to a non-existent page.
        for page_id in store.list_page_ids():
            page = store.get_page(page_id)
            for ref in page.related_page_ids:
                assert ref in existing_ids, (
                    f"cross-link '{ref}' da página '{page_id}' aponta para "
                    f"página inexistente após o lint"
                )
            # Cross-links must also be free of stale duplicates.
            assert len(page.related_page_ids) == len(set(page.related_page_ids)), (
                f"related_page_ids da página '{page_id}' contém duplicatas "
                f"após o lint"
            )

        # (c) Idempotence: a second lint over the corrected state is a no-op.
        second = store.lint()
        assert second.issues == [], (
            "um segundo lint sobre estado íntegro não deve reportar problemas"
        )
        assert second.fixed_count == 0, (
            "um segundo lint sobre estado íntegro não deve aplicar correções"
        )


@settings(suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(state=wiki_states())
def test_lint_preserves_valid_cross_links(state):
    """Feature: ai-wiki, Property 14: Integridade da wiki após Lint.

    Lint só remove cross-links quebrados e duplicados: toda referência a uma
    página *existente* (na sua primeira ocorrência) permanece após o lint,
    garantindo que a correção não destrói conteúdo curado válido.
    """
    pages, corrupt_index = state

    with tempfile.TemporaryDirectory() as tmp:
        base_dir = Path(tmp) / "wiki"
        store = _build_store(base_dir, pages, corrupt_index)
        existing_ids = set(store.list_page_ids())

        # Expected cleaned cross-links per page: valid ids, de-duplicated,
        # first-occurrence order preserved.
        expected: dict[str, list[str]] = {}
        for page in pages:
            cleaned: list[str] = []
            seen: set[str] = set()
            for ref in page.related_page_ids:
                if ref in existing_ids and ref not in seen:
                    seen.add(ref)
                    cleaned.append(ref)
            expected[page.id] = cleaned

        store.lint()

        for page_id in store.list_page_ids():
            page = store.get_page(page_id)
            assert page.related_page_ids == expected[page_id], (
                f"os cross-links válidos da página '{page_id}' não foram "
                f"preservados na ordem original após o lint"
            )
