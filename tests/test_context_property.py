"""Property-based test for the context handed to the LLM (task 10.9).

Feature: ai-wiki, Property 10: Contexto fornecido à LLM contém os Chunks
recuperados.

Design reference: design.md "Property 10" — *para qualquer* conjunto de Chunks
recuperados, o contexto fornecido à LLM para geração da resposta SHALL conter o
texto de cada Chunk recuperado (Requirements 3.3).

Strategy
--------
The property is exercised on the **fallback** path of ``Servico_Chat.ask``,
where the recovered context is built from the retrieved chunks' texts:

- An arbitrary set of 1..5 chunks is generated with varied texts and
  document ids. Each chunk's embedding is the embedding of the query
  (``FakeEmbeddingProvider.embed_text(query)``), so every chunk scores 1.0
  against the query — comfortably above the 0.7 threshold — and, being at most
  ``TOP_K`` (5) chunks, **all** of them are retrieved.
- The wiki is forced to be *insufficient* (its single page shares no lexical
  term with the query) while the base is non-empty (the chunks populate the
  fallback), so ``retrieve_context`` deterministically selects the fallback.
- An :class:`LlmSpy` captures the ``context`` argument passed to
  ``generate_answer``. We first call ``retrieve_context`` to learn exactly
  which chunks were recovered, then assert every recovered chunk's text is a
  substring of the captured context — the property, verified against the chunks
  that were *effectively* retrieved rather than merely generated.

All collaborators are deterministic in-memory doubles isolated in a tmp dir:
a filesystem ``WikiStore``, an ``InMemoryVectorStore`` seeded via
``FakeEmbeddingProvider``, and a SQLite ``:memory:`` metadata store. No real
model, network or ChromaDB.
"""

from __future__ import annotations

from datetime import datetime, timezone
from itertools import count
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from app.constants import MAX_CHUNK_CHARS, TOP_K
from app.models.db import init_db, make_engine, make_session_factory
from app.models.domain import ChunkRecord, WikiPage
from app.providers.fakes import FakeEmbeddingProvider, FakeLlmProvider
from app.services.chat import ChatResponse, Servico_Chat
from app.stores.vector_store import InMemoryVectorStore
from app.stores.wiki_store import WikiStore

_NOW = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

# A query built from tokens that will not appear in the seeded wiki page, so
# the primary (lexical) wiki retrieval is guaranteed insufficient and the
# deterministic vector fallback is selected.
_QUERY = "zzqqxx yyyywww fallbackquery"


# --------------------------------------------------------------------------- #
# Test double: an LLM that records the context handed to it.
# --------------------------------------------------------------------------- #
class LlmSpy(FakeLlmProvider):
    """Deterministic LLM recording every ``(question, context, history)`` call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []

    def generate_answer(self, question: str, context: str, history: str = "") -> str:
        self.calls.append((question, context, history))
        return super().generate_answer(question, context, history)


def _sequential_ids():
    counter = count()
    return lambda: f"id-{next(counter):06d}"


# --------------------------------------------------------------------------- #
# Generators
# --------------------------------------------------------------------------- #
# Chunk texts are non-empty and bounded by MAX_CHUNK_CHARS (the model validator
# enforces ``1 <= len(text) <= MAX_CHUNK_CHARS``). We keep them modest in size
# to keep the property fast while still varying content.
_chunk_texts = st.text(min_size=1, max_size=min(200, MAX_CHUNK_CHARS))
_ids = st.text(
    alphabet=st.characters(min_codepoint=97, max_codepoint=122),
    min_size=1,
    max_size=8,
)


@st.composite
def retrieved_chunk_sets(draw) -> list[ChunkRecord]:
    """A set of 1..TOP_K chunks that all match the query (score 1.0).

    At most ``TOP_K`` (5) chunks are generated so the top-5 cut retains *all*
    of them; each carries the query's embedding, so its cosine score is 1.0 and
    it clears the 0.7 threshold. ``chunk_id`` values are unique so no chunk is
    silently overwritten in the store. Texts and document ids vary freely.
    """
    embedding = FakeEmbeddingProvider()
    query_embedding = embedding.embed_text(_QUERY)

    count_ = draw(st.integers(min_value=1, max_value=TOP_K))
    texts = draw(st.lists(_chunk_texts, min_size=count_, max_size=count_))
    document_ids = draw(st.lists(_ids, min_size=count_, max_size=count_))

    chunks: list[ChunkRecord] = []
    for i in range(count_):
        chunks.append(
            ChunkRecord(
                chunk_id=f"chunk-{i:03d}",
                document_id=f"doc-{document_ids[i]}-{i}",
                document_name=f"fonte-{i}.txt",
                text=texts[i],
                # Same embedding as the query → cosine similarity 1.0.
                embedding=list(query_embedding),
            )
        )
    return chunks


# --------------------------------------------------------------------------- #
# Property 10
# --------------------------------------------------------------------------- #
@given(chunks=retrieved_chunk_sets())
def test_llm_context_contains_every_retrieved_chunk_text(chunks, tmp_path_factory):
    """Feature: ai-wiki, Property 10: Contexto fornecido à LLM contém os Chunks
    recuperados.

    For any set of chunks recovered by the fallback, the context passed to the
    LLM contains the text of each recovered chunk (R3.3).
    """
    # Isolate every generated example in its own tmp dir (Hypothesis reuses the
    # process, so a per-example directory keeps the WikiStore state clean).
    base_dir: Path = tmp_path_factory.mktemp("ctx")

    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    session_factory = make_session_factory(engine)

    embedding = FakeEmbeddingProvider()
    wiki = WikiStore(base_dir=base_dir / "wiki")
    vector = InMemoryVectorStore()
    llm = LlmSpy()

    # Wiki page with tokens disjoint from the query → wiki retrieval is
    # insufficient, so the fallback (populated by the chunks) is selected.
    wiki.create_page(
        WikiPage(
            id="p-unrelated",
            path="",
            title="Bbbbb Ccccc",
            topic="Ddddd",
            content="Eeeee fffff ggggg.",
            related_page_ids=[],
            source_document_ids=["doc-wiki"],
            created_at=_NOW,
            updated_at=_NOW,
        )
    )
    vector.add_chunks(chunks)

    service = Servico_Chat(
        session_factory=session_factory,
        id_generator=_sequential_ids(),
        wiki_store=wiki,
        vector_store=vector,
        embedding_provider=embedding,
        llm_provider=llm,
        # Run the generation inline (no timeout budget) so the spy is invoked
        # synchronously and deterministically.
        answer_runner=lambda thunk, _timeout: thunk(),
    )

    # Learn exactly which chunks were recovered (respecting threshold/top-5),
    # so the property is checked against the *effectively retrieved* chunks.
    retrieval = service.retrieve_context(_QUERY)
    assert retrieval.answered_from == "fallback"
    retrieved_texts = [item.chunk.text for item in retrieval.chunks]
    assert retrieved_texts, "the fallback must recover at least one chunk"

    session_id = service.new_session()
    response = service.ask(session_id, _QUERY)

    # The answer was produced from the fallback and the LLM was invoked once.
    assert isinstance(response, ChatResponse)
    assert response.status == "ok"
    assert response.answered_from == "fallback"
    assert len(llm.calls) == 1

    _, context, _ = llm.calls[0]
    # Property 10: every recovered chunk's text is present in the LLM context.
    for text in retrieved_texts:
        assert text in context
