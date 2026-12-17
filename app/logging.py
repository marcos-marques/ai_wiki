"""Central error logging for the IA Wiki backend (R6.4).

The design's *Logging transversal* section (design.md "Error Handling")
requires that **every handled error** across the upload, ingestion and chat
flows be recorded with **structured context** — the identifier of the affected
document or chat session, the error *type*, and a message — by a *central
logger*. User-facing messages stay friendly; the technical detail lives only in
the logs.

This module is that central logger. It is a thin, dependency-free wrapper over
the standard :mod:`logging` module so it stays trivially injectable and
observable in tests (via ``caplog`` or a fake logger):

- :func:`get_logger` returns a namespaced :class:`logging.Logger` under the
  ``ai_wiki`` root. Services take an optional logger collaborator that defaults
  to their module logger, so existing call sites and tests are unaffected.
- :func:`log_handled_error` emits a single ``ERROR`` record carrying the
  structured context. The document/session id, the error type and the message
  are attached as ``extra`` fields (so structured-logging handlers can pick
  them up) *and* folded into the human-readable message (so plain handlers and
  ``caplog`` still surface them).

Nothing here changes any externally observable behaviour of the services: it
only records context. The friendly messages returned to the user and the
statuses/results the services produce are untouched.
"""

from __future__ import annotations

import logging
from typing import Any, Protocol

#: Root logger namespace for the whole backend. Every logger produced by
#: :func:`get_logger` lives under this prefix, so an application can configure
#: handlers/levels for ``ai_wiki`` once and capture everything.
ROOT_LOGGER_NAME = "ai_wiki"

#: The single ``extra`` key under which the structured context is attached to
#: each log record. Using one namespaced key (rather than spreading the fields
#: at the top level of ``extra``) keeps :func:`log_handled_error` robust against
#: collisions with reserved :class:`logging.LogRecord` attribute names such as
#: ``filename`` or ``module``.
CONTEXT_FIELD = "ai_wiki_context"


class LoggerLike(Protocol):
    """Structural type for the logger collaborator the services accept.

    Only :meth:`error` is required by :func:`log_handled_error`. Both a real
    :class:`logging.Logger` and a lightweight fake used in tests satisfy it,
    which keeps the central logger fully injectable and observable.
    """

    def error(  # pragma: no cover - structural typing only
        self, msg: str, *args: Any, **kwargs: Any
    ) -> None:
        ...


def get_logger(name: str | None = None) -> logging.Logger:
    """Return a namespaced logger under the ``ai_wiki`` root.

    ``name`` is typically ``__name__`` of the calling module; it is appended to
    the :data:`ROOT_LOGGER_NAME` prefix (unless it already starts with it) so
    every backend logger shares a single configurable ancestor. Called with no
    argument it returns the root ``ai_wiki`` logger.

    The returned object is an ordinary :class:`logging.Logger`; this module
    intentionally installs no handlers and sets no level, leaving log
    configuration to the application (and letting ``caplog`` capture records in
    tests).
    """
    if not name:
        return logging.getLogger(ROOT_LOGGER_NAME)
    if name == ROOT_LOGGER_NAME or name.startswith(ROOT_LOGGER_NAME + "."):
        return logging.getLogger(name)
    return logging.getLogger(f"{ROOT_LOGGER_NAME}.{name}")


def log_handled_error(
    logger: LoggerLike,
    *,
    error_type: str,
    message: str,
    document_id: str | None = None,
    session_id: str | None = None,
    **context: Any,
) -> None:
    """Record a single handled error with structured context (R6.4).

    Emits one ``ERROR``-level record on ``logger`` describing an error the
    system *handled gracefully* (a validation/storage rejection on upload, an
    ingestion failure reason, an LLM failure/timeout on chat). The structured
    context is attached in two complementary ways so it is available regardless
    of how logging is configured:

    - as a structured ``extra`` mapping under the single :data:`CONTEXT_FIELD`
      key (``record.ai_wiki_context``) carrying ``error_type``,
      ``document_id``, ``session_id`` and any additional ``**context`` keyword
      (e.g. ``filename``, ``status``) — for structured-logging handlers; and
    - folded into the human-readable log message, so plain handlers and the
      pytest ``caplog`` fixture still surface the id, type and message.

    Parameters
    ----------
    logger:
        The logger collaborator to emit on (a module logger from
        :func:`get_logger` by default, or a fake in tests).
    error_type:
        A short, stable classifier for the error (e.g. ``"storage_failure"``,
        an ingestion ``REASON_*`` string, or a chat status like
        ``"llm_failure"``).
    message:
        The technical detail. This is the *log* message, not necessarily the
        friendly text shown to the user.
    document_id / session_id:
        The affected document or chat session identifier, when applicable.
    **context:
        Any further structured fields to record (kept out of the friendly
        user-facing path).

    This function never raises on account of logging and returns ``None``; it
    only records context and has no effect on the caller's control flow.
    """
    parts = [f"handled error [{error_type}]"]
    if document_id is not None:
        parts.append(f"document_id={document_id}")
    if session_id is not None:
        parts.append(f"session_id={session_id}")
    parts.append(f"message={message}")

    structured: dict[str, Any] = {
        "error_type": error_type,
        "document_id": document_id,
        "session_id": session_id,
    }
    structured.update(context)

    # The structured fields are attached under a single namespaced ``extra``
    # key. ``logging.Logger`` rejects ``extra`` keys that clash with reserved
    # :class:`logging.LogRecord` attributes (e.g. ``filename``, ``module``,
    # ``name``); nesting everything under one safe key avoids that collision
    # while keeping the whole context available to structured handlers as
    # ``record.ai_wiki_context``.
    logger.error(" ".join(parts), extra={CONTEXT_FIELD: structured})


__all__ = [
    "ROOT_LOGGER_NAME",
    "CONTEXT_FIELD",
    "LoggerLike",
    "get_logger",
    "log_handled_error",
]
