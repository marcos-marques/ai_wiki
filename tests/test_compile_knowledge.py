"""Unit tests for Servico_Ingestao.compile_knowledge (task 8.3).

Covers the knowledge-compilation core (R2.1-R2.3):

- a new document/topic creates a wiki page, an index entry and an INGEST log
  entry (CREATE_PAGE);
- a second document about an existing topic updates the page, merges content,
  and adds the new document to ``source_document_ids`` (UPDATE_PAGE);
- ``affected_page_ids`` is correct on both paths;
- a document the LLM turns into nothing usable is a LOG_ONLY no-op.

All tests are deterministic: they use the FakeLlmProvider and a WikiStore over a
temporary directory, so no network or real model is involved.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.enums import CompileAction, DocumentStatus, OperationType
from app.models.domain import Document
from app.providers.fakes import FakeLlmProvider
from app.services.ingestion import CompileResult, Servico_Ingestao, _page_id_for_topic
from app.stores.wiki_store import WikiStore


@pytest.fixture()
def wiki(tmp_path: Path) -> WikiStore:
    return WikiStore(base_dir=tmp_path / "wiki")


@pytest.fixture()
def service(wiki: WikiStore) -> Servico_Ingestao:
    return Servico_Ingestao(llm_provider=FakeLlmProvider(), wiki_store=wiki)


def _document(doc_id: str, name: str = "fonte.txt") -> Document:
    return Document(
        id=doc_id,
        name=name,
        type="txt",
        size_bytes=100,
        uploaded_at=datetime.now(timezone.utc),
        storage_path=f"storage/raw/{doc_id}.txt",
        status=DocumentStatus.EM_PROCESSAMENTO,
    )


# The FakeLlmProvider derives the topic/title from the first non-empty line.
def _text(topic: str, body: str) -> str:
    return f"{topic}\n{body}"


# --------------------------------------------------------------------------- #
# New document → CREATE_PAGE
# --------------------------------------------------------------------------- #
def test_new_document_creates_page_index_and_log(
    service: Servico_Ingestao, wiki: WikiStore
):
    document = _document("doc-1")
    result = service.compile_knowledge(document, _text("Fotossíntese", "corpo A"))

    # Action + affected page.
    assert CompileAction.CREATE_PAGE in result.actions
    expected_id = _page_id_for_topic("Fotossíntese")
    assert result.affected_page_ids == [expected_id]

    # Page persisted with the document as its single source.
    page = wiki.get_page(expected_id)
    assert page.topic == "Fotossíntese"
    assert "corpo A" in page.content
    assert page.source_document_ids == ["doc-1"]

    # Index entry created for the page.
    entry_ids = {entry.page_id for entry in wiki.read_index().entries}
    assert expected_id in entry_ids

    # INGEST log entry appended, referencing the affected page and document.
    log_entries = wiki.read_log_entries()
    ingest_entries = [e for e in log_entries if e.operation == OperationType.INGEST]
    assert len(ingest_entries) == 1
    assert ingest_entries[0].document_id == "doc-1"
    assert ingest_entries[0].affected_page_ids == [expected_id]


def test_compile_result_is_returned(service: Servico_Ingestao):
    result = service.compile_knowledge(_document("doc-1"), _text("Tópico", "corpo"))
    assert isinstance(result, CompileResult)
    assert result.contradictions == []


# --------------------------------------------------------------------------- #
# Existing topic → UPDATE_PAGE + source merge
# --------------------------------------------------------------------------- #
def test_second_document_same_topic_updates_page_and_adds_source(
    service: Servico_Ingestao, wiki: WikiStore
):
    topic = "Mitocôndria"
    page_id = _page_id_for_topic(topic)

    first = service.compile_knowledge(_document("doc-1"), _text(topic, "conteúdo um"))
    assert CompileAction.CREATE_PAGE in first.actions

    second = service.compile_knowledge(_document("doc-2"), _text(topic, "conteúdo dois"))

    # Second run updates the same page.
    assert CompileAction.UPDATE_PAGE in second.actions
    assert CompileAction.CREATE_PAGE not in second.actions
    assert second.affected_page_ids == [page_id]

    page = wiki.get_page(page_id)
    # Content from both documents merged, nothing lost.
    assert "conteúdo um" in page.content
    assert "conteúdo dois" in page.content
    # Both documents recorded as sources (order preserved).
    assert page.source_document_ids == ["doc-1", "doc-2"]

    # Still exactly one index entry for the topic (no duplication).
    entries = [e for e in wiki.read_index().entries if e.page_id == page_id]
    assert len(entries) == 1

    # Two INGEST log entries, one per document.
    ingest = [e for e in wiki.read_log_entries() if e.operation == OperationType.INGEST]
    assert len(ingest) == 2
    assert [e.document_id for e in ingest] == ["doc-1", "doc-2"]


def test_reingesting_same_document_does_not_duplicate_source(
    service: Servico_Ingestao, wiki: WikiStore
):
    topic = "Osmose"
    page_id = _page_id_for_topic(topic)

    service.compile_knowledge(_document("doc-1"), _text(topic, "abc"))
    service.compile_knowledge(_document("doc-1"), _text(topic, "def"))

    page = wiki.get_page(page_id)
    assert page.source_document_ids == ["doc-1"]


# --------------------------------------------------------------------------- #
# Nothing usable → LOG_ONLY
# --------------------------------------------------------------------------- #
def test_empty_compilation_is_log_only_and_writes_no_page(
    service: Servico_Ingestao, wiki: WikiStore
):
    # Whitespace-only text yields no usable topic/content from the fake LLM.
    result = service.compile_knowledge(_document("doc-1"), "   \n  ")

    assert result.actions == [CompileAction.LOG_ONLY]
    assert result.affected_page_ids == []
    assert wiki.is_empty()

    # A log entry is still recorded for traceability.
    ingest = [e for e in wiki.read_log_entries() if e.operation == OperationType.INGEST]
    assert len(ingest) == 1
    assert ingest[0].affected_page_ids == []


# --------------------------------------------------------------------------- #
# Collaborator validation
# --------------------------------------------------------------------------- #
def test_compile_knowledge_requires_llm(wiki: WikiStore):
    service = Servico_Ingestao(llm_provider=None, wiki_store=wiki)
    with pytest.raises(ValueError, match="LlmProvider"):
        service.compile_knowledge(_document("doc-1"), _text("t", "c"))


def test_compile_knowledge_requires_wiki_store():
    service = Servico_Ingestao(llm_provider=FakeLlmProvider(), wiki_store=None)
    with pytest.raises(ValueError, match="WikiStore"):
        service.compile_knowledge(_document("doc-1"), _text("t", "c"))
