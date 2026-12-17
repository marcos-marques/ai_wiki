"""Tests for the LocalFileStore (raw immutable source persistence).

Covers the store / read / remove lifecycle, source immutability and the
storage-failure signaling path that lets Servico_Upload isolate a single
affected file (R1.1, R1.9, R4.3, R2.1).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.stores.file_store import LocalFileStore, StorageError


@pytest.fixture()
def store(tmp_path: Path) -> LocalFileStore:
    return LocalFileStore(raw_dir=tmp_path / "raw")


# -- store / read round-trip -------------------------------------------------


def test_store_persists_file_as_document_id_with_extension(tmp_path: Path):
    raw = tmp_path / "raw"
    store = LocalFileStore(raw_dir=raw)

    path = store.store("doc-1", "pdf", b"hello")

    assert Path(path) == raw / "doc-1.pdf"
    assert (raw / "doc-1.pdf").read_bytes() == b"hello"


def test_store_normalizes_leading_dot_in_extension(store: LocalFileStore):
    path = store.store("doc-2", ".txt", b"content")
    assert Path(path).name == "doc-2.txt"


def test_read_returns_stored_bytes(store: LocalFileStore):
    store.store("doc-3", "md", b"# title\nbody")
    assert store.read("doc-3") == b"# title\nbody"


def test_exists_reflects_stored_state(store: LocalFileStore):
    assert store.exists("doc-4") is False
    store.store("doc-4", "csv", b"a,b,c")
    assert store.exists("doc-4") is True


# -- removal -----------------------------------------------------------------


def test_remove_deletes_stored_source(store: LocalFileStore):
    store.store("doc-5", "txt", b"data")
    store.remove("doc-5")
    assert store.exists("doc-5") is False


def test_remove_absent_document_is_noop(store: LocalFileStore):
    # Idempotent: must not raise for an unknown document.
    store.remove("never-stored")


# -- immutability ------------------------------------------------------------


def test_store_refuses_to_overwrite_existing_document(store: LocalFileStore):
    store.store("doc-6", "txt", b"original")
    with pytest.raises(StorageError):
        store.store("doc-6", "txt", b"tampered")
    # Original content preserved (immutable source).
    assert store.read("doc-6") == b"original"


# -- storage-failure signaling (caller isolates the affected file) -----------


def test_read_missing_document_signals_storage_error(store: LocalFileStore):
    with pytest.raises(StorageError):
        store.read("missing")


def test_store_failure_raises_storage_error(tmp_path: Path, monkeypatch):
    store = LocalFileStore(raw_dir=tmp_path / "raw")

    def boom(self, data):  # noqa: ANN001
        raise OSError("disk full")

    # Simulate an underlying filesystem write failure.
    monkeypatch.setattr(Path, "write_bytes", boom, raising=True)

    with pytest.raises(StorageError):
        store.store("doc-7", "txt", b"payload")

    # No partial/leftover artifact remains for the affected document.
    assert store.exists("doc-7") is False


def test_storage_failure_is_isolated_to_affected_file(tmp_path: Path, monkeypatch):
    """A failing store for one document must not affect other documents."""
    store = LocalFileStore(raw_dir=tmp_path / "raw")
    store.store("ok-doc", "txt", b"safe")

    original_write = Path.write_bytes

    def selective_fail(self: Path, data: bytes):
        if self.name.startswith("bad-doc"):
            raise OSError("simulated failure")
        return original_write(self, data)

    monkeypatch.setattr(Path, "write_bytes", selective_fail, raising=True)

    with pytest.raises(StorageError):
        store.store("bad-doc", "txt", b"unstored")

    # The unaffected document remains intact and readable.
    assert store.read("ok-doc") == b"safe"
    assert store.exists("bad-doc") is False


# -- property: store/read round-trip preserves content -----------------------


@given(
    document_id=st.text(
        alphabet=st.characters(whitelist_categories=("Ll", "Lu", "Nd"), whitelist_characters="-_"),
        min_size=1,
        max_size=40,
    ),
    extension=st.sampled_from(["pdf", "docx", "txt", "md", "csv"]),
    content=st.binary(min_size=0, max_size=4096),
)
def test_property_store_read_round_trip(
    tmp_path_factory, document_id: str, extension: str, content: bytes
):
    raw = tmp_path_factory.mktemp("raw")
    store = LocalFileStore(raw_dir=raw)

    store.store(document_id, extension, content)
    assert store.read(document_id) == content
    store.remove(document_id)
    assert store.exists(document_id) is False
