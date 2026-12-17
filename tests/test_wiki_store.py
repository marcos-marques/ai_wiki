"""Tests for the WikiStore (curated Markdown knowledge core).

Covers the CRUD + index + append-only log foundation (task 6.1):

- create_page / get_page round-trip and index maintenance (R2.2, R7.1)
- update_page content + cross-links, with a single index entry kept in sync
  (R2.3, R7.1)
- append_log preserving all prior entries across multiple appends (R7.3)
- is_empty reflecting page presence (R3.10)
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.enums import OperationType
from app.models.domain import OperationLogEntry, WikiPage
from app.stores.wiki_store import WikiStore, WikiStoreError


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


def _log_entry(entry_id: str, summary: str) -> OperationLogEntry:
    return OperationLogEntry(
        id=entry_id,
        timestamp=datetime.now(timezone.utc),
        operation=OperationType.INGEST,
        document_id="doc-1",
        affected_page_ids=["p1"],
        summary=summary,
    )


# -- layout ------------------------------------------------------------------


def test_layout_seeds_index_and_log(tmp_path: Path):
    base = tmp_path / "wiki"
    WikiStore(base_dir=base)
    assert (base / "pages").is_dir()
    assert (base / "index.md").exists()
    assert (base / "log.md").exists()


# -- create / get ------------------------------------------------------------


def test_create_page_writes_markdown_file(store: WikiStore, tmp_path: Path):
    page = _page("p1")
    store.create_page(page)
    md = (tmp_path / "wiki" / "pages" / "p1.md")
    assert md.exists()
    assert "Conteúdo da página p1" in md.read_text(encoding="utf-8")


def test_create_then_get_round_trips(store: WikiStore):
    page = _page("p1", content="linha A\nlinha B", related_page_ids=["p2"])
    store.create_page(page)

    loaded = store.get_page("p1")
    assert loaded.id == "p1"
    assert loaded.title == "Título p1"
    assert loaded.topic == "tópico"
    assert loaded.content == "linha A\nlinha B"
    assert loaded.related_page_ids == ["p2"]
    assert loaded.source_document_ids == ["doc-1"]


def test_create_duplicate_page_raises(store: WikiStore):
    store.create_page(_page("p1"))
    with pytest.raises(WikiStoreError):
        store.create_page(_page("p1"))


def test_get_missing_page_raises(store: WikiStore):
    with pytest.raises(WikiStoreError):
        store.get_page("nope")


# -- index maintenance (R7.1) ------------------------------------------------


def test_create_page_adds_single_index_entry(store: WikiStore):
    store.create_page(_page("p1"))
    index = store.read_index()
    entries = [e for e in index.entries if e.page_id == "p1"]
    assert len(entries) == 1
    assert entries[0].title == "Título p1"


def test_index_has_exactly_one_entry_per_page(store: WikiStore):
    store.create_page(_page("p1"))
    store.create_page(_page("p2"))
    store.create_page(_page("p3"))

    index = store.read_index()
    page_ids = [e.page_id for e in index.entries]
    assert sorted(page_ids) == ["p1", "p2", "p3"]
    # No duplicates.
    assert len(page_ids) == len(set(page_ids))


def test_update_page_does_not_duplicate_index_entry(store: WikiStore):
    store.create_page(_page("p1", title="Original"))
    store.update_page("p1", content="novo", related_page_ids=[])

    index = store.read_index()
    entries = [e for e in index.entries if e.page_id == "p1"]
    assert len(entries) == 1


# -- update ------------------------------------------------------------------


def test_update_page_changes_content_and_links(store: WikiStore):
    store.create_page(_page("p1", content="antigo", related_page_ids=[]))
    store.update_page("p1", content="atualizado", related_page_ids=["p2", "p3"])

    loaded = store.get_page("p1")
    assert loaded.content == "atualizado"
    assert loaded.related_page_ids == ["p2", "p3"]


def test_update_page_preserves_title_and_sources(store: WikiStore):
    store.create_page(_page("p1", title="Mantido", source_document_ids=["doc-9"]))
    store.update_page("p1", content="x", related_page_ids=[])

    loaded = store.get_page("p1")
    assert loaded.title == "Mantido"
    assert loaded.source_document_ids == ["doc-9"]


def test_update_missing_page_raises(store: WikiStore):
    with pytest.raises(WikiStoreError):
        store.update_page("ghost", content="x", related_page_ids=[])


# -- is_empty (R3.10) --------------------------------------------------------


def test_is_empty_on_fresh_store(store: WikiStore):
    assert store.is_empty() is True


def test_is_empty_false_after_create(store: WikiStore):
    store.create_page(_page("p1"))
    assert store.is_empty() is False


def test_list_page_ids(store: WikiStore):
    store.create_page(_page("p2"))
    store.create_page(_page("p1"))
    assert store.list_page_ids() == ["p1", "p2"]


# -- append-only log (R7.3) --------------------------------------------------


def test_append_log_writes_entry(store: WikiStore):
    store.append_log(_log_entry("e1", "primeira operação"))
    entries = store.read_log_entries()
    assert len(entries) == 1
    assert entries[0].summary == "primeira operação"


def test_append_log_preserves_prior_entries_across_multiple_appends(store: WikiStore):
    store.append_log(_log_entry("e1", "op um"))
    store.append_log(_log_entry("e2", "op dois"))
    store.append_log(_log_entry("e3", "op três"))

    entries = store.read_log_entries()
    # All prior entries preserved, in chronological (append) order.
    assert [e.id for e in entries] == ["e1", "e2", "e3"]
    assert [e.summary for e in entries] == ["op um", "op dois", "op três"]


def test_append_log_never_truncates_file(store: WikiStore, tmp_path: Path):
    log_path = tmp_path / "wiki" / "log.md"

    store.append_log(_log_entry("e1", "primeira"))
    after_first = log_path.read_text(encoding="utf-8")

    store.append_log(_log_entry("e2", "segunda"))
    after_second = log_path.read_text(encoding="utf-8")

    # The file only grows; the earlier content remains a prefix of the later.
    assert after_second.startswith(after_first)
    assert len(after_second) > len(after_first)
    assert "primeira" in after_second


def test_append_log_survives_new_store_instance(tmp_path: Path):
    base = tmp_path / "wiki"
    WikiStore(base_dir=base).append_log(_log_entry("e1", "persistida"))

    # A fresh instance over the same directory must not wipe the log.
    reopened = WikiStore(base_dir=base)
    reopened.append_log(_log_entry("e2", "adicionada"))

    entries = reopened.read_log_entries()
    assert [e.id for e in entries] == ["e1", "e2"]


# -- snapshot / restore (task 6.2, R2.8/R2.10) -------------------------------


def test_snapshot_captures_full_state(store: WikiStore):
    store.create_page(_page("p1", content="original"))
    store.append_log(_log_entry("e1", "antes do snapshot"))

    snap = store.snapshot()
    assert "p1" in snap.pages
    assert "original" in snap.pages["p1"]
    assert "antes do snapshot" in snap.log


def test_restore_removes_pages_created_after_snapshot(store: WikiStore):
    store.create_page(_page("p1", content="antes"))
    snap = store.snapshot()

    # Create a new page after the snapshot.
    store.create_page(_page("p2", content="depois"))
    assert store.page_exists("p2")

    store.restore(snap)

    # The page created after the snapshot is gone; the original remains.
    assert store.page_exists("p1")
    assert not store.page_exists("p2")
    assert store.get_page("p1").content == "antes"


def test_restore_reverts_page_content_and_index(store: WikiStore):
    store.create_page(_page("p1", content="conteúdo original", title="Original"))
    snap = store.snapshot()

    store.update_page("p1", content="conteúdo modificado", related_page_ids=["p9"])
    store.create_page(_page("p2"))

    store.restore(snap)

    reverted = store.get_page("p1")
    assert reverted.content == "conteúdo original"
    assert reverted.related_page_ids == []

    # Index reflects only the snapshot state (single entry for p1, no p2).
    index = store.read_index()
    assert [e.page_id for e in index.entries] == ["p1"]


def test_restore_reverts_log_appends(store: WikiStore):
    store.append_log(_log_entry("e1", "operação preservada"))
    snap = store.snapshot()

    store.append_log(_log_entry("e2", "operação a reverter"))
    assert [e.id for e in store.read_log_entries()] == ["e1", "e2"]

    store.restore(snap)

    entries = store.read_log_entries()
    assert [e.id for e in entries] == ["e1"]
    assert entries[0].summary == "operação preservada"


def test_snapshot_restore_roundtrip_on_empty_store(store: WikiStore):
    snap = store.snapshot()
    store.create_page(_page("p1"))
    store.append_log(_log_entry("e1", "x"))

    store.restore(snap)

    assert store.is_empty() is True
    assert store.read_log_entries() == []
    assert store.read_index().entries == []


# -- remove_document_content (task 6.2, R2.7) --------------------------------


def test_remove_document_deletes_single_source_page(store: WikiStore):
    store.create_page(_page("p1", source_document_ids=["doc-1"]))

    store.remove_document_content("doc-1")

    assert not store.page_exists("p1")
    # Index entry removed as well.
    assert [e.page_id for e in store.read_index().entries] == []


def test_remove_document_updates_multi_source_page(store: WikiStore):
    store.create_page(
        _page("p1", source_document_ids=["doc-1", "doc-2"], content="compartilhado")
    )

    store.remove_document_content("doc-1")

    # Page kept, content preserved, only the removed document dropped.
    assert store.page_exists("p1")
    page = store.get_page("p1")
    assert page.source_document_ids == ["doc-2"]
    assert page.content == "compartilhado"
    # Index still has its single entry.
    assert [e.page_id for e in store.read_index().entries] == ["p1"]


def test_remove_document_preserves_other_documents_pages(store: WikiStore):
    store.create_page(_page("p1", source_document_ids=["doc-1"]))
    store.create_page(_page("p2", source_document_ids=["doc-2"]))
    store.create_page(_page("p3", source_document_ids=["doc-2", "doc-3"]))

    store.remove_document_content("doc-1")

    # Pages derived from other documents are untouched.
    assert not store.page_exists("p1")
    assert store.page_exists("p2")
    assert store.page_exists("p3")
    assert store.get_page("p2").source_document_ids == ["doc-2"]
    assert store.get_page("p3").source_document_ids == ["doc-2", "doc-3"]
    assert sorted(e.page_id for e in store.read_index().entries) == ["p2", "p3"]


def test_remove_document_records_remove_log_entry(store: WikiStore):
    store.create_page(_page("p1", source_document_ids=["doc-1"]))
    store.create_page(_page("p2", source_document_ids=["doc-1", "doc-2"]))

    store.remove_document_content("doc-1")

    log = store.read_log_entries()
    remove_entries = [e for e in log if e.operation == OperationType.REMOVE]
    assert len(remove_entries) == 1
    entry = remove_entries[0]
    assert entry.document_id == "doc-1"
    assert entry.affected_page_ids == ["p1", "p2"]


def test_remove_document_with_no_matching_pages_is_noop(store: WikiStore):
    store.create_page(_page("p1", source_document_ids=["doc-2"]))

    store.remove_document_content("doc-1")

    # Nothing changed and no REMOVE entry was logged.
    assert store.page_exists("p1")
    log = store.read_log_entries()
    assert not any(e.operation == OperationType.REMOVE for e in log)


# -- related_document_ids (documentos diretamente relacionados) --------------


def test_related_documents_resolves_direct_relation(store: WikiStore):
    # doc-1 -> page p1 (cross-links p2) ; p2 derived from doc-2.
    store.create_page(
        _page("p1", source_document_ids=["doc-1"], related_page_ids=["p2"])
    )
    store.create_page(_page("p2", source_document_ids=["doc-2"], related_page_ids=[]))

    assert store.related_document_ids("doc-1") == ["doc-2"]


def test_related_documents_excludes_self(store: WikiStore):
    # p1 (doc-1) cross-links p2, which is also derived from doc-1 → doc-1 is
    # excluded from its own related set.
    store.create_page(
        _page("p1", source_document_ids=["doc-1"], related_page_ids=["p2"])
    )
    store.create_page(
        _page("p2", source_document_ids=["doc-1", "doc-2"], related_page_ids=[])
    )

    assert store.related_document_ids("doc-1") == ["doc-2"]


def test_related_documents_unions_multi_source_pages(store: WikiStore):
    # doc-1 is a source of two pages; their cross-links reach p3 and p4.
    store.create_page(
        _page("p1", source_document_ids=["doc-1"], related_page_ids=["p3"])
    )
    store.create_page(
        _page("p2", source_document_ids=["doc-1", "doc-9"], related_page_ids=["p4"])
    )
    store.create_page(
        _page("p3", source_document_ids=["doc-2", "doc-3"], related_page_ids=[])
    )
    store.create_page(_page("p4", source_document_ids=["doc-4"], related_page_ids=[]))

    # Union across both pages' cross-linked sources, sorted, de-duplicated,
    # self (doc-1, doc-9 are D's own sources but doc-9 is not D) — only doc-1
    # is excluded as the queried document.
    assert store.related_document_ids("doc-1") == ["doc-2", "doc-3", "doc-4"]


def test_related_documents_empty_when_no_relation(store: WikiStore):
    # doc-1's page has no cross-links → no related documents.
    store.create_page(
        _page("p1", source_document_ids=["doc-1"], related_page_ids=[])
    )

    assert store.related_document_ids("doc-1") == []


def test_related_documents_empty_when_document_is_source_of_no_page(store: WikiStore):
    store.create_page(
        _page("p1", source_document_ids=["doc-2"], related_page_ids=[])
    )

    assert store.related_document_ids("doc-1") == []


def test_related_documents_ignores_dangling_cross_links(store: WikiStore):
    # p1 cross-links a page that does not exist → ignored, no error.
    store.create_page(
        _page("p1", source_document_ids=["doc-1"], related_page_ids=["missing"])
    )

    assert store.related_document_ids("doc-1") == []
