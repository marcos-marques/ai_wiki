"""Property-based test for the 50-message chat history window (task 10.2).

Feature: ai-wiki, Property 15: Janela de histórico das 50 mensagens mais recentes

*Para qualquer* sequência de mensagens anexadas a uma Sessao_de_Chat, o
histórico armazenado SHALL conter no máximo as 50 mensagens mais recentes (na
ordem cronológica correta), e o histórico considerado ao gerar uma resposta de
acompanhamento SHALL ser exatamente essa janela das até 50 mensagens mais
recentes.

**Validates: Requirements 3.8, 3.9**

The test drives ``Servico_Chat`` over an arbitrary-length sequence of appended
messages and asserts the window invariant on the *stored* rows (Requirement 3.8
— pruning to the 50 most recent) and on the history returned by ``get_history``,
which is exactly the window considered when generating a follow-up answer
(Requirement 3.9).

A brand-new in-memory SQLite metadata store is created inside the test body
(never a function-scoped fixture combined with ``@given``), so every generated
example runs against a clean, isolated database.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from hypothesis import given
from hypothesis import strategies as st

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

# Distinct, strictly increasing timestamps make the chronological ordering
# unambiguous and let us pin down exactly which messages form the window.
_BASE_TIME = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def _fresh_session_factory():
    """Create a NEW, isolated in-memory SQLite metadata store.

    Built inside the test body (not a fixture) so each Hypothesis example runs
    against a clean database, avoiding cross-example state leakage.
    """
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    return make_session_factory(engine)


def _message(session_id: str, index: int) -> ChatMessage:
    """Build message ``index`` for ``session_id`` with a unique id and time.

    ``created_at`` increases strictly with ``index`` (one minute apart) and the
    id embeds the index, guaranteeing both unique ids and a well-defined
    chronological order for the assertions.
    """
    return ChatMessage(
        id=f"{session_id}-m{index:04d}",
        session_id=session_id,
        role=ChatRole.USER if index % 2 == 0 else ChatRole.ASSISTANT,
        content=f"mensagem {index}",
        created_at=_BASE_TIME + timedelta(minutes=index),
    )


@given(n=st.integers(min_value=0, max_value=120))
def test_history_window_keeps_the_50_most_recent_in_order(n: int) -> None:
    """For any N appended messages the window holds the up-to-50 most recent.

    Feature: ai-wiki, Property 15: Janela de histórico das 50 mensagens mais recentes
    Validates: Requirements 3.8, 3.9
    """
    session_factory = _fresh_session_factory()
    service = Servico_Chat(session_factory=session_factory)
    session_id = service.new_session()

    # Append an arbitrary-length sequence with strictly increasing created_at.
    appended = [_message(session_id, i) for i in range(n)]
    for message in appended:
        service.append_message(message)

    expected_window_size = min(n, MAX_HISTORY_MESSAGES)
    # The last `expected_window_size` messages appended, in order.
    expected_ids = [m.id for m in appended[n - expected_window_size:]]

    # (a) The considered history (get_history) holds exactly the window size.
    history = service.get_history(session_id)
    assert len(history) == expected_window_size

    # (b) It is exactly the most-recent window: all of them when N <= 50, or the
    #     last 50 appended when N > 50.
    assert [m.id for m in history] == expected_ids

    # (c) In chronological (created_at ascending) order.
    timestamps = [m.created_at for m in history]
    assert timestamps == sorted(timestamps)

    # (3.8) The *stored* history is also pruned to the window: no more than 50
    #       rows persist, and they are exactly the expected most-recent ids.
    with session_factory() as session:
        stored_ids = {
            row.id
            for row in session.query(ChatMessageORM.id)
            .filter(ChatMessageORM.session_id == session_id)
            .all()
        }
    assert len(stored_ids) == expected_window_size
    assert stored_ids == set(expected_ids)
