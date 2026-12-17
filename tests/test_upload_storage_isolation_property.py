"""Property-based test for storage-failure isolation in upload_batch (task 4.6).

Feature: ai-wiki, Property 4: Isolamento de falha de armazenamento

*Para qualquer* lote de arquivos válidos em que o armazenamento persistente
falha para um subconjunto arbitrário, cada arquivo cujo armazenamento falhou
SHALL ser reportado como rejeitado e não SHALL ter metadados registrados,
enquanto todos os demais arquivos SHALL ter seus metadados registrados
normalmente.

**Validates: Requirements 1.9**

Estratégia: gera um lote de 1..20 arquivos TODOS VÁLIDOS (formato suportado,
nome <=255, tamanho <=50MB) com filenames únicos, e marca um subconjunto
arbitrário para falhar no armazenamento. Como o ``document_id`` é gerado
internamente pelo serviço, o :class:`MarkedFakeFileStore` decide a falha pelo
conteúdo do arquivo — cada arquivo recebe um payload único e determinístico
derivado do seu filename, e o store falha exatamente para os payloads marcados.
"""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st
from sqlalchemy import select

from app.constants import SUPPORTED_TYPES
from app.models.db import (
    DocumentORM,
    init_db,
    make_engine,
    make_session_factory,
)
from app.services.upload import (
    IncomingFile,
    Servico_Upload,
)
from app.stores.file_store import FileStore, StorageError


# --- test double ------------------------------------------------------------ #


class MarkedFakeFileStore(FileStore):
    """In-memory FileStore that fails storage for a marked set of payloads.

    The upload service generates ``document_id`` internally, so failures cannot
    be keyed by id from the outside. Instead we key them by the file's content
    (each generated file has a unique payload): ``store`` raises
    :class:`StorageError` when the incoming ``content`` is in ``fail_on_content``
    and otherwise persists it, keeping the two subsets fully independent.
    """

    def __init__(self, fail_on_content: set[bytes]) -> None:
        self._data: dict[str, bytes] = {}
        self._fail_on_content = set(fail_on_content)

    def store(self, document_id: str, extension: str, content: bytes) -> str:
        if content in self._fail_on_content:
            raise StorageError(
                f"falha simulada de armazenamento para {document_id}"
            )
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


# --- generators ------------------------------------------------------------- #

# A base filename (no extension, no dot) that keeps the file valid: 1..250 chars
# so that even with a ".docx" suffix the full name stays within the 255 limit.
_base_names = st.text(
    alphabet=st.characters(
        whitelist_categories=("Lu", "Ll", "Nd"),
        whitelist_characters="-_",
    ),
    min_size=1,
    max_size=250,
)


@st.composite
def valid_batch_with_failures(
    draw: st.DrawFn,
) -> tuple[list[IncomingFile], set[bytes]]:
    """Generate a batch of 1..20 uniquely-named, fully-valid files.

    Returns the files plus the set of payloads (``content``) whose storage
    should fail — an arbitrary subset of the batch (possibly empty, possibly
    all). Filenames are unique so each file maps unambiguously to its outcome,
    and each file carries a unique payload derived from its index so the store
    can select failures without ambiguity.
    """
    count = draw(st.integers(min_value=1, max_value=20))
    # Unique base names so filenames (base + ext) are unique across the batch.
    bases = draw(
        st.lists(_base_names, min_size=count, max_size=count, unique=True)
    )

    files: list[IncomingFile] = []
    fail_content: set[bytes] = set()
    for index, base in enumerate(bases):
        ext = draw(st.sampled_from(sorted(SUPPORTED_TYPES)))
        filename = f"{base}.{ext}"
        # Unique, small, valid payload per file (well under the 50MB cap).
        content = f"payload-{index}-{base}".encode("utf-8")
        files.append(
            IncomingFile(filename=filename, size_bytes=len(content), content=content)
        )
        # Arbitrarily mark this file for a storage failure.
        if draw(st.booleans()):
            fail_content.add(content)

    return files, fail_content


# --- property --------------------------------------------------------------- #


def _fresh_session_factory():
    """Build an isolated in-memory metadata session factory.

    Created inside the test (not via a fixture) so every generated example gets
    a clean database — function-scoped fixtures are not reset between the inputs
    produced by ``@given``.
    """
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    return make_session_factory(engine)


@given(batch=valid_batch_with_failures())
def test_storage_failure_isolates_only_affected_files(batch) -> None:
    """Failed-storage files are rejected with no metadata; the rest persist.

    Feature: ai-wiki, Property 4: Isolamento de falha de armazenamento
    Validates: Requirements 1.9
    """
    files, fail_content = batch
    session_factory = _fresh_session_factory()
    store = MarkedFakeFileStore(fail_on_content=fail_content)
    service = Servico_Upload(store, session_factory)

    results = service.upload_batch(files)

    # One result per file, in input order (correspondence by filename).
    assert len(results) == len(files)
    assert [r.filename for r in results] == [f.filename for f in files]

    expected_accepted: set[str] = set()
    for file, result in zip(files, results):
        should_fail = file.content in fail_content
        if should_fail:
            # (a) storage failed -> rejected, no document_id, has a reason.
            assert result.accepted is False
            assert result.document_id is None
            assert result.reason is not None
        else:
            # (b) storage succeeded -> accepted with a document_id.
            assert result.accepted is True
            assert result.document_id is not None
            expected_accepted.add(result.document_id)

    # (c) metadata recorded for EXACTLY the accepted (non-failed) files.
    with session_factory() as session:
        recorded_ids = {row.id for row in session.scalars(select(DocumentORM)).all()}
    assert recorded_ids == expected_accepted
