"""Property-based test for the deterministic fallback selection (task 10.6).

Feature: ai-wiki, Property 13: Seleção de fallback.

Design statement (design.md "Property 13: Seleção de fallback"): for any valid
question over a non-empty knowledge base, ``Servico_Chat`` invokes the fallback
vector search (Base_de_Conhecimento) **if and only if** the primary retrieval
over the wiki pages does not produce sufficient content; when the wiki
retrieval is sufficient, the vector fallback is **not** invoked.
(Validates: Requirements 3.1, 3.7)

Strategy
--------
Each generated scenario varies two independent axes:

- ``wiki_matches`` — whether the wiki holds a page relevant to the query. The
  wiki's ``search_pages`` matches lexically on the query's word tokens, so we
  make the match deterministic by choosing the query and the page's
  title/topic/content from two **disjoint** token alphabets:
  * sufficient wiki → the page title is exactly the query (shares every token);
  * insufficient wiki → the page uses only tokens disjoint from the query, so
    ``search_pages`` returns ``[]`` and the fallback must decide.

- ``has_matching_chunk`` — whether the fallback vector store holds a chunk that
  would match the query (embedded with the same ``FakeEmbeddingProvider`` as the
  query, so cosine similarity is 1.0 and the chunk clears the 0.7 threshold).
  This only affects *what* the fallback returns, never *whether* it is invoked.

A :class:`SpyVectorStore` (subclass of ``InMemoryVectorStore``) records every
``search`` call so the invocation decision is observable at the collaborator
boundary. A real filesystem-backed ``WikiStore`` in a per-example temporary
directory (created in the test body, not via a fixture) and the deterministic
``FakeEmbeddingProvider`` complete the setup — no mocks of the logic under test.
"""

from __future__ import annotations

import tempfile
from datetime import datetime, timezone
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from app.models.domain import ChunkRecord, WikiPage
from app.providers.fakes import FakeEmbeddingProvider
from app.services.chat import Servico_Chat
from app.stores.vector_store import InMemoryVectorStore, RetrievedChunk
from app.stores.wiki_store import WikiStore

_NOW = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

# Two disjoint token alphabets. ``search_pages`` tokenizes on word characters
# (``\w+``, case-insensitive), so a query built from QUERY_TOKENS can only match
# a page whose fields also contain QUERY_TOKENS. Building the "no match" page
# exclusively from WIKI_TOKENS guarantees zero token overlap → empty wiki
# result → the fallback is exercised.
_QUERY_TOKENS = ["kubernetes", "observabilidade", "networking", "metricas", "alfa"]
_WIKI_TOKENS = ["zzqqxx", "bbbbb", "ccccc", "ddddd", "wwwww"]


class SpyVectorStore(InMemoryVectorStore):
    """In-memory vector store that records each ``search`` call."""

    def __init__(self) -> None:
        super().__init__()
        self.search_calls: list[list[float]] = []

    def search(self, query_embedding: list[float], document_ids: list[str] | None = None) -> list[RetrievedChunk]:
        self.search_calls.append(list(query_embedding))
        return super().search(query_embedding, document_ids=document_ids)


def _wiki_page(page_id: str, *, title: str, topic: str, content: str) -> WikiPage:
    return WikiPage(
        id=page_id,
        path="",  # WikiStore.create_page derives the real path.
        title=title,
        topic=topic,
        content=content,
        related_page_ids=[],
        source_document_ids=["doc-1"],
        created_at=_NOW,
        updated_at=_NOW,
    )


def _matching_chunk(embedding: FakeEmbeddingProvider, query: str) -> ChunkRecord:
    """A chunk whose embedding equals the query embedding (cosine == 1.0)."""
    return ChunkRecord(
        chunk_id="c-1",
        document_id="doc-9",
        document_name="fonte.txt",
        text=query,
        embedding=embedding.embed_text(query),
    )


# --------------------------------------------------------------------------- #
# Generators
# --------------------------------------------------------------------------- #
# A query is a non-empty sequence of tokens drawn from the query alphabet, so it
# always carries a usable lexical signal.
_queries = st.lists(
    st.sampled_from(_QUERY_TOKENS), min_size=1, max_size=4
).map(lambda tokens: " ".join(tokens))

# The disjoint-alphabet text for the "wiki does not match" page.
_wiki_only_text = st.lists(
    st.sampled_from(_WIKI_TOKENS), min_size=1, max_size=4
).map(lambda tokens: " ".join(tokens))


@given(
    query=_queries,
    wiki_matches=st.booleans(),
    has_matching_chunk=st.booleans(),
    no_match_title=_wiki_only_text,
    no_match_topic=_wiki_only_text,
    no_match_content=_wiki_only_text,
)
def test_fallback_invoked_iff_wiki_insufficient(
    query,
    wiki_matches,
    has_matching_chunk,
    no_match_title,
    no_match_topic,
    no_match_content,
):
    """Feature: ai-wiki, Property 13: Seleção de fallback.

    For a valid question over a non-empty base, the vector fallback is invoked
    if and only if the wiki retrieval is insufficient (produced no pages). When
    the wiki is sufficient, ``answered_from`` is ``"wiki"`` and the fallback's
    ``search`` is never called.
    """
    embedding = FakeEmbeddingProvider()

    # Per-example temporary directory (created in the body, not via a fixture),
    # so each generated scenario gets an isolated filesystem-backed wiki.
    with tempfile.TemporaryDirectory() as tmp:
        wiki = WikiStore(base_dir=Path(tmp) / "wiki")
        vector = SpyVectorStore()

        # -- Arrange the wiki so it matches the query IFF ``wiki_matches``. --
        if wiki_matches:
            # Title is exactly the query → shares every query token → matches.
            wiki.create_page(
                _wiki_page(
                    "p-match",
                    title=query,
                    topic="Topico",
                    content="Conteudo relevante.",
                )
            )
        else:
            # Fields drawn from a token alphabet disjoint from the query's, so
            # no query token appears anywhere → search_pages returns [].
            wiki.create_page(
                _wiki_page(
                    "p-nomatch",
                    title=no_match_title,
                    topic=no_match_topic,
                    content=no_match_content,
                )
            )

        # -- Optionally seed a fallback chunk that would match the query. --
        if has_matching_chunk:
            vector.add_chunks([_matching_chunk(embedding, query)])

        # The base is non-empty in every scenario (there is always a wiki page).
        service = Servico_Chat(
            session_factory=lambda: (_ for _ in ()).throw(
                AssertionError("session_factory must not be used")
            ),
            wiki_store=wiki,
            vector_store=vector,
            embedding_provider=embedding,
        )

        result = service.retrieve_context(query)

        # -- The biconditional (Property 13). --
        wiki_was_sufficient = bool(result.wiki_pages)
        assert wiki_was_sufficient == wiki_matches

        # fallback invoked IFF the wiki was insufficient — observed both on the
        # reported flag and on the spy's recorded calls.
        expected_fallback = not wiki_matches
        assert result.fallback_invoked == expected_fallback
        assert (len(vector.search_calls) == 1) == expected_fallback

        if wiki_matches:
            # Sufficient wiki → answered from wiki, fallback untouched.
            assert result.answered_from == "wiki"
            assert vector.search_calls == []
            assert result.chunks == []
        else:
            # Insufficient wiki → the fallback was consulted exactly once.
            assert result.answered_from == (
                "fallback" if has_matching_chunk else None
            )
