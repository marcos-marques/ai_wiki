"""Servico_Chat — chat sessions and the 50-message rolling history window.

This module implements the session/history foundation of ``Servico_Chat``
(task 10.1). The full hybrid **Query** flow (length validation, empty-base
check, wiki-primary retrieval with deterministic vector fallback, LLM
generation with citations) is layered on top in later tasks (10.3/10.5/10.8);
the pieces here are structured so those tasks can extend the class without
reworking the persistence and history handling.

Design references (see design.md "Servico_Chat"):
- ``new_session`` creates an empty :class:`ChatSession` (R5.4).
- ``get_history`` returns at most ``MAX_HISTORY_MESSAGES`` (50) messages, in
  chronological order (``created_at`` ascending) (R3.8, R3.9).
- After a successful answer, the question and answer are appended and the
  history is pruned to the 50 most recent (R3.8). ``append_message`` persists a
  message and prunes the session's stored history to that same window, so both
  the *stored* history and the *considered* history are exactly the up-to-50
  most recent messages in the correct order (Property 15).

Only session metadata persistence is needed here, so the class takes an
injected ``session_factory`` (a SQLAlchemy ``sessionmaker`` or any callable
yielding a context-managed session exposing ``add`` / ``query`` / ``delete`` /
``commit``). An optional ``id_generator`` is injected so tests can make
identifiers deterministic; it defaults to random UUID hex.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from dataclasses import dataclass, field
from typing import Literal, Protocol

from sqlalchemy import func

from app.constants import (
    ANSWER_TIMEOUT_SECONDS,
    MAX_HISTORY_MESSAGES,
    MAX_LISTED_SESSIONS,
    MAX_QUESTION_LENGTH,
    MAX_SESSION_TITLE_CHARS,
    MIN_QUESTION_LENGTH,
    REQUEST_TIMEOUT_SECONDS,
)
from app.enums import ChatRole
from app.logging import LoggerLike, get_logger, log_handled_error
from app.models.db import (
    ChatMessageORM,
    ChatSessionORM,
    _utcnow,
    chat_message_from_orm,
    chat_message_to_orm,
    session_summary_from_orm,
)
from app.models.domain import ChatMessage, SessionSummary, SourceReference, WikiPage
from app.stores.vector_store import RetrievedChunk

# User-facing messages for the non-answer chat outcomes handled here. They are
# defined once so the ``ask`` flow (task 10.8) and the REST layer reuse the
# exact wording the design prescribes (design.md "Chat (Servico_Chat)").
INVALID_LENGTH_MESSAGE: str = (
    f"A pergunta deve ter entre {MIN_QUESTION_LENGTH} e {MAX_QUESTION_LENGTH} "
    "caracteres."
)
EMPTY_KB_MESSAGE: str = (
    "A base de conhecimento está vazia. Envie arquivos antes de iniciar o chat."
)
#: The hybrid retrieval found no usable context — the wiki was insufficient and
#: the fallback returned no chunk with score >= 0.7. The LLM is NOT invoked
#: (design.md "Chat" table, R3.7 / Property 12).
NO_RELEVANT_CONTEXT_MESSAGE: str = "Sem informação suficiente na base."
#: The LLM failed or exceeded the 30s answer budget (R3.6, R6.2). The same
#: user-facing wording is used for both ``llm_failure`` and ``timeout`` so the
#: user is simply invited to retry; the distinction is kept in ``status`` (and
#: the logs) only.
LLM_UNAVAILABLE_MESSAGE: str = "Resposta não pôde ser gerada, tente novamente."

#: Provisional title assigned to a session at creation, shown in the
#: conversations sidebar until the first user question derives the real title
#: (R5.9). It is also the sentinel the ``ask`` flow checks to decide whether a
#: session still needs its title derived (i.e. this is effectively the first
#: successful question).
PROVISIONAL_SESSION_TITLE: str = "Nova conversa"

#: Central logger for the chat flow. Handled errors (LLM failure/timeout, and
#: the no-relevant-context outcome) are recorded here with structured context
#: (R6.4); the friendly user-facing messages and returned statuses are
#: unchanged.
_LOGGER = get_logger(__name__)


class QuestionLengthError(ValueError):
    """Raised when a question falls outside the ``1..2000`` length bounds.

    Carries the user-facing ``message`` (the length-limit text) so the ``ask``
    flow (task 10.8) can surface it as a ``ChatResponse`` with
    ``status="invalid_length"`` without re-deriving the wording. Raising (rather
    than returning) keeps the invalid path free of any history mutation: the
    caller aborts before touching persistence, so the history is preserved
    (R3.2).
    """

    def __init__(self, message: str = INVALID_LENGTH_MESSAGE) -> None:
        super().__init__(message)
        self.message = message


class WikiStoreLike(Protocol):
    """Structural type for the wiki collaborator.

    ``is_empty`` is needed for the empty-base check; ``search_pages`` is the
    primary retrieval path (task 10.5). The full ``WikiStore`` (and any
    in-memory fake) satisfies it.
    """

    def is_empty(self) -> bool:  # pragma: no cover - structural typing only
        ...

    def search_pages(  # pragma: no cover - structural typing only
        self, query: str, query_embedding: list[float]
    ) -> list[WikiPage]:
        ...


class VectorStoreLike(Protocol):
    """Structural type for the fallback vector collaborator.

    ``is_empty`` is needed for the empty-base check; ``search`` is the
    deterministic fallback retrieval path (task 10.5). Both the ChromaDB and
    in-memory ``VectorStore`` implementations satisfy it.
    """

    def is_empty(self) -> bool:  # pragma: no cover - structural typing only
        ...

    def search(  # pragma: no cover - structural typing only
        self,
        query_embedding: list[float],
        document_ids: list[str] | None = None,
    ) -> list[RetrievedChunk]:
        ...


class EmbeddingProviderLike(Protocol):
    """Structural type for the embedding collaborator.

    Only ``embed_text`` is needed: to embed the question so it can be matched
    against the wiki index and, on the fallback path, against the stored chunk
    embeddings. Both the real ``EmbeddingProvider`` and the deterministic
    ``FakeEmbeddingProvider`` satisfy it.
    """

    def embed_text(self, text: str) -> list[float]:  # pragma: no cover
        ...


class LlmProviderLike(Protocol):
    """Structural type for the language-model collaborator.

    Only ``generate_answer`` is needed by the chat flow: given the question,
    the retrieved context and the serialized recent history, it returns the
    grounded answer text. Both the real ``LlmProvider`` and the deterministic
    ``FakeLlmProvider`` satisfy it.
    """

    def generate_answer(  # pragma: no cover - structural typing only
        self, question: str, context: str, history: str = ""
    ) -> str:
        ...


#: A callable that runs the answer generation under a time budget. It receives
#: the zero-argument generation thunk and the timeout in seconds, and must
#: return the generated string or raise :class:`AnswerTimeout` if the budget is
#: exceeded (any other exception is treated as an LLM failure). Injecting this
#: keeps the 30s timeout deterministic and testable — mirroring the injected
#: clock used by ``Servico_Ingestao`` — without real sleeps in the tests.
AnswerRunner = Callable[[Callable[[], str], float], str]


class AnswerTimeout(Exception):
    """Raised by an :data:`AnswerRunner` when generation exceeds its budget."""


class SessionFactory(Protocol):
    """Minimal structural type for a SQLAlchemy ``sessionmaker``.

    ``Servico_Chat`` only needs a context-managed session exposing ``add``,
    ``query``, ``delete`` and ``commit``, so tests can supply either a real
    in-memory sqlite session factory or a lightweight fake.
    """

    def __call__(self):  # pragma: no cover - structural typing only
        ...


@dataclass(frozen=True)
class RetrievalResult:
    """Outcome of the hybrid retrieval/decision step (task 10.5).

    This is the structured, observable result of :meth:`Servico_Chat.retrieve_context`
    — the wiki-primary retrieval with its deterministic vector fallback. It is
    deliberately decoupled from answer generation (task 10.8): it only reports
    *what context was recovered and where from*, so the later ``ask`` flow (and
    the Property 12/13 tests) can drive generation and citations off it.

    Fields
    ------
    - ``answered_from`` — the origin of the context: ``"wiki"`` when the wiki
      produced pages, ``"fallback"`` when the vector store produced chunks, or
      ``None`` when neither did (no usable context).
    - ``wiki_pages`` — the wiki pages selected by the primary retrieval; only
      populated when ``answered_from == "wiki"``.
    - ``chunks`` — the fallback chunks; only populated when
      ``answered_from == "fallback"``.
    - ``sufficient`` — ``True`` iff some context was recovered (i.e.
      ``answered_from`` is not ``None``). When ``False`` the ``ask`` flow must
      signal "sem informação suficiente" and **must not** invoke the LLM
      (Property 12).
    - ``fallback_invoked`` — whether the vector fallback was consulted. This
      makes Property 13 directly observable: the fallback is invoked *iff* the
      wiki retrieval was insufficient. When the wiki is sufficient this is
      ``False`` (the fallback was never touched).
    """

    answered_from: Literal["wiki", "fallback"] | None
    wiki_pages: list[WikiPage] = field(default_factory=list)
    chunks: list[RetrievedChunk] = field(default_factory=list)
    sufficient: bool = False
    fallback_invoked: bool = False


ChatStatus = Literal[
    "ok",
    "invalid_length",
    "empty_kb",
    "no_relevant_context",
    "llm_failure",
    "timeout",
]


@dataclass(frozen=True)
class ChatResponse:
    """The outcome of :meth:`Servico_Chat.ask` (design.md "Servico_Chat").

    A single, self-describing result that the REST layer maps to an HTTP
    response. Exactly one of the terminal shapes is produced per call:

    - ``status="ok"`` — the answer was generated. ``answer`` holds the text,
      ``sources`` the citations for the fonts effectively used, and
      ``answered_from`` the origin (``"wiki"`` or ``"fallback"``). ``message``
      is ``None``.
    - Every non-``ok`` status carries a user-facing ``message`` explaining the
      outcome and leaves ``answer`` ``None``, ``sources`` empty and
      ``answered_from`` ``None``:
      ``"invalid_length"`` (question out of the 1..2000 bounds, history
      preserved, no LLM — R3.2); ``"empty_kb"`` (no wiki pages nor chunks, no
      retrieval/LLM — R3.10); ``"no_relevant_context"`` (retrieval found no
      usable context, no LLM — R3.7 / Property 12); ``"llm_failure"`` /
      ``"timeout"`` (the model errored or exceeded the 30s budget, history
      preserved — R3.6 / R6.2).

    Fields
    ------
    - ``answer`` — the generated answer text, or ``None`` for any non-``ok``
      outcome.
    - ``sources`` — the citations (:class:`SourceReference`) matching exactly
      the fonts used as context (Property 11); empty unless ``status="ok"``.
    - ``answered_from`` — the origin of a successful answer, else ``None``.
    - ``status`` — the terminal outcome (see above).
    - ``message`` — the explanatory text for a non-``ok`` outcome, else ``None``.
    """

    answer: str | None
    sources: list[SourceReference]
    answered_from: Literal["wiki", "fallback"] | None
    status: ChatStatus
    message: str | None = None


def _threaded_answer_runner(thunk: Callable[[], str], timeout_seconds: float) -> str:
    """Default :data:`AnswerRunner`: run ``thunk`` under a wall-clock timeout.

    The generation runs on a worker thread and is awaited for at most
    ``timeout_seconds``; exceeding the budget raises :class:`AnswerTimeout`
    (the 30s answer limit, R3.6). Any exception raised by the generation itself
    propagates to the caller, which classifies it as an LLM failure. A
    non-positive budget is treated as no limit (used by tests that drive the
    timeout via an injected runner instead of real time).
    """
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(thunk)
        try:
            return future.result(
                timeout=timeout_seconds if timeout_seconds > 0 else None
            )
        except FutureTimeoutError as exc:
            raise AnswerTimeout(
                f"geração excedeu o limite de {timeout_seconds:g}s"
            ) from exc


class Servico_Chat:
    """Manages chat sessions and their rolling 50-message history window.

    Collaborators are injected for testability:

    - ``session_factory`` — a callable yielding a context-managed metadata
      session (``with session_factory() as session: ...; session.commit()``).
    - ``id_generator`` — optional callable returning fresh identifiers for
      sessions and messages; defaults to random UUID hex.

    Later tasks (10.5/10.8) add the LLM collaborator and the ``ask`` entry
    point; they can accept those as additional (optional) ``__init__``
    arguments without touching the history handling here.
    """

    def __init__(
        self,
        session_factory: SessionFactory,
        id_generator: Callable[[], str] | None = None,
        wiki_store: WikiStoreLike | None = None,
        vector_store: VectorStoreLike | None = None,
        embedding_provider: EmbeddingProviderLike | None = None,
        llm_provider: LlmProviderLike | None = None,
        answer_runner: AnswerRunner | None = None,
        answer_timeout_seconds: float = ANSWER_TIMEOUT_SECONDS,
        request_timeout_seconds: float = REQUEST_TIMEOUT_SECONDS,
        logger: LoggerLike | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._id_generator = id_generator or (lambda: uuid.uuid4().hex)
        # Central logger for handled chat errors (R6.4). Optional so existing
        # call sites/tests are unaffected; defaults to the module logger.
        self._logger = logger or _LOGGER
        # Collaborators for the hybrid Query flow. They are optional so the
        # session/history features (task 10.1) work standalone; the empty-base
        # check, the retrieval step (task 10.5) and the ``ask`` flow (task 10.8)
        # require them.
        self._wiki_store = wiki_store
        self._vector_store = vector_store
        # Needed to embed the question for the wiki match and the fallback
        # search; injected so tests can supply a deterministic fake.
        self._embedding_provider = embedding_provider
        # The language model used to generate the grounded answer (task 10.8).
        self._llm_provider = llm_provider
        # The answer generation runs through an injectable runner so the 30s
        # answer budget is enforced deterministically and testably — mirroring
        # the injected clock of ``Servico_Ingestao``. The default runs the
        # generation on a worker thread with a wall-clock timeout.
        self._answer_runner = answer_runner or _threaded_answer_runner
        self._answer_timeout_seconds = answer_timeout_seconds
        # The total request budget (60s, R6.3) is retained for the REST layer /
        # future request-level enforcement; the answer budget is the inner,
        # generation-specific limit.
        self._request_timeout_seconds = request_timeout_seconds

    # -- sessions -----------------------------------------------------------

    def new_session(self) -> str:
        """Create a new, empty chat session and return its id (R5.4/R5.9).

        A row is written to ``chat_sessions`` with the provisional title
        (:data:`PROVISIONAL_SESSION_TITLE`) so the conversation appears in the
        sidebar immediately, before it has any question (R5.9). ``created_at``
        and ``updated_at`` are both set to now; the first successful answer will
        derive the real title and bump ``updated_at`` (R5.10, see :meth:`ask`).

        The session is identified solely by its id; messages reference it via
        ``session_id`` and are queried separately. The generated id is returned.
        """
        session_id = self._id_generator()
        now = _utcnow()
        with self._session_factory() as session:
            session.add(
                ChatSessionORM(
                    id=session_id,
                    title=PROVISIONAL_SESSION_TITLE,
                    created_at=now,
                    updated_at=now,
                )
            )
            session.commit()
        return session_id

    @staticmethod
    def _derive_title(question: str) -> str:
        """Derive a session title from the first question (R5.9).

        Deterministic — no LLM. Collapses runs of whitespace to single spaces,
        trims the ends and truncates to ``MAX_SESSION_TITLE_CHARS`` (60)
        characters. The result is what the conversations sidebar shows in place
        of the provisional title once the session has its first question.
        """
        normalized = " ".join(question.split())
        return normalized[:MAX_SESSION_TITLE_CHARS]

    def list_sessions(self) -> list[SessionSummary]:
        """List the most recently active persisted sessions (R5.6, R5.7).

        Queries ``chat_sessions`` ordered by ``updated_at`` descending and
        returns at most ``MAX_LISTED_SESSIONS`` (50) :class:`SessionSummary`
        projections — the title (provisional or derived from the first
        question) plus the creation and last-activity timestamps — for the
        conversations sidebar. ``updated_at`` is bumped on every successful
        answer (see :meth:`_touch_session`), so the newest activity comes
        first; ``id`` is a stable tiebreaker for sessions sharing a timestamp.
        An empty base yields an empty list.
        """
        with self._session_factory() as session:
            rows = (
                session.query(ChatSessionORM)
                .order_by(
                    ChatSessionORM.updated_at.desc(),
                    ChatSessionORM.id.desc(),
                )
                .limit(MAX_LISTED_SESSIONS)
                .all()
            )
        return [session_summary_from_orm(row) for row in rows]

    def get_session(self, session_id: str) -> SessionSummary | None:
        """Return the metadata of a persisted session, or ``None`` if absent.

        Fetches the single ``chat_sessions`` row identified by ``session_id``
        and returns its :class:`SessionSummary` projection (title and
        creation/last-activity dates). Missing sessions yield ``None`` rather
        than raising, matching the tolerant style used elsewhere in this
        service (e.g. :meth:`_touch_session`) so callers can distinguish an
        unknown id without handling an exception (R5.6, R5.7).
        """
        with self._session_factory() as session:
            row = (
                session.query(ChatSessionORM)
                .filter(ChatSessionORM.id == session_id)
                .one_or_none()
            )
            if row is None:
                return None
            return session_summary_from_orm(row)

    def delete_session(self, session_id: str) -> bool:
        """Remove a conversa e todas as suas mensagens (irreversível).

        Apaga, numa única transação, todas as mensagens da sessão
        (``chat_messages`` com ``session_id == session_id``) e, em seguida, a
        própria linha da sessão (``chat_sessions`` com ``id == session_id``).
        A operação é definitiva: a conversa deixa de aparecer em
        :meth:`list_sessions` / :meth:`get_session` e seu histórico some de
        :meth:`get_history`; não há como desfazer.

        Segue o estilo tolerante de :meth:`get_session`: retorna ``True`` quando
        havia uma sessão e ela foi removida, e ``False`` quando não existia
        sessão com esse id (apagar as mensagens de uma sessão inexistente é um
        no-op inofensivo). Assim o chamador (a camada REST) distingue "removida"
        de "não encontrada" sem tratar exceções.
        """
        with self._session_factory() as session:
            row = (
                session.query(ChatSessionORM)
                .filter(ChatSessionORM.id == session_id)
                .one_or_none()
            )
            # Remove as mensagens primeiro (no-op se não houver nenhuma) e, se a
            # sessão existir, a própria linha da sessão — tudo na mesma
            # transação, confirmada com um único commit.
            session.query(ChatMessageORM).filter(
                ChatMessageORM.session_id == session_id
            ).delete(synchronize_session=False)
            if row is not None:
                session.delete(row)
            session.commit()
        return row is not None

    # -- query building blocks (reused by ``ask``, task 10.8) ---------------

    @staticmethod
    def validate_question_length(question: str) -> str:
        """Validate the question length and return it unchanged when valid.

        A question is valid iff its length is within
        ``MIN_QUESTION_LENGTH..MAX_QUESTION_LENGTH`` (1..2000) inclusive. This
        is the first, cheap gate the ``ask`` flow runs *before* any expensive
        work (empty-base check, retrieval, LLM). It never touches persistence,
        so an invalid question leaves the stored history unchanged (R3.2).

        Returns the ``question`` as-is on success (so callers can chain it).
        Raises :class:`QuestionLengthError` — carrying the length-limit message
        — when the length is out of bounds. The empty string (length 0) and any
        string longer than 2000 characters are invalid; lengths 1 and 2000 are
        the valid boundaries.
        """
        if MIN_QUESTION_LENGTH <= len(question) <= MAX_QUESTION_LENGTH:
            return question
        raise QuestionLengthError()

    def is_knowledge_base_empty(self) -> bool:
        """Return ``True`` iff the knowledge base has no content at all (R3.10).

        The base is empty when there are **no** wiki pages *and* **no** fallback
        chunks — i.e. ``wiki_store.is_empty()`` and ``vector_store.is_empty()``
        are both true. If either holds content, the base is not empty and the
        hybrid retrieval can proceed.

        Requires both collaborators to have been injected; raises
        :class:`RuntimeError` otherwise, since the check is meaningless without
        them.
        """
        if self._wiki_store is None or self._vector_store is None:
            raise RuntimeError(
                "is_knowledge_base_empty requires both wiki_store and "
                "vector_store collaborators to be provided."
            )
        return self._wiki_store.is_empty() and self._vector_store.is_empty()

    @staticmethod
    def empty_kb_message() -> str:
        """Return the standard message guiding the user to upload files (R3.10)."""
        return EMPTY_KB_MESSAGE

    # -- hybrid retrieval (wiki primary + deterministic fallback) -----------

    def retrieve_context(
        self, question: str, document_ids: list[str] | None = None
    ) -> RetrievalResult:
        """Recover context for ``question`` (wiki primary, vector fallback).

        This is the retrieval/decision step of the hybrid **Query** flow
        (task 10.5, confined to a document scope in task 18.1). It is
        intentionally separate from answer generation (task 10.8): it decides
        *where the answer will come from* and returns the recovered context, but
        never invokes the LLM.

        Escopo_de_Documentos (R3.12/R3.13)
        ----------------------------------
        ``document_ids`` optionally confines retrieval to a set of documents.
        When it is non-empty, only wiki pages whose ``source_document_ids``
        intersect the scope are kept, and the *same* ids are forwarded to
        ``vector_store.search`` so the fallback is confined to the same
        documents. When ``document_ids`` is ``None`` or empty the whole base is
        considered — the behaviour is byte-for-byte identical to the un-scoped
        flow (R3.13).

        Flow (design.md "Servico_Chat")
        --------------------------------
        1. Embed the question once via ``embedding_provider.embed_text`` — this
           embedding feeds both the wiki match signature and, if needed, the
           fallback search.
        2. **Primary (wiki)**: call ``wiki_store.search_pages(question,
           query_embedding)`` and, when a scope is given, drop pages that do not
           intersect it. A non-empty (post-filter) result is *sufficient*:
           return those pages with ``answered_from="wiki"`` and **do not** touch
           the fallback (Property 13 — the fallback is invoked *iff* the wiki is
           insufficient).
        3. **Fallback (vector)**: only when the (filtered) wiki result is empty,
           run ``vector_store.search(query_embedding, document_ids=document_ids)``
           (which already applies the scope, the 0.7 threshold and top-5 cut).
           - Non-empty chunks → ``answered_from="fallback"``, ``sufficient=True``.
           - Empty → ``sufficient=False``, ``answered_from=None``: "sem
             informação suficiente"; the ``ask`` flow must not invoke the LLM
             (Property 12).

        The returned :class:`RetrievalResult` exposes ``fallback_invoked`` and
        ``answered_from`` so tests can assert the fallback selection rule
        directly (Properties 12 and 13) without a spy, and the ``ask`` flow can
        branch on the origin to build the context and citations.

        Requires the ``wiki_store``, ``vector_store`` and ``embedding_provider``
        collaborators; raises :class:`RuntimeError` otherwise, since retrieval
        is meaningless without them. Callers are expected to have already
        validated the question length and confirmed the base is non-empty.
        """
        if (
            self._wiki_store is None
            or self._vector_store is None
            or self._embedding_provider is None
        ):
            raise RuntimeError(
                "retrieve_context requires wiki_store, vector_store and "
                "embedding_provider collaborators to be provided."
            )

        # One embedding of the question, reused by both retrieval paths.
        query_embedding = self._embedding_provider.embed_text(question)

        # Document scope (Escopo_de_Documentos): a non-empty set confines both
        # retrieval paths; None/empty means the whole base (R3.13).
        scope = set(document_ids) if document_ids else None

        # 1. Primary retrieval over the curated wiki pages.
        wiki_pages = self._wiki_store.search_pages(question, query_embedding)
        if scope is not None:
            # Keep only pages derived (at least partly) from a scoped document
            # (R3.12); pages disjoint from the scope are dropped.
            wiki_pages = [
                page
                for page in wiki_pages
                if scope.intersection(page.source_document_ids)
            ]
        if wiki_pages:
            # Sufficient by wiki: the fallback is NOT invoked (Property 13).
            return RetrievalResult(
                answered_from="wiki",
                wiki_pages=list(wiki_pages),
                sufficient=True,
                fallback_invoked=False,
            )

        # 2. Wiki insufficient → deterministic vector fallback (Property 13),
        #    confined to the same scope (None/empty ⇒ whole base, R3.13).
        chunks = self._vector_store.search(query_embedding, document_ids=document_ids)
        if chunks:
            return RetrievalResult(
                answered_from="fallback",
                chunks=list(chunks),
                sufficient=True,
                fallback_invoked=True,
            )

        # 3. Neither wiki nor fallback produced context → insufficient
        #    information; the ``ask`` flow must not invoke the LLM (Property 12).
        return RetrievalResult(
            answered_from=None,
            sufficient=False,
            fallback_invoked=True,
        )

    # -- full hybrid Query flow (task 10.8) ---------------------------------

    def ask(
        self,
        session_id: str,
        question: str,
        document_ids: list[str] | None = None,
    ) -> ChatResponse:
        """Answer ``question`` in ``session_id`` end to end (R3.1-R3.15).

        Orchestrates the complete hybrid **Query** flow, in the order the
        design prescribes (design.md "Servico_Chat"), so the cheap gates run
        before any expensive work and the LLM is only ever invoked when there
        is usable context:

        1. **Length validation** (R3.2). Out-of-bounds questions return
           ``status="invalid_length"`` immediately; persistence is never
           touched, so the stored history is preserved and no answer is
           generated.
        2. **Empty-base check** (R3.10). When there are no wiki pages *and* no
           fallback chunks, return ``status="empty_kb"`` without retrieval or
           LLM, guiding the user to upload files.
        3. **Hybrid retrieval** (R3.1/R3.7 via :meth:`retrieve_context`). Wiki
           is primary; the vector fallback is consulted *iff* the wiki is
           insufficient. When neither yields context the flow returns
           ``status="no_relevant_context"`` and **does not** invoke the LLM
           (Property 12).
        4. **Context assembly** (R3.3/R3.9). The context handed to the LLM is
           the *text* of each recovered item — every wiki page's content on the
           wiki path, or every chunk's text on the fallback path (Property 10)
           — and the up-to-50 most recent messages are serialized as history.
        5. **Generation under the 30s budget** (R3.6/R6.2). The generation runs
           through the injected answer runner; exceeding the budget yields
           ``status="timeout"`` and any other generation error yields
           ``status="llm_failure"``. Both carry the retry message and leave the
           history untouched.
        6. **Citations + persistence** (R3.5/R3.8, Property 11). On success the
           sources are exactly the fonts used as context — one wiki-page
           reference per distinct page, or one chunk reference per *distinct
           document* on the fallback path — the question (USER) and answer
           (ASSISTANT, carrying the sources) are appended, and the history is
           pruned to 50 by :meth:`append_message`.

        Escopo_de_Documentos (R3.12-R3.15)
        ----------------------------------
        ``document_ids`` optionally confines the hybrid retrieval to a set of
        documents. It is forwarded verbatim to :meth:`retrieve_context`, which
        keeps only wiki pages intersecting the scope and confines the vector
        fallback to the same ids. Because the whole ``ask`` flow branches off
        the resulting :class:`RetrievalResult`, the scope is enforced end to
        end for free:

        - The citations (:meth:`_build_sources`) are derived solely from the
          (already scoped) recovered items, so they reference **only** fonts
          effectively used within the scope (R3.15).
        - When the scope produces no usable context (no intersecting wiki page
          and no chunk with score >= 0.7), ``retrieval.sufficient`` is ``False``
          and the flow returns ``status="no_relevant_context"`` **without**
          invoking the LLM — the same insufficiency signal as the un-scoped
          path (R3.14 / Property 12).

        When ``document_ids`` is ``None`` or empty the whole base is considered
        and the behaviour is identical to the un-scoped flow (R3.13).

        Requires the ``wiki_store``, ``vector_store``, ``embedding_provider``
        and ``llm_provider`` collaborators; raises :class:`RuntimeError`
        otherwise.
        """
        if self._llm_provider is None:
            raise RuntimeError(
                "ask requires an llm_provider collaborator to be provided."
            )

        # 1. Length validation — cheapest gate, never touches persistence so an
        #    invalid question leaves the stored history unchanged (R3.2).
        try:
            self.validate_question_length(question)
        except QuestionLengthError as exc:
            return ChatResponse(
                answer=None,
                sources=[],
                answered_from=None,
                status="invalid_length",
                message=exc.message,
            )

        # 2. Empty-base check precedes any retrieval/LLM work (R3.10).
        if self.is_knowledge_base_empty():
            return ChatResponse(
                answer=None,
                sources=[],
                answered_from=None,
                status="empty_kb",
                message=EMPTY_KB_MESSAGE,
            )

        # 3. Hybrid retrieval (wiki primary, deterministic vector fallback),
        #    confined to the Escopo_de_Documentos when provided (R3.12-R3.14).
        #    ``retrieve_context`` applies the scope to both paths, so the
        #    insufficiency signal below is already scope-aware (Property 12).
        retrieval = self.retrieve_context(question, document_ids)
        if not retrieval.sufficient:
            # No usable context anywhere → do NOT invoke the LLM (Property 12).
            log_handled_error(
                self._logger,
                error_type="no_relevant_context",
                message=NO_RELEVANT_CONTEXT_MESSAGE,
                session_id=session_id,
            )
            return ChatResponse(
                answer=None,
                sources=[],
                answered_from=None,
                status="no_relevant_context",
                message=NO_RELEVANT_CONTEXT_MESSAGE,
            )

        # 4. Assemble the context (page/chunk texts) and the recent history.
        context = self._build_context(retrieval)
        history_text = self._serialize_history(session_id)

        # 5. Generate under the 30s answer budget (R3.6). A timeout maps to
        #    ``status="timeout"``; any other error to ``status="llm_failure"``.
        #    Neither touches the stored history.
        try:
            answer = self._answer_runner(
                lambda: self._llm_provider.generate_answer(
                    question, context, history_text
                ),
                self._answer_timeout_seconds,
            )
        except AnswerTimeout as exc:
            # Handled error (R6.4): the LLM exceeded the 30s answer budget. The
            # user still sees only the friendly retry message.
            log_handled_error(
                self._logger,
                error_type="timeout",
                message=str(exc) or LLM_UNAVAILABLE_MESSAGE,
                session_id=session_id,
            )
            return ChatResponse(
                answer=None,
                sources=[],
                answered_from=None,
                status="timeout",
                message=LLM_UNAVAILABLE_MESSAGE,
            )
        except Exception as exc:  # noqa: BLE001 - any generation error → llm_failure
            # Handled error (R6.4): the LLM failed. The technical detail is
            # logged; the user sees only the friendly retry message.
            log_handled_error(
                self._logger,
                error_type="llm_failure",
                message=str(exc) or LLM_UNAVAILABLE_MESSAGE,
                session_id=session_id,
            )
            return ChatResponse(
                answer=None,
                sources=[],
                answered_from=None,
                status="llm_failure",
                message=LLM_UNAVAILABLE_MESSAGE,
            )

        # 6. Citations matching the fonts used, then persist Q + A (pruned to 50).
        sources = self._build_sources(retrieval)
        self._persist_exchange(session_id, question, answer, sources)

        # Session metadata: on the first successful question derive the real
        # title from it; on every successful answer bump ``updated_at`` so the
        # sidebar reorders by most recent activity (R5.9/R5.10). Tolerant of a
        # missing row (sessions created before this behaviour, or ad-hoc ids)
        # so no existing flow breaks.
        self._touch_session(session_id, question)

        return ChatResponse(
            answer=answer,
            sources=sources,
            answered_from=retrieval.answered_from,
            status="ok",
            message=None,
        )

    # -- ``ask`` helpers ----------------------------------------------------

    @staticmethod
    def _build_context(retrieval: RetrievalResult) -> str:
        """Assemble the LLM context from the recovered items (Property 10).

        The context is the concatenated *text* of each recovered item — every
        wiki page's ``content`` on the wiki path, or every chunk's ``text`` on
        the fallback path — so it provably contains the text of each retrieved
        item (R3.3, Property 10). Items are separated by a blank line to keep
        the prompt readable.
        """
        if retrieval.answered_from == "wiki":
            texts = [page.content for page in retrieval.wiki_pages]
        else:
            texts = [item.chunk.text for item in retrieval.chunks]
        return "\n\n".join(texts)

    def _serialize_history(self, session_id: str) -> str:
        """Serialize the up-to-50 most recent messages as prompt history (R3.9).

        Reuses :meth:`get_history` (which already returns the 50-message window
        in chronological order) and renders each message as ``role: content``.
        Returns an empty string when the session has no history yet.
        """
        history = self.get_history(session_id)
        if not history:
            return ""
        return "\n".join(f"{message.role.value}: {message.content}" for message in history)

    @staticmethod
    def _build_sources(retrieval: RetrievalResult) -> list[SourceReference]:
        """Build the citations for the fonts effectively used (Property 11).

        - Wiki path: one :class:`SourceReference` of kind ``wiki_page`` per
          *distinct* page (``page_id``/``page_title``), preserving retrieval
          order.
        - Fallback path: one reference of kind ``chunk`` per *distinct document*
          among the recovered chunks (``document_id``/``document_name``),
          preserving first-seen order — several chunks from the same document
          collapse to a single citation.
        """
        sources: list[SourceReference] = []
        if retrieval.answered_from == "wiki":
            seen_pages: set[str] = set()
            for page in retrieval.wiki_pages:
                if page.id in seen_pages:
                    continue
                seen_pages.add(page.id)
                sources.append(
                    SourceReference.for_wiki_page(page.id, page.title)
                )
        else:
            seen_docs: set[str] = set()
            for item in retrieval.chunks:
                document_id = item.chunk.document_id
                if document_id in seen_docs:
                    continue
                seen_docs.add(document_id)
                sources.append(
                    SourceReference.for_chunk(
                        document_id, item.chunk.document_name
                    )
                )
        return sources

    def _persist_exchange(
        self,
        session_id: str,
        question: str,
        answer: str,
        sources: list[SourceReference],
    ) -> None:
        """Append the question (USER) then the answer (ASSISTANT) (R3.8).

        The two messages are appended in order via :meth:`append_message`,
        which prunes the session to the 50 most recent on each write. The
        answer carries the citations; the question, being a user message, never
        does. Fresh identifiers come from the injected ``id_generator``.
        """
        user_message = ChatMessage(
            id=self._id_generator(),
            session_id=session_id,
            role=ChatRole.USER,
            content=question,
        )
        self.append_message(user_message)

        assistant_message = ChatMessage(
            id=self._id_generator(),
            session_id=session_id,
            role=ChatRole.ASSISTANT,
            content=answer,
            sources=sources,
        )
        self.append_message(assistant_message)

    def _touch_session(self, session_id: str, question: str) -> None:
        """Derive the title on the first question and bump ``updated_at`` (R5.9/R5.10).

        Called after a successful answer was persisted. Within a single
        transaction it loads the ``chat_sessions`` row and, if the title is
        still the provisional sentinel (:data:`PROVISIONAL_SESSION_TITLE`),
        replaces it with :meth:`_derive_title` of ``question`` — so the derived
        title is set exactly on the first successful question. ``updated_at`` is
        always advanced to now so the sidebar can order by most recent activity.

        Tolerant by design: if the session row does not exist (e.g. an ask on an
        ad-hoc id, or a session created before this behaviour), it skips the
        update rather than creating a row or raising, preserving backward
        compatibility with callers that never went through :meth:`new_session`.
        """
        with self._session_factory() as session:
            row = (
                session.query(ChatSessionORM)
                .filter(ChatSessionORM.id == session_id)
                .one_or_none()
            )
            if row is None:
                return
            if row.title == PROVISIONAL_SESSION_TITLE:
                row.title = self._derive_title(question)
            row.updated_at = _utcnow()
            session.commit()

    # -- history ------------------------------------------------------------

    def append_message(self, message: ChatMessage) -> ChatMessage:
        """Persist ``message`` and prune the session to the 50 most recent.

        The message is written to ``chat_messages`` with a per-session
        monotonic ``seq`` (``max(seq)+1`` for the session, computed in the same
        transaction) so history ordering follows strict insertion order,
        independent of ``created_at``/``id`` collisions. Afterwards the
        session's stored history is trimmed so that at most
        ``MAX_HISTORY_MESSAGES`` rows remain, keeping the most recent ones (by
        ``seq``). Pruning on write guarantees the *stored* history is never
        larger than the window (Property 15). Returns the message as stored.
        """
        with self._session_factory() as session:
            row = chat_message_to_orm(message)
            # Assign a per-session monotonic sequence number so history is
            # ordered by insertion order regardless of timestamp/id collisions.
            current_max = (
                session.query(func.max(ChatMessageORM.seq))
                .filter(ChatMessageORM.session_id == message.session_id)
                .scalar()
            )
            row.seq = (current_max or 0) + 1
            session.add(row)
            session.commit()
            self._prune_locked(session, message.session_id)
            session.commit()
        return message

    def get_history(self, session_id: str) -> list[ChatMessage]:
        """Return up to the 50 most recent messages in chronological order.

        Messages are ordered by the per-session monotonic ``seq`` — strict
        insertion order — so the USER/ASSISTANT pair of each exchange is always
        returned in the order it was written, even when their ``created_at``
        timestamps collide. If more than ``MAX_HISTORY_MESSAGES`` messages are
        stored for the session, only the most recent window is returned, in the
        correct chronological order (R3.8, R3.9, Property 15).
        """
        with self._session_factory() as session:
            rows = (
                session.query(ChatMessageORM)
                .filter(ChatMessageORM.session_id == session_id)
                .order_by(ChatMessageORM.seq.desc())
                .limit(MAX_HISTORY_MESSAGES)
                .all()
            )
        # Rows come newest-first (so LIMIT keeps the most recent); reverse to
        # present them oldest-first (chronological order).
        rows.reverse()
        return [chat_message_from_orm(row) for row in rows]

    # -- internals ----------------------------------------------------------

    @staticmethod
    def _prune_locked(session, session_id: str) -> None:
        """Delete all but the ``MAX_HISTORY_MESSAGES`` most recent rows.

        Runs within an open ``session``; the caller commits. Rows to keep are
        the most recent by ``seq`` (strict insertion order); everything older is
        removed so the stored history stays within the window.
        """
        keep_ids = [
            row.id
            for row in (
                session.query(ChatMessageORM.id)
                .filter(ChatMessageORM.session_id == session_id)
                .order_by(ChatMessageORM.seq.desc())
                .limit(MAX_HISTORY_MESSAGES)
                .all()
            )
        ]
        (
            session.query(ChatMessageORM)
            .filter(
                ChatMessageORM.session_id == session_id,
                ChatMessageORM.id.notin_(keep_ids),
            )
            .delete(synchronize_session=False)
        )


__all__ = [
    "Servico_Chat",
    "RetrievalResult",
    "ChatResponse",
    "ChatStatus",
    "AnswerRunner",
    "AnswerTimeout",
    "QuestionLengthError",
    "INVALID_LENGTH_MESSAGE",
    "EMPTY_KB_MESSAGE",
    "NO_RELEVANT_CONTEXT_MESSAGE",
    "LLM_UNAVAILABLE_MESSAGE",
    "PROVISIONAL_SESSION_TITLE",
]
