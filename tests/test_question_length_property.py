"""Property-based test for question-length validation with history preservation.

Feature: ai-wiki, Property 9: Validação de comprimento da pergunta com preservação de histórico

*Para qualquer* pergunta e qualquer estado de histórico de uma Sessao_de_Chat, o
Servico_Chat SHALL processar a pergunta se e somente se seu comprimento estiver
entre 1 e 2000 caracteres; quando o comprimento for inválido, o histórico SHALL
permanecer inalterado e nenhuma resposta SHALL ser gerada.

**Validates: Requirements 3.2**

The property is exercised on two fronts:

- *Biconditional length gate*: ``validate_question_length`` returns the question
  unchanged **iff** ``1 <= len(question) <= 2000``; otherwise it raises
  ``QuestionLengthError``. Question lengths are drawn directly (including 0, 1,
  2000, 2001 and larger) so the boundaries are covered densely.
- *History preservation*: given an arbitrary pre-existing history (0..N appended
  messages), validating an invalid question does **not** alter the persisted
  history (``get_history`` before == after, and the stored row count is
  unchanged).

Persistence uses a fresh in-memory SQLite metadata store built inside the test
body (not a ``@given`` fixture), so every generated example is fully isolated
and deterministic — no disk, network or ChromaDB.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.constants import (
    MAX_QUESTION_LENGTH,
    MIN_QUESTION_LENGTH,
)
from app.enums import ChatRole
from app.models.db import (
    ChatMessageORM,
    init_db,
    make_engine,
    make_session_factory,
)
from app.models.domain import ChatMessage
from app.services.chat import QuestionLengthError, Servico_Chat

_BASE_TIME = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def _make_service() -> Servico_Chat:
    """Build a Servico_Chat over a brand-new in-memory SQLite store.

    Created inside the test body (not as a fixture) so it is safe to combine
    with ``@given``: each example gets its own isolated database.
    """
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    return Servico_Chat(session_factory=make_session_factory(engine))


def _message(session_id: str, index: int) -> ChatMessage:
    """A pre-existing history message with a strictly increasing timestamp."""
    return ChatMessage(
        id=f"{session_id}-m{index:04d}",
        session_id=session_id,
        role=ChatRole.USER if index % 2 == 0 else ChatRole.ASSISTANT,
        content=f"mensagem {index}",
        created_at=_BASE_TIME + timedelta(minutes=index),
    )


def _question_of_length(length: int) -> str:
    """Build a question string of exactly ``length`` characters."""
    return "a" * length


# Lengths that densely cover the boundaries: 0 (empty), 1 and 2000 (valid
# edges), 2001 (just over) and a spread of values well beyond the max. Drawing
# the *length* directly (rather than only via st.text) guarantees the critical
# boundary values are hit on essentially every run.
_lengths = st.one_of(
    st.integers(min_value=0, max_value=MAX_QUESTION_LENGTH + 50),
    st.sampled_from(
        [
            0,
            MIN_QUESTION_LENGTH,  # 1
            MIN_QUESTION_LENGTH + 1,
            MAX_QUESTION_LENGTH - 1,
            MAX_QUESTION_LENGTH,  # 2000
            MAX_QUESTION_LENGTH + 1,  # 2001
            MAX_QUESTION_LENGTH + 500,
            MAX_QUESTION_LENGTH * 2,
        ]
    ),
)


@given(question=st.text(max_size=MAX_QUESTION_LENGTH + 50))
def test_validation_is_biconditional_on_length_for_arbitrary_text(question: str) -> None:
    """Accept iff 1 <= len <= 2000, over arbitrary text (any characters).

    Feature: ai-wiki, Property 9: Validação de comprimento da pergunta com preservação de histórico
    Validates: Requirements 3.2
    """
    service = _make_service()
    valid = MIN_QUESTION_LENGTH <= len(question) <= MAX_QUESTION_LENGTH

    if valid:
        # Processed: returns the question unchanged so callers can chain it.
        assert service.validate_question_length(question) == question
    else:
        with pytest.raises(QuestionLengthError):
            service.validate_question_length(question)


@given(length=_lengths)
def test_validation_is_biconditional_on_generated_length(length: int) -> None:
    """The gate matches ``1 <= len <= 2000`` for directly generated lengths.

    Covers the boundaries (0, 1, 2000, 2001) and values well beyond the max.

    Feature: ai-wiki, Property 9: Validação de comprimento da pergunta com preservação de histórico
    Validates: Requirements 3.2
    """
    service = _make_service()
    question = _question_of_length(length)
    valid = MIN_QUESTION_LENGTH <= length <= MAX_QUESTION_LENGTH

    if valid:
        assert service.validate_question_length(question) == question
    else:
        with pytest.raises(QuestionLengthError):
            service.validate_question_length(question)


@given(
    length=_lengths.filter(
        lambda n: not (MIN_QUESTION_LENGTH <= n <= MAX_QUESTION_LENGTH)
    ),
    history_size=st.integers(min_value=0, max_value=8),
)
def test_invalid_question_preserves_arbitrary_history(
    length: int, history_size: int
) -> None:
    """An invalid question leaves any pre-existing history byte-for-byte intact.

    Given an arbitrary pre-existing history (0..N messages) and an invalid
    question, validation raises and the persisted history (contents, order and
    stored row count) is unchanged (R3.2). No answer is generated.

    Feature: ai-wiki, Property 9: Validação de comprimento da pergunta com preservação de histórico
    Validates: Requirements 3.2
    """
    service = _make_service()
    session_id = service.new_session()

    # Seed an arbitrary pre-existing history.
    for i in range(history_size):
        service.append_message(_message(session_id, i))

    before = service.get_history(session_id)
    with service._session_factory() as session:  # noqa: SLF001 - direct row count
        stored_before = (
            session.query(ChatMessageORM)
            .filter(ChatMessageORM.session_id == session_id)
            .count()
        )

    # Invalid by construction: length is outside 1..2000.
    with pytest.raises(QuestionLengthError):
        service.validate_question_length(_question_of_length(length))

    after = service.get_history(session_id)
    with service._session_factory() as session:  # noqa: SLF001 - direct row count
        stored_after = (
            session.query(ChatMessageORM)
            .filter(ChatMessageORM.session_id == session_id)
            .count()
        )

    # History unchanged: same rows, same order, same contents, same count.
    assert [m.id for m in after] == [m.id for m in before]
    assert [m.content for m in after] == [m.content for m in before]
    assert [m.role for m in after] == [m.role for m in before]
    assert [m.created_at for m in after] == [m.created_at for m in before]
    assert stored_after == stored_before == history_size
