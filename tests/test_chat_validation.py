"""Unit tests for the Servico_Chat query building blocks (task 10.3).

Covers the two reusable gates the hybrid Query flow runs before any expensive
work:

- Question length validation (1..2000 inclusive): the empty string and any
  string longer than 2000 characters are invalid; lengths 1 and 2000 are the
  valid boundaries. Validation never touches the stored history (R3.2).
- Empty-base check: the knowledge base is empty iff there are no wiki pages
  *and* no fallback chunks (R3.10).

Persistence uses an in-memory SQLite metadata store; the wiki/vector
collaborators are lightweight fakes exposing only ``is_empty``.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.constants import MAX_QUESTION_LENGTH, MIN_QUESTION_LENGTH
from app.enums import ChatRole
from app.models.db import (
    ChatMessageORM,
    init_db,
    make_engine,
    make_session_factory,
)
from app.models.domain import ChatMessage
from app.services.chat import (
    EMPTY_KB_MESSAGE,
    QuestionLengthError,
    Servico_Chat,
)


class _FakeStore:
    """Minimal collaborator exposing only ``is_empty`` for the base check."""

    def __init__(self, empty: bool) -> None:
        self._empty = empty

    def is_empty(self) -> bool:
        return self._empty


@pytest.fixture()
def session_factory():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    return make_session_factory(engine)


@pytest.fixture()
def service(session_factory) -> Servico_Chat:
    return Servico_Chat(session_factory=session_factory)


# --- question length validation --------------------------------------------- #


def test_empty_question_is_invalid(service: Servico_Chat):
    with pytest.raises(QuestionLengthError):
        service.validate_question_length("")


def test_question_above_max_is_invalid(service: Servico_Chat):
    too_long = "a" * (MAX_QUESTION_LENGTH + 1)  # 2001 characters
    with pytest.raises(QuestionLengthError):
        service.validate_question_length(too_long)


def test_lower_boundary_length_is_valid(service: Servico_Chat):
    question = "a" * MIN_QUESTION_LENGTH  # 1 character
    assert service.validate_question_length(question) == question


def test_upper_boundary_length_is_valid(service: Servico_Chat):
    question = "a" * MAX_QUESTION_LENGTH  # 2000 characters
    assert service.validate_question_length(question) == question


def test_invalid_length_error_carries_limit_message(service: Servico_Chat):
    with pytest.raises(QuestionLengthError) as excinfo:
        service.validate_question_length("")
    message = excinfo.value.message
    assert str(MIN_QUESTION_LENGTH) in message
    assert str(MAX_QUESTION_LENGTH) in message


def test_length_validation_does_not_alter_stored_history(
    service: Servico_Chat, session_factory
):
    """An invalid question must leave the persisted history untouched (R3.2)."""
    session_id = service.new_session()
    existing = ChatMessage(
        id=f"{session_id}-m0",
        session_id=session_id,
        role=ChatRole.USER,
        content="pergunta anterior",
        created_at=datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc),
    )
    service.append_message(existing)

    before = service.get_history(session_id)

    # Both invalid cases must not mutate persistence.
    with pytest.raises(QuestionLengthError):
        service.validate_question_length("")
    with pytest.raises(QuestionLengthError):
        service.validate_question_length("a" * (MAX_QUESTION_LENGTH + 1))

    after = service.get_history(session_id)
    assert [m.id for m in after] == [m.id for m in before]
    assert [m.content for m in after] == [m.content for m in before]

    with session_factory() as session:
        stored = (
            session.query(ChatMessageORM)
            .filter(ChatMessageORM.session_id == session_id)
            .count()
        )
    assert stored == 1


# --- empty knowledge-base check --------------------------------------------- #


def test_base_is_empty_when_both_stores_empty(session_factory):
    service = Servico_Chat(
        session_factory=session_factory,
        wiki_store=_FakeStore(empty=True),
        vector_store=_FakeStore(empty=True),
    )
    assert service.is_knowledge_base_empty() is True


def test_base_not_empty_when_wiki_has_page(session_factory):
    service = Servico_Chat(
        session_factory=session_factory,
        wiki_store=_FakeStore(empty=False),
        vector_store=_FakeStore(empty=True),
    )
    assert service.is_knowledge_base_empty() is False


def test_base_not_empty_when_vector_has_chunk(session_factory):
    service = Servico_Chat(
        session_factory=session_factory,
        wiki_store=_FakeStore(empty=True),
        vector_store=_FakeStore(empty=False),
    )
    assert service.is_knowledge_base_empty() is False


def test_base_not_empty_when_both_have_content(session_factory):
    service = Servico_Chat(
        session_factory=session_factory,
        wiki_store=_FakeStore(empty=False),
        vector_store=_FakeStore(empty=False),
    )
    assert service.is_knowledge_base_empty() is False


def test_empty_base_check_requires_collaborators(service: Servico_Chat):
    """Without both stores injected the check is meaningless and must error."""
    with pytest.raises(RuntimeError):
        service.is_knowledge_base_empty()


def test_empty_kb_message_guides_user_to_upload_files(service: Servico_Chat):
    assert service.empty_kb_message() == EMPTY_KB_MESSAGE
    assert "arquivos" in EMPTY_KB_MESSAGE.lower()
