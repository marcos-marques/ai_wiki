"""Property-based test for per-file independence of upload results (task 4.5).

Feature: ai-wiki, Property 3: Independência e correspondência dos resultados por arquivo

*Para qualquer* lote de 1 a 20 arquivos, a resposta SHALL conter exatamente um
resultado por arquivo, na correspondência correta, e o veredicto
(aceito/rejeitado com motivo) de cada arquivo SHALL ser idêntico ao veredicto
que ele receberia se validado isoladamente.

**Validates: Requirements 1.8**

Esta propriedade isola o comportamento de *independência e correspondência* dos
resultados. Para tanto usa um armazenamento em memória que nunca falha — o
isolamento de falha de armazenamento é a Property 4 (tarefa 4.6). Assim, o único
motivo possível de rejeição aqui é a validação, e cada veredicto do lote pode ser
confrontado com o veredicto obtido ao validar o mesmo arquivo isoladamente via
``validate_file``.
"""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.constants import (
    MAX_FILE_SIZE_BYTES,
    MAX_FILENAME_LENGTH,
    MAX_FILES_PER_BATCH,
    SUPPORTED_TYPES,
)
from app.models.db import init_db, make_engine, make_session_factory
from app.services.upload import (
    IncomingFile,
    Servico_Upload,
    validate_file,
)
from app.stores.file_store import FileStore, StorageError


# --- test double: an in-memory FileStore that NEVER fails -------------------- #


class AlwaysOkFileStore(FileStore):
    """In-memory FileStore that always succeeds.

    Storage never fails here on purpose: it isolates *this* property (per-file
    independence and correspondence) from storage-failure isolation, which is
    the concern of Property 4 / task 4.6.
    """

    def __init__(self) -> None:
        self._data: dict[str, bytes] = {}

    def store(self, document_id: str, extension: str, content: bytes) -> str:
        self._data[document_id] = content
        return f"memory://{document_id}.{extension}"

    def read(self, document_id: str) -> bytes:
        if document_id not in self._data:
            raise StorageError(f"não encontrado: {document_id}")
        return self._data[document_id]

    def remove(self, document_id: str) -> None:
        self._data.pop(document_id, None)

    def exists(self, document_id: str) -> bool:
        return document_id in self._data


# --- generators: a mix of valid and invalid IncomingFiles ------------------- #

_SUPPORTED = sorted(SUPPORTED_TYPES)


@st.composite
def _valid_files(draw: st.DrawFn) -> IncomingFile:
    """A file that passes validation: supported ext, bounded name, bounded size."""
    ext = draw(st.sampled_from(_SUPPORTED))
    # Reserve room for the ".ext" suffix so the whole name stays <= 255.
    stem_max = MAX_FILENAME_LENGTH - (len(ext) + 1)
    stem = draw(
        st.text(
            alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"),
            min_size=1,
            max_size=stem_max,
        ).filter(lambda s: len(s.strip()) > 0)
    )
    filename = f"{stem}.{ext}"
    size = draw(st.integers(min_value=0, max_value=MAX_FILE_SIZE_BYTES))
    return IncomingFile(filename=filename, size_bytes=size)


@st.composite
def _bad_format_files(draw: st.DrawFn) -> IncomingFile:
    """A file rejected for an unsupported format (R1.5)."""
    ext = draw(
        st.text(
            alphabet="abcdefghijklmnopqrstuvwxyz",
            min_size=0,
            max_size=6,
        ).filter(lambda e: e not in SUPPORTED_TYPES)
    )
    stem = draw(st.text(min_size=1, max_size=30).filter(lambda s: s.strip()))
    filename = f"{stem}.{ext}" if ext else stem  # no ext -> unsupported too
    size = draw(st.integers(min_value=0, max_value=MAX_FILE_SIZE_BYTES))
    return IncomingFile(filename=filename, size_bytes=size)


@st.composite
def _bad_name_files(draw: st.DrawFn) -> IncomingFile:
    """A file with a supported format but an over-long name (R1.6)."""
    ext = draw(st.sampled_from(_SUPPORTED))
    extra = draw(st.integers(min_value=1, max_value=50))
    stem_len = (MAX_FILENAME_LENGTH + extra) - (len(ext) + 1)
    filename = ("a" * stem_len) + f".{ext}"
    assert len(filename) > MAX_FILENAME_LENGTH
    size = draw(st.integers(min_value=0, max_value=MAX_FILE_SIZE_BYTES))
    return IncomingFile(filename=filename, size_bytes=size)


@st.composite
def _bad_size_files(draw: st.DrawFn) -> IncomingFile:
    """A file with supported format and valid name but oversized (R1.7)."""
    ext = draw(st.sampled_from(_SUPPORTED))
    stem = draw(st.text(min_size=1, max_size=20).filter(lambda s: s.strip()))
    filename = f"{stem}.{ext}"
    size = draw(
        st.integers(min_value=MAX_FILE_SIZE_BYTES + 1, max_value=MAX_FILE_SIZE_BYTES * 2)
    )
    return IncomingFile(filename=filename, size_bytes=size)


# Any single arbitrary file: a mix of valid and every rejection kind.
_any_file = st.one_of(
    _valid_files(),
    _bad_format_files(),
    _bad_name_files(),
    _bad_size_files(),
)

# A batch of 1..20 arbitrary files (the allowed batch-size range, R1.2/R1.3).
_batches = st.lists(_any_file, min_size=1, max_size=MAX_FILES_PER_BATCH)


# --- fixture-less session factory helper ------------------------------------ #


def _fresh_session_factory():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    return make_session_factory(engine)


# --- the property ----------------------------------------------------------- #


@given(files=_batches)
def test_results_are_independent_and_correspond_per_file(
    files: list[IncomingFile],
) -> None:
    """One result per file, in order, each verdict equal to isolated validation.

    Feature: ai-wiki, Property 3: Independência e correspondência dos resultados por arquivo
    Validates: Requirements 1.8
    """
    service = Servico_Upload(AlwaysOkFileStore(), _fresh_session_factory())

    results = service.upload_batch(files)

    # (a) exactly one result per file.
    assert len(results) == len(files)

    for result, file in zip(results, files):
        # (b) positional correspondence: result i belongs to file i.
        assert result.filename == file.filename

        # (c) the batch verdict equals the verdict this file would get if
        #     validated in isolation. Storage never fails here, so an accepted
        #     validation implies an accepted result and vice-versa.
        isolated = validate_file(file)

        assert result.accepted == isolated.accepted

        if isolated.accepted:
            # Accepted: carries a document id, no rejection reason.
            assert result.document_id is not None
            assert result.reason is None
        else:
            # Rejected: no metadata id, and the reason matches the rule-specific
            # message the file would receive when validated alone.
            assert result.document_id is None
            assert result.reason == isolated.reason


@given(files=_batches)
def test_reordering_files_reorders_results_identically(
    files: list[IncomingFile],
) -> None:
    """Independence: a file's verdict does not depend on its neighbors/position.

    Reversing the batch reverses the verdict sequence exactly (accepted flag and
    rejection reason), confirming each file is processed on its own merits.

    Feature: ai-wiki, Property 3: Independência e correspondência dos resultados por arquivo
    Validates: Requirements 1.8
    """
    forward = Servico_Upload(AlwaysOkFileStore(), _fresh_session_factory())
    backward = Servico_Upload(AlwaysOkFileStore(), _fresh_session_factory())

    forward_results = forward.upload_batch(files)
    backward_results = backward.upload_batch(list(reversed(files)))

    forward_verdicts = [(r.filename, r.accepted, r.reason) for r in forward_results]
    backward_verdicts = [
        (r.filename, r.accepted, r.reason) for r in reversed(backward_results)
    ]

    assert forward_verdicts == backward_verdicts


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-q"])
