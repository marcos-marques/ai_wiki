"""Tests for WikiStore.search_pages (primary retrieval, task 6.3).

Covers the deterministic lexical retrieval heuristic (R3.1):

- a query matching a page title/topic returns that page
- a query matching no page returns an empty list (fallback signal)
- multiple matching pages are ordered by descending relevance
  (title match outranks topic match outranks content match)
- matching is case-insensitive
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.models.domain import WikiPage
from app.stores.wiki_store import WikiStore


@pytest.fixture()
def store(tmp_path: Path) -> WikiStore:
    return WikiStore(base_dir=tmp_path / "wiki")


def _page(
    page_id: str,
    *,
    title: str,
    topic: str = "",
    content: str = "",
) -> WikiPage:
    return WikiPage(
        id=page_id,
        path=f"pages/{page_id}.md",
        title=title,
        topic=topic,
        content=content,
        related_page_ids=[],
        source_document_ids=["doc-1"],
    )


# query_embedding is accepted for design fidelity but does not affect ranking
# while no per-page embeddings are stored.
_NO_EMBED: list[float] = []


def test_match_by_title_returns_page(store: WikiStore):
    store.create_page(
        _page("p1", title="Motores de Combustão", content="texto qualquer")
    )

    result = store.search_pages("combustão", _NO_EMBED)

    assert [p.id for p in result] == ["p1"]


def test_match_by_topic_returns_page(store: WikiStore):
    store.create_page(
        _page("p1", title="Página Um", topic="Aerodinâmica", content="corpo")
    )

    result = store.search_pages("aerodinâmica", _NO_EMBED)

    assert [p.id for p in result] == ["p1"]


def test_no_match_returns_empty(store: WikiStore):
    store.create_page(_page("p1", title="Gatos", topic="felinos", content="miau"))

    result = store.search_pages("astrofísica quântica", _NO_EMBED)

    assert result == []


def test_empty_wiki_returns_empty(store: WikiStore):
    assert store.search_pages("qualquer coisa", _NO_EMBED) == []


def test_blank_query_returns_empty(store: WikiStore):
    store.create_page(_page("p1", title="Gatos"))

    assert store.search_pages("   ", _NO_EMBED) == []
    assert store.search_pages("!!! ??? ...", _NO_EMBED) == []


def test_ordering_by_relevance_title_beats_topic_beats_content(store: WikiStore):
    # All three pages contain the term "python" but in different fields, so the
    # weighted score must order them title > topic > content.
    store.create_page(_page("in_content", title="Cobras", content="a linguagem python"))
    store.create_page(_page("in_topic", title="Linguagens", topic="python"))
    store.create_page(_page("in_title", title="Python para todos"))

    result = store.search_pages("python", _NO_EMBED)

    assert [p.id for p in result] == ["in_title", "in_topic", "in_content"]


def test_ordering_accumulates_multiple_terms(store: WikiStore):
    # "few" matches only the title (weight 3). "many" matches title + topic +
    # content but scores once at the highest field: title of p_many (3), plus
    # topic of p_many? p_many has both terms in title -> higher total.
    store.create_page(_page("p_two", title="alpha beta", content="corpo"))
    store.create_page(_page("p_one", title="alpha", content="beta aparece aqui"))

    result = store.search_pages("alpha beta", _NO_EMBED)

    # p_two matches both terms in the title (3+3=6); p_one matches alpha in
    # title (3) + beta in content (1) = 4. p_two ranks first.
    assert [p.id for p in result] == ["p_two", "p_one"]


def test_matching_is_case_insensitive(store: WikiStore):
    store.create_page(_page("p1", title="RELATÓRIO Anual", content="Dados"))

    upper = store.search_pages("RELATÓRIO", _NO_EMBED)
    lower = store.search_pages("relatório", _NO_EMBED)
    mixed = store.search_pages("ReLaTóRiO", _NO_EMBED)

    assert [p.id for p in upper] == ["p1"]
    assert [p.id for p in lower] == ["p1"]
    assert [p.id for p in mixed] == ["p1"]


def test_repeated_query_term_does_not_inflate_score(store: WikiStore):
    # A term repeated in the query must not let a content-only match outrank a
    # title match of a different, single-occurrence term.
    store.create_page(_page("title_match", title="orbita", content="nada"))
    store.create_page(_page("content_match", title="outro", content="lua lua lua lua"))

    result = store.search_pages("orbita lua lua lua", _NO_EMBED)

    # title_match: "orbita" in title = 3.0
    # content_match: "lua" (deduped) in content = 1.0
    assert [p.id for p in result] == ["title_match", "content_match"]
