"""Unit tests for Servico_Chat sessions and the 50-message history window.

Covers task 10.1:

- ``new_session`` returns a unique id whose history starts empty (R5.4).
- Appending N (<= 50) messages and reading the history returns them in
  chronological order (``created_at`` ascending) (R3.8).
- With more than ``MAX_HISTORY_MESSAGES`` (50) messages, ``get_history``
  returns exactly the 50 most recent, in the correct order, and the *stored*
  history is pruned to that same window (Property 15).

All persistence uses an in-memory SQLite metadata store, so the tests are
fully deterministic and require no disk, network or ChromaDB.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.constants import MAX_HISTORY_MESSAGES
from app.enums import ChatRole
from app.models.db import (
    ChatMessageORM,
    init_db,
    make_engine,
    make_session_factory,
)
from app.models.domain import ChatMessage
from app.services.chat import Servico_Chat

_BASE_TIME = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture()
def session_factory():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    return make_session_factory(engine)


@pytest.fixture()
def service(session_factory) -> Servico_Chat:
    return Servico_Chat(session_factory=session_factory)


def _message(session_id: str, index: int) -> ChatMessage:
    """Build a message whose ``created_at`` increases with ``index``.

    Distinct, strictly increasing timestamps make the chronological ordering
    unambiguous and let us assert exactly which messages form the window.
    """
    return ChatMessage(
        id=f"{session_id}-m{index:04d}",
        session_id=session_id,
        role=ChatRole.USER if index % 2 == 0 else ChatRole.ASSISTANT,
        content=f"mensagem {index}",
        created_at=_BASE_TIME + timedelta(minutes=index),
    )


# --- new_session ------------------------------------------------------------ #


def test_new_session_creates_unique_ids_with_empty_history(service: Servico_Chat):
    first = service.new_session()
    second = service.new_session()

    assert first != second
    assert service.get_history(first) == []
    assert service.get_history(second) == []


# --- chronological history (<= 50 messages) --------------------------------- #


def test_get_history_returns_messages_in_chronological_order(service: Servico_Chat):
    session_id = service.new_session()
    appended = [_message(session_id, i) for i in range(5)]
    for message in appended:
        service.append_message(message)

    history = service.get_history(session_id)

    assert [m.id for m in history] == [m.id for m in appended]
    assert [m.content for m in history] == [m.content for m in appended]
    # created_at strictly ascending.
    timestamps = [m.created_at for m in history]
    assert timestamps == sorted(timestamps)


def test_history_is_isolated_per_session(service: Servico_Chat):
    session_a = service.new_session()
    session_b = service.new_session()
    service.append_message(_message(session_a, 0))
    service.append_message(_message(session_b, 0))
    service.append_message(_message(session_b, 1))

    assert len(service.get_history(session_a)) == 1
    assert len(service.get_history(session_b)) == 2


# --- 50-message window (> 50 messages) -------------------------------------- #


def test_get_history_returns_only_the_50_most_recent_in_order(service: Servico_Chat):
    session_id = service.new_session()
    total = MAX_HISTORY_MESSAGES + 15  # 65 messages
    for i in range(total):
        service.append_message(_message(session_id, i))

    history = service.get_history(session_id)

    assert len(history) == MAX_HISTORY_MESSAGES
    # The window is the last 50 messages, in chronological order.
    expected_ids = [
        _message(session_id, i).id
        for i in range(total - MAX_HISTORY_MESSAGES, total)
    ]
    assert [m.id for m in history] == expected_ids
    timestamps = [m.created_at for m in history]
    assert timestamps == sorted(timestamps)


def test_stored_history_is_pruned_to_the_window(session_factory):
    """Pruning on write keeps the stored rows within the 50-message window."""
    service = Servico_Chat(session_factory=session_factory)
    session_id = service.new_session()
    total = MAX_HISTORY_MESSAGES + 20  # 70 messages
    for i in range(total):
        service.append_message(_message(session_id, i))

    with session_factory() as session:
        stored = (
            session.query(ChatMessageORM)
            .filter(ChatMessageORM.session_id == session_id)
            .count()
        )
    assert stored == MAX_HISTORY_MESSAGES


def test_get_history_exactly_at_the_window_boundary(service: Servico_Chat):
    session_id = service.new_session()
    for i in range(MAX_HISTORY_MESSAGES):
        service.append_message(_message(session_id, i))

    history = service.get_history(session_id)

    assert len(history) == MAX_HISTORY_MESSAGES
    assert [m.id for m in history] == [
        _message(session_id, i).id for i in range(MAX_HISTORY_MESSAGES)
    ]
