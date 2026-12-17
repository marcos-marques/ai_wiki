"""REST endpoints for the hybrid chat surface (task 12.2).

Exposes the chat surface of the design's "Endpoints da API REST":

- ``POST /chat/sessions``                 — create a new session (empty history) (R5.4)
- ``GET  /chat/sessions``                 — list the recent sessions for the sidebar (R5.6, R5.7)
- ``POST /chat/sessions/{id}/messages``   — send a question, get a hybrid answer (R3, R5)
- ``GET  /chat/sessions/{id}/messages``   — retrieve the session history (R3.8, R5.2)

The router wires :class:`Servico_Chat` through FastAPI dependency injection
(``Depends``) so tests can override the service with in-memory / temporary
collaborators via ``app.dependency_overrides`` — mirroring the documents router
(``app/api/documents.py``).

HTTP mapping of ``ChatResponse.status`` (design.md "Fluxo do chat" / "Servico_Chat")
------------------------------------------------------------------------------------
``ask`` returns a single self-describing :class:`ChatResponse`; the REST layer
maps each terminal status to an HTTP outcome. The whole payload is always
returned so the SPA has everything it needs to render (R5.2, R5.5):

- ``ok``                  → ``200``. ``answer`` + serialized ``sources`` +
  ``answered_from`` + ``status``. This is the only status carrying an answer
  and citations (R3.5, R5.5).
- ``invalid_length``      → ``400``. The question is outside the 1..2000 bounds
  (R3.2); a client-side validation error. Body carries the service ``message``.
- ``empty_kb``            → ``409 Conflict``. The knowledge base has no wiki
  pages nor chunks (R3.10): a conflicting precondition — the client must upload
  files first. ``409`` (rather than ``400``) distinguishes "your request is
  fine but the server state can't serve it yet" from a malformed request. The
  ``message`` guides the user to upload files.
- ``no_relevant_context`` → ``200`` with ``answer = null`` + ``message`` +
  ``status``. This is a *valid* "sem informação suficiente na base" answer, not
  a server error: retrieval ran, found nothing relevant, and (per Property 12)
  the LLM was never invoked. The UI renders the message inline like an answer.
- ``llm_failure`` / ``timeout`` → ``200`` with ``answer = null`` + ``message``
  (the friendly "resposta não pôde ser gerada, tente novamente"). The model
  erroring or exceeding its 30s answer budget is a handled, user-recoverable
  outcome that the UI shows inline and invites a retry (R3.6, R6.2); surfacing
  it as ``200`` keeps the client's rendering path uniform with the other
  non-answer statuses and avoids conflating a transient model issue with an
  HTTP transport/server failure. The distinction is preserved in ``status``
  (and in the server logs) for clients that want to react differently.

Request-level 60s budget (R6.3)
-------------------------------
``Servico_Chat`` already enforces the inner 30s answer budget deterministically
via its injected answer runner, and it retains ``request_timeout_seconds`` (60s)
for the total request. Enforcing a *separate*, deterministic 60s wall-clock
limit at this REST layer (e.g. racing ``ask`` against a timer) would introduce
non-deterministic, thread-cancellation behaviour that the service is already
structured to own. Rather than invent an unreliable mechanism here, the total
request budget stays a service-owned concern and this endpoint is the extension
point where a request-level deadline would be applied once the service exposes
a cancellable ``ask``. See ``Servico_Chat.request_timeout_seconds``.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.enums import ChatRole
from app.services.chat import ChatResponse, ChatStatus, Servico_Chat

router = APIRouter(tags=["chat"])


# --------------------------------------------------------------------------- #
# Request / response models
# --------------------------------------------------------------------------- #
class CreateSessionResponse(BaseModel):
    """Result of creating a new chat session (R5.4)."""

    session_id: str


class SessionSummaryResponse(BaseModel):
    """A persisted session projected for the conversations sidebar (R5.6, R5.7).

    Mirrors the domain :class:`SessionSummary`: the id, the title (provisional
    until the first question derives one) and the creation / last-activity
    timestamps used to order the listing by ``updated_at`` descending. As with
    :class:`ChatMessageResponse`, timestamps are typed ``Any`` so the serialized
    datetimes flow to the wire without an extra coercion.
    """

    session_id: str
    title: str
    created_at: Any
    updated_at: Any

    @classmethod
    def from_summary(cls, summary) -> "SessionSummaryResponse":
        """Project a service :class:`SessionSummary` onto the wire shape."""
        return cls(
            session_id=summary.session_id,
            title=summary.title,
            created_at=summary.created_at,
            updated_at=summary.updated_at,
        )


class AskRequest(BaseModel):
    """Body of ``POST /chat/sessions/{id}/messages``.

    Length is validated by ``Servico_Chat.ask`` (1..2000) so the 400 path
    carries the service's exact message (R3.2); the model itself only requires
    the field to be present.

    ``document_ids`` is an optional Escopo_de_Documentos (R3.12, R3.13): when
    present and non-empty the hybrid retrieval is confined to those documents;
    when absent (or empty) the query runs over the whole knowledge base. It
    defaults to ``None`` so existing clients that only send ``question`` keep
    the current whole-base behaviour unchanged.
    """

    question: str
    document_ids: list[str] | None = None


class SourceReferenceResponse(BaseModel):
    """A citation serialized for the UI (R3.5, R5.5).

    Mirrors ``SourceReference.to_dict``: only the fields relevant to ``kind``
    are populated (``wiki_page`` → page fields; ``chunk`` → document fields).
    """

    kind: str
    page_id: str | None = None
    page_title: str | None = None
    document_id: str | None = None
    document_name: str | None = None


class AskResponse(BaseModel):
    """The answer payload for a chat exchange (R5.2, R5.5).

    Returned for every terminal status so the UI can always render:

    - ``status="ok"`` → ``answer`` + ``sources`` + ``answered_from`` set,
      ``message`` null;
    - any non-``ok`` status → ``answer``/``answered_from`` null, ``sources``
      empty and ``message`` set to the explanatory text.
    """

    answer: str | None = None
    sources: list[SourceReferenceResponse] = Field(default_factory=list)
    answered_from: Literal["wiki", "fallback"] | None = None
    status: ChatStatus
    message: str | None = None

    @classmethod
    def from_chat_response(cls, response: ChatResponse) -> "AskResponse":
        """Project a service :class:`ChatResponse` onto the wire shape."""
        return cls(
            answer=response.answer,
            sources=[
                SourceReferenceResponse(**source.to_dict())
                for source in response.sources
            ],
            answered_from=response.answered_from,
            status=response.status,
            message=response.message,
        )


class ChatMessageResponse(BaseModel):
    """A single history message serialized for the UI (R3.8, R5.2).

    Carries the role, content, the message timestamp and — for assistant
    messages — the citations, so the SPA can re-render a past exchange
    identically to a live one (R5.5).
    """

    id: str
    role: ChatRole
    content: str
    sources: list[SourceReferenceResponse] = Field(default_factory=list)
    created_at: Any

    @classmethod
    def from_message(cls, message) -> "ChatMessageResponse":
        return cls(
            id=message.id,
            role=message.role,
            content=message.content,
            sources=[
                SourceReferenceResponse(**source.to_dict())
                for source in message.sources
            ],
            created_at=message.created_at,
        )


# --------------------------------------------------------------------------- #
# Dependency-injection seam
# --------------------------------------------------------------------------- #
# Raises by default: the application factory (or tests) MUST override it with a
# concrete ``Servico_Chat`` via ``app.dependency_overrides`` — same convention
# as the documents router's seams.
def get_chat_service() -> Servico_Chat:  # pragma: no cover - overridden
    raise RuntimeError(
        "Servico_Chat não configurado; sobrescreva get_chat_service "
        "via app.dependency_overrides"
    )


# --------------------------------------------------------------------------- #
# Status → HTTP status-code mapping for ``ask``
# --------------------------------------------------------------------------- #
# ``ok``, ``no_relevant_context``, ``llm_failure`` and ``timeout`` all resolve
# to 200 (the payload's ``status``/``message`` carry the nuance); only
# ``invalid_length`` and ``empty_kb`` map to error codes. See module docstring.
_ERROR_STATUS_CODES: dict[ChatStatus, int] = {
    "invalid_length": status.HTTP_400_BAD_REQUEST,
    "empty_kb": status.HTTP_409_CONFLICT,
}


# --------------------------------------------------------------------------- #
# Endpoints
# --------------------------------------------------------------------------- #
@router.post(
    "/chat/sessions",
    response_model=CreateSessionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_session(
    chat_service: Servico_Chat = Depends(get_chat_service),
) -> CreateSessionResponse:
    """Create a new chat session with empty history and return its id (R5.4)."""
    session_id = chat_service.new_session()
    return CreateSessionResponse(session_id=session_id)


@router.get("/chat/sessions", response_model=list[SessionSummaryResponse])
def list_sessions(
    chat_service: Servico_Chat = Depends(get_chat_service),
) -> list[SessionSummaryResponse]:
    """List the most recently active sessions for the sidebar (R5.6, R5.7).

    Delegates to ``Servico_Chat.list_sessions``, which returns at most 50
    :class:`SessionSummary` projections already ordered by ``updated_at``
    descending (newest activity first), and serializes each as
    ``{session_id, title, created_at, updated_at}``. An empty base yields an
    empty list. This route is declared before the ``/chat/sessions/{id}/...``
    routes and its path has no trailing segment, so ``"sessions"`` can never be
    captured as a ``session_id``.
    """
    summaries = chat_service.list_sessions()
    return [SessionSummaryResponse.from_summary(summary) for summary in summaries]


@router.post("/chat/sessions/{session_id}/messages", response_model=AskResponse)
def send_message(
    session_id: str,
    body: AskRequest,
    chat_service: Servico_Chat = Depends(get_chat_service),
) -> AskResponse:
    """Send a question and return the hybrid wiki+fallback answer (R3, R5).

    Delegates the full hybrid Query flow to ``Servico_Chat.ask`` and maps the
    resulting :class:`ChatResponse` status to HTTP (see module docstring):

    - ``invalid_length`` → ``400`` carrying the service message (R3.2);
    - ``empty_kb`` → ``409`` guiding the user to upload files (R3.10);
    - ``ok`` / ``no_relevant_context`` / ``llm_failure`` / ``timeout`` → ``200``
      with the full payload (answer + sources when ``ok``, else the message so
      the UI renders it inline — R5.2, R5.5).

    The optional ``document_ids`` in the body is the Escopo_de_Documentos
    (R3.12, R3.13): when non-empty the retrieval is confined to those documents,
    and when absent the query runs over the whole base (backward compatible).
    """
    response = chat_service.ask(
        session_id, body.question, document_ids=body.document_ids
    )

    error_code = _ERROR_STATUS_CODES.get(response.status)
    if error_code is not None:
        # 400 / 409 outcomes carry the user-facing message as the detail.
        raise HTTPException(status_code=error_code, detail=response.message)

    return AskResponse.from_chat_response(response)


@router.get(
    "/chat/sessions/{session_id}/messages",
    response_model=list[ChatMessageResponse],
)
def get_history(
    session_id: str,
    chat_service: Servico_Chat = Depends(get_chat_service),
) -> list[ChatMessageResponse]:
    """Return the session history (up to 50 messages, chronological) (R3.8, R5.2).

    Each message carries role, content, timestamp and — for assistant messages
    — the citations, so the UI can re-render the exchange with its sources
    (R5.5). An unknown session simply has no messages yet, so this returns an
    empty list rather than a 404.
    """
    history = chat_service.get_history(session_id)
    return [ChatMessageResponse.from_message(message) for message in history]


@router.delete(
    "/chat/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_session(
    session_id: str,
    chat_service: Servico_Chat = Depends(get_chat_service),
) -> None:
    """Remove uma conversa e todo o seu histórico (operação irreversível).

    Delega a :meth:`Servico_Chat.delete_session`, que apaga a sessão e todas as
    suas mensagens numa única transação. Quando a sessão existia e foi removida,
    responde ``204 No Content`` (sem corpo); quando não há sessão com esse id,
    responde ``404`` com uma mensagem em pt-BR.

    O método (``DELETE``) e o caminho (``/chat/sessions/{session_id}``, sem o
    sufixo ``/messages``) tornam esta rota distinta de
    ``GET /chat/sessions/{session_id}/messages``, então não há conflito de
    roteamento.
    """
    removed = chat_service.delete_session(session_id)
    if not removed:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"conversa {session_id} não encontrada",
        )
    return None


__all__ = [
    "router",
    "get_chat_service",
    "CreateSessionResponse",
    "AskRequest",
    "AskResponse",
    "SourceReferenceResponse",
    "ChatMessageResponse",
    "SessionSummaryResponse",
]
