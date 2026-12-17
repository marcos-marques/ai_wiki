"""Testes de nível de serviço para ``Servico_Chat.delete_session``.

Cobre, de forma determinística e em memória (SQLite ``:memory:`` +
colaboradores falsos), a remoção de uma conversa e de todo o seu histórico:

- **Remoção completa (R5)**: após ``delete_session`` a sessão some de
  ``list_sessions`` e de ``get_session``, e ``get_history`` volta vazio — a
  operação é definitiva e apaga também as mensagens.
- **Tolerância a id inexistente**: remover uma conversa que nunca existiu
  retorna ``False`` (sem levantar exceção), no mesmo estilo tolerante de
  ``get_session``.

Segue o padrão de fixtures em memória usado por
``test_chat_sessions_listing_example``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from itertools import count

import pytest

from app.enums import ChatRole
from app.models.db import init_db, make_engine, make_session_factory
from app.models.domain import ChatMessage
from app.services.chat import Servico_Chat

_NOW = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def _sequential_ids():
    """Gerador determinístico de ids lexicograficamente crescentes."""
    counter = count()
    return lambda: f"id-{next(counter):06d}"


@pytest.fixture()
def session_factory():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    return make_session_factory(engine)


def _service(session_factory) -> Servico_Chat:
    return Servico_Chat(
        session_factory=session_factory,
        id_generator=_sequential_ids(),
    )


def _message(session_id: str, *, role: ChatRole, content: str) -> ChatMessage:
    return ChatMessage(
        id=f"msg-{content}",
        session_id=session_id,
        role=role,
        content=content,
        sources=[],
        created_at=_NOW,
    )


def test_delete_session_removes_session_and_messages(session_factory) -> None:
    """delete_session remove a sessão e o histórico; retorna True."""
    service = _service(session_factory)
    session_id = service.new_session()

    service.append_message(_message(session_id, role=ChatRole.USER, content="ola"))
    service.append_message(
        _message(session_id, role=ChatRole.ASSISTANT, content="oi")
    )
    assert len(service.get_history(session_id)) == 2

    assert service.delete_session(session_id) is True

    # A sessão sumiu da listagem e de get_session.
    assert service.get_session(session_id) is None
    assert session_id not in [s.session_id for s in service.list_sessions()]
    # E o histórico foi removido junto.
    assert service.get_history(session_id) == []


def test_delete_session_only_affects_target(session_factory) -> None:
    """Remover uma conversa não afeta as demais."""
    service = _service(session_factory)
    keep = service.new_session()
    drop = service.new_session()
    service.append_message(_message(keep, role=ChatRole.USER, content="fica"))
    service.append_message(_message(drop, role=ChatRole.USER, content="sai"))

    assert service.delete_session(drop) is True

    assert service.get_session(drop) is None
    assert service.get_history(drop) == []
    # A outra conversa e seu histórico permanecem intactos.
    assert service.get_session(keep) is not None
    assert len(service.get_history(keep)) == 1


def test_delete_unknown_session_returns_false(session_factory) -> None:
    """Remover um id inexistente retorna False, sem levantar exceção."""
    service = _service(session_factory)
    assert service.delete_session("nao-existe") is False
