"""Tests for the WikiStore lint operation (task 6.4).

Covers the idempotent integrity verification + auto-repair (R7.4-R7.6):

- a missing index entry for an existing page is added;
- an orphan index entry (pointing to a page that no longer exists) is removed;
- a broken internal cross-link is dropped from the page;
- a stale/duplicated cross-ref is collapsed;
- a healthy wiki yields no corrections and logs nothing;
- lint is idempotent (a second run over the repaired wiki fixes nothing).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.enums import OperationType
from app.models.domain import WikiIndex, WikiPage
from app.stores.wiki_store import WikiStore


@pytest.fixture()
def store(tmp_path: Path) -> WikiStore:
    return WikiStore(base_dir=tmp_path / "wiki")


def _page(page_id: str, **overrides) -> WikiPage:
    data = {
        "id": page_id,
        "path": f"pages/{page_id}.md",
        "title": f"Título {page_id}",
        "topic": "tópico",
        "content": f"Conteúdo da página {page_id}",
        "related_page_ids": [],
        "source_document_ids": ["doc-1"],
    }
    data.update(overrides)
    return WikiPage(**data)


# -- missing index entry -----------------------------------------------------


def test_lint_adds_missing_index_entry(store: WikiStore):
    store.create_page(_page("p1"))
    # Simulate a page whose index entry is missing by wiping the index.
    store._write_index(WikiIndex(entries=[]))
    assert [e.page_id for e in store.read_index().entries] == []

    report = store.lint()

    assert [e.page_id for e in store.read_index().entries] == ["p1"]
    assert report.fixed_count == 1
    kinds = {i.kind for i in report.issues}
    assert kinds == {"missing_index_entry"}
    assert report.issues[0].auto_fixed is True


# -- orphan index entry ------------------------------------------------------


def test_lint_removes_orphan_index_entry(store: WikiStore):
    store.create_page(_page("p1"))
    # Add an index entry pointing to a page that does not exist.
    index = store.read_index()
    index.entries.append(_orphan_entry("ghost"))
    store._write_index(index)
    assert "ghost" in {e.page_id for e in store.read_index().entries}

    report = store.lint()

    remaining = {e.page_id for e in store.read_index().entries}
    assert "ghost" not in remaining
    assert "p1" in remaining
    assert any(
        i.kind == "missing_index_entry" and i.page_id == "ghost" for i in report.issues
    )
    assert report.fixed_count >= 1


def _orphan_entry(page_id: str):
    from app.models.domain import WikiIndexEntry

    return WikiIndexEntry(
        page_id=page_id,
        title=f"Órfã {page_id}",
        topic="",
        path=f"pages/{page_id}.md",
    )


# -- broken cross-link -------------------------------------------------------


def test_lint_removes_broken_cross_link(store: WikiStore):
    store.create_page(_page("p1", related_page_ids=["p2", "ghost"]))
    store.create_page(_page("p2"))

    report = store.lint()

    p1 = store.get_page("p1")
    assert p1.related_page_ids == ["p2"]
    broken = [i for i in report.issues if i.kind == "broken_link"]
    assert len(broken) == 1
    assert broken[0].page_id == "p1"
    assert broken[0].auto_fixed is True


def test_lint_collapses_stale_duplicate_cross_ref(store: WikiStore):
    store.create_page(_page("p1", related_page_ids=["p2", "p2"]))
    store.create_page(_page("p2"))

    report = store.lint()

    assert store.get_page("p1").related_page_ids == ["p2"]
    stale = [i for i in report.issues if i.kind == "stale_cross_ref"]
    assert len(stale) == 1
    assert stale[0].page_id == "p1"


# -- healthy wiki: no corrections --------------------------------------------


def test_lint_on_healthy_wiki_reports_no_fixes(store: WikiStore):
    store.create_page(_page("p1", related_page_ids=["p2"]))
    store.create_page(_page("p2", related_page_ids=["p1"]))

    report = store.lint()

    assert report.issues == []
    assert report.fixed_count == 0
    # No LINT entry logged when there is nothing to fix.
    assert not any(
        e.operation == OperationType.LINT for e in store.read_log_entries()
    )


def test_lint_on_empty_wiki_reports_no_fixes(store: WikiStore):
    report = store.lint()
    assert report.issues == []
    assert report.fixed_count == 0


# -- idempotence -------------------------------------------------------------


def test_lint_is_idempotent(store: WikiStore):
    store.create_page(_page("p1", related_page_ids=["p2", "ghost", "p2"]))
    store.create_page(_page("p2"))
    # Corrupt the index with an orphan entry too.
    index = store.read_index()
    index.entries.append(_orphan_entry("ghost"))
    store._write_index(index)

    first = store.lint()
    assert first.fixed_count >= 1

    # Second run over the now-healthy wiki must find nothing to correct.
    second = store.lint()
    assert second.issues == []
    assert second.fixed_count == 0


def test_lint_logs_operation_when_it_applies_fixes(store: WikiStore):
    store.create_page(_page("p1", related_page_ids=["ghost"]))

    store.lint()

    lint_entries = [
        e for e in store.read_log_entries() if e.operation == OperationType.LINT
    ]
    assert len(lint_entries) == 1
    assert "p1" in lint_entries[0].affected_page_ids
    assert lint_entries[0].summary


def test_lint_guarantees_one_index_entry_per_page(store: WikiStore):
    store.create_page(_page("p1"))
    store.create_page(_page("p2"))
    # Duplicate an index entry to violate the single-entry invariant.
    index = store.read_index()
    index.entries.append(index.entries[0])
    store._write_index(index)

    store.lint()

    page_ids = [e.page_id for e in store.read_index().entries]
    assert sorted(page_ids) == ["p1", "p2"]
    assert len(page_ids) == len(set(page_ids))
