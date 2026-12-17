"""Regression tests for the additive SQLite schema migration in ``init_db``.

Reproduces the production bug where an on-disk ``metadata.db`` was created
before the ``chat_messages.seq`` column existed. ``Base.metadata.create_all``
only creates missing *tables*, so an existing ``chat_messages`` table stayed
without ``seq`` and any query ordering by ``ChatMessageORM.seq`` failed with
``sqlite3.OperationalError: no such column: chat_messages.seq``.

``init_db`` now performs a lightweight, idempotent ADD COLUMN migration after
``create_all``; these tests lock that behaviour in.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from sqlalchemy import inspect, select

from app.models.db import (
    ChatMessageORM,
    init_db,
    make_engine,
    make_session_factory,
)

# The pre-``seq`` schema of the ``chat_messages`` table, as it existed on disk
# before the column was introduced (id, session_id, role, content, sources,
# created_at). Deliberately raw SQL so we recreate the *old* shape exactly.
_OLD_CHAT_MESSAGES_DDL = """
CREATE TABLE chat_messages (
    id VARCHAR(64) NOT NULL,
    session_id VARCHAR(64) NOT NULL,
    role VARCHAR(16) NOT NULL,
    content TEXT NOT NULL,
    sources JSON NOT NULL,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (id)
)
"""


def _create_legacy_db(db_file: str) -> None:
    """Create a raw sqlite DB with the old ``chat_messages`` schema + one row."""
    conn = sqlite3.connect(db_file)
    try:
        conn.execute(_OLD_CHAT_MESSAGES_DDL)
        conn.execute(
            "INSERT INTO chat_messages "
            "(id, session_id, role, content, sources, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                "legacy-msg-1",
                "sess-1",
                "user",
                "mensagem legada",
                "[]",
                datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc).isoformat(),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def test_init_db_adds_missing_seq_column_and_orders_legacy_rows(tmp_path):
    """init_db migrates a pre-``seq`` DB and ordering by seq works (seq -> 0)."""
    db_file = str(tmp_path / "metadata.db")
    _create_legacy_db(db_file)

    engine = make_engine(db_file)

    # Sanity check: the persisted table starts WITHOUT ``seq`` (reproduces bug).
    before = {col["name"] for col in inspect(engine).get_columns("chat_messages")}
    assert "seq" not in before

    init_db(engine)

    # The migration added ``seq``.
    after = {col["name"] for col in inspect(engine).get_columns("chat_messages")}
    assert "seq" in after

    # Ordering by the new column now succeeds and returns the legacy row, whose
    # ``seq`` defaulted to 0.
    session_factory = make_session_factory(engine)
    with session_factory() as session:
        rows = list(
            session.execute(
                select(ChatMessageORM).order_by(ChatMessageORM.seq)
            ).scalars()
        )

    assert [row.id for row in rows] == ["legacy-msg-1"]
    assert rows[0].seq == 0


def test_init_db_is_idempotent(tmp_path):
    """Calling init_db repeatedly on a migrated DB does not error."""
    db_file = str(tmp_path / "metadata.db")
    _create_legacy_db(db_file)

    engine = make_engine(db_file)
    init_db(engine)
    # Second call must be a no-op, not a duplicate-column error.
    init_db(engine)

    after = {col["name"] for col in inspect(engine).get_columns("chat_messages")}
    assert "seq" in after


def test_init_db_on_fresh_db_creates_full_schema(tmp_path):
    """A brand-new DB gets the full schema including ``seq`` in one pass."""
    engine = make_engine(str(tmp_path / "fresh.db"))
    init_db(engine)

    cols = {col["name"] for col in inspect(engine).get_columns("chat_messages")}
    assert "seq" in cols
