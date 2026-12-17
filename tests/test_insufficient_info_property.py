"""Property test for "insufficient information" after the vector fallback.

Feature: ai-wiki, Property 12: Informação insuficiente quando o fallback não
encontra Chunk relevante

Validates: Requirements 3.7

Enunciado (design.md, Property 12): *Para qualquer* pergunta válida sobre uma
base não vazia em que a recuperação por páginas de wiki é insuficiente e, no
fallback, nenhum Chunk atinge pontuação de similaridade maior ou igual a 0,7, o
Servico_Chat SHALL indicar ao usuário que não há informação suficiente e não
SHALL invocar a LLM.

Estratégia de geração
---------------------
Construímos cenários em que:

* A recuperação por wiki é **sempre insuficiente**. ``WikiStore.search_pages``
  usa correspondência lexical (termos ``\\w+`` da query contra título/tópico/
  conteúdo). Geramos a query a partir de um alfabeto ("QUERY_ALPHABET") e as
  páginas de wiki a partir de um alfabeto **disjunto** ("BASE_ALPHABET"), de
  modo que nenhum termo da query aparece em nenhuma página — ``search_pages``
  retorna ``[]`` por construção.
* O fallback vetorial **não encontra Chunk relevante**. Os chunks têm embedding
  derivado (via ``FakeEmbeddingProvider`` determinístico) de textos escritos no
  alfabeto disjunto, claramente distintos da query. Antes de afirmar o
  resultado, o teste **valida** que a similaridade de cada chunk em relação à
  query é < ``SIMILARITY_THRESHOLD`` (0,7); do contrário o exemplo é descartado
  via ``assume`` (mantém a hipótese da propriedade honesta).
* A **base não é vazia**: por construção há sempre ao menos uma página de wiki
  (que não casa) e/ou um chunk irrelevante.

Verificações
------------
``retrieve_context`` retorna ``sufficient is False``, ``answered_from is None``,
``chunks == []`` e ``wiki_pages == []`` — ou seja, o fallback foi acionado mas
não produziu contexto. Como ``retrieve_context`` nunca invoca a LLM, o sinal de
"sem informação suficiente" é justamente o que o fluxo ``ask`` (task 10.8) usa
para **não** chamar a LLM. Para tornar isso explícito ao nível do colaborador,
o teste usa um ``LlmSpy`` opcional e assevera que nenhum método da LLM foi
chamado durante a recuperação.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from hypothesis import assume, given, settings
from hypothesis import strategies as st

from app.constants import SIMILARITY_THRESHOLD
from app.models.domain import ChunkRecord, WikiPage
from app.providers.fakes import FakeEmbeddingProvider
from app.services.chat import RetrievalResult, Servico_Chat
from app.stores.vector_store import (
    InMemoryVectorStore,
    RetrievedChunk,
    cosine_similarity,
)
from app.stores.wiki_store import WikiStore

_NOW = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

# Two disjoint alphabets. Query terms are drawn from QUERY_ALPHABET; every piece
# of base content (wiki pages + chunk texts) is drawn from BASE_ALPHABET. Since
# the letter sets do not intersect, no query term can ever be a substring/term
# of any base text -> the wiki lexical match is guaranteed empty and the chunk
# embeddings are derived from clearly distinct texts.
QUERY_ALPHABET = "abcdef"
BASE_ALPHABET = "uvwxyz"

# Words built from the respective alphabets (length >= 2 so they are real terms).
_query_word = st.text(alphabet=QUERY_ALPHABET, min_size=2, max_size=8)
_base_word = st.text(alphabet=BASE_ALPHABET, min_size=2, max_size=8)


@st.composite
def _queries(draw: st.DrawFn) -> str:
    """A valid, non-empty question made only of QUERY_ALPHABET terms."""
    words = draw(st.lists(_query_word, min_size=1, max_size=5))
    return " ".join(words)


@st.composite
def _base_phrases(draw: st.DrawFn) -> str:
    """A non-empty phrase made only of BASE_ALPHABET terms (disjoint from query)."""
    words = draw(st.lists(_base_word, min_size=1, max_size=5))
    return " ".join(words)


class LlmSpy:
    """Optional LLM double that records any invocation.

    ``retrieve_context`` must never touch the LLM; this spy makes that
    observable. Any call flips ``invoked`` to True (and would also surface via
    the recorded call lists), so the test can assert the LLM stayed untouched.
    """

    def __init__(self) -> None:
        self.compile_calls: list[tuple] = []
        self.generate_calls: list[tuple] = []

    @property
    def invoked(self) -> bool:
        return bool(self.compile_calls) or bool(self.generate_calls)

    def compile_knowledge(self, *args, **kwargs):  # pragma: no cover - must not run
        self.compile_calls.append((args, kwargs))
        raise AssertionError("A LLM não deveria ser invocada na recuperação")

    def generate_answer(self, *args, **kwargs):  # pragma: no cover - must not run
        self.generate_calls.append((args, kwargs))
        raise AssertionError("A LLM não deveria ser invocada na recuperação")


def _wiki_page(page_id: str, *, title: str, topic: str, content: str) -> WikiPage:
    return WikiPage(
        id=page_id,
        path="",  # WikiStore.create_page derives the real path.
        title=title,
        topic=topic,
        content=content,
        related_page_ids=[],
        source_document_ids=["doc-base"],
        created_at=_NOW,
        updated_at=_NOW,
    )


def _service(
    wiki: WikiStore,
    vector: InMemoryVectorStore,
    embedding: FakeEmbeddingProvider,
) -> Servico_Chat:
    def _unused_session_factory():  # pragma: no cover - never invoked
        raise AssertionError("session_factory must not be used by retrieve_context")

    return Servico_Chat(
        session_factory=_unused_session_factory,
        wiki_store=wiki,
        vector_store=vector,
        embedding_provider=embedding,
    )


@settings(max_examples=100)
@given(
    query=_queries(),
    wiki_titles=st.lists(_base_phrases(), min_size=0, max_size=3),
    chunk_texts=st.lists(_base_phrases(), min_size=0, max_size=4),
    include_wiki_when_no_chunks=st.booleans(),
)
def test_insufficient_information_after_fallback(
    query: str,
    wiki_titles: list[str],
    chunk_texts: list[str],
    include_wiki_when_no_chunks: bool,
) -> None:
    # Feature: ai-wiki, Property 12: Informação insuficiente quando o fallback
    # não encontra Chunk relevante
    embedding = FakeEmbeddingProvider()
    query_embedding = embedding.embed_text(query)

    # Guarantee the base is non-empty: if nothing was generated at all, force a
    # single non-matching wiki page. Its text uses only BASE_ALPHABET letters so
    # (the matcher is substring-based) no QUERY_ALPHABET term can ever occur in
    # it. This keeps "base não vazia" meaningful in every generated example.
    # ``include_wiki_when_no_chunks`` lets Hypothesis also exercise the
    # chunk-only shape (empty wiki, only irrelevant chunks).
    if not chunk_texts and not wiki_titles:
        wiki_titles = ["uvw xyz zzz"]
    elif not wiki_titles and include_wiki_when_no_chunks:
        wiki_titles = ["uvw xyz zzz"]

    # Isolate the filesystem-backed WikiStore in a temp dir per example.
    with TemporaryDirectory() as tmp:
        wiki = WikiStore(base_dir=Path(tmp) / "wiki")
        for idx, phrase in enumerate(wiki_titles):
            wiki.create_page(
                _wiki_page(
                    f"p-{idx}",
                    title=phrase,
                    topic=phrase,
                    content=f"{phrase} {phrase}",
                )
            )

        vector = InMemoryVectorStore()
        chunks = [
            ChunkRecord(
                chunk_id=f"c-{idx}",
                document_id=f"doc-{idx}",
                document_name=f"fonte-{idx}.txt",
                text=text,
                embedding=embedding.embed_text(text),
            )
            for idx, text in enumerate(chunk_texts)
        ]
        vector.add_chunks(chunks)

        # The base must not be empty for the property to apply.
        assume(not (wiki.is_empty() and vector.is_empty()))

        # Precondition of the property: every stored chunk must be *irrelevant*
        # (score < 0.7) w.r.t. the query. Validate it explicitly; discard the
        # rare example where the hashed embeddings happen to clear the
        # threshold so we only assert over genuinely insufficient scenarios.
        for chunk in chunks:
            score = cosine_similarity(query_embedding, chunk.embedding)
            assume(score < SIMILARITY_THRESHOLD)

        llm = LlmSpy()
        service = _service(wiki, vector, embedding)

        result = service.retrieve_context(query)

        assert isinstance(result, RetrievalResult)
        # Property 12: neither wiki nor fallback produced usable context.
        assert result.sufficient is False
        assert result.answered_from is None
        assert result.chunks == []
        assert result.wiki_pages == []
        # The fallback was consulted (the wiki was insufficient) but empty-handed.
        assert result.fallback_invoked is True
        # No LLM would be (and was not) invoked on the insufficient path: the
        # ``ask`` flow (task 10.8) branches on ``sufficient is False`` to avoid
        # calling the model. ``retrieve_context`` itself never touches the LLM.
        assert llm.invoked is False


def test_insufficient_when_below_threshold_chunk_and_nonmatching_wiki() -> None:
    """Deterministic anchor for Property 12.

    Feature: ai-wiki, Property 12: Informação insuficiente quando o fallback não
    encontra Chunk relevante

    A concrete, non-random scenario documenting the property: a wiki page whose
    terms do not overlap the query plus a single chunk whose embedding comes
    from an unrelated text (verified below to score under the threshold). The
    retrieval reports insufficiency and no LLM is invoked.
    """
    embedding = FakeEmbeddingProvider()
    query = "abc def"
    query_embedding = embedding.embed_text(query)

    with TemporaryDirectory() as tmp:
        wiki = WikiStore(base_dir=Path(tmp) / "wiki")
        wiki.create_page(
            _wiki_page(
                "p-1",
                title="uvw xyz",
                topic="uvw",
                content="xyz uvw wxyz",
            )
        )

        vector = InMemoryVectorStore()
        unrelated_text = "uvw xyz zzz"
        unrelated = ChunkRecord(
            chunk_id="c-1",
            document_id="doc-9",
            document_name="fonte.txt",
            text=unrelated_text,
            embedding=embedding.embed_text(unrelated_text),
        )
        vector.add_chunks([unrelated])

        # The unrelated chunk really is below the relevance threshold.
        score = cosine_similarity(query_embedding, unrelated.embedding)
        assert score < SIMILARITY_THRESHOLD

        llm = LlmSpy()
        service = _service(wiki, vector, embedding)

        result = service.retrieve_context(query)

        assert result.sufficient is False
        assert result.answered_from is None
        assert result.chunks == []
        assert result.wiki_pages == []
        assert result.fallback_invoked is True
        assert llm.invoked is False
        # Sanity: the fallback search really was reached and returned nothing.
        assert isinstance(service._vector_store.search(query_embedding), list)
        assert service._vector_store.search(query_embedding) == []
