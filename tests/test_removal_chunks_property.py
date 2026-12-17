"""Property-based tests for the fallback-chunk slice of document removal (task 8.8).

Feature: ai-wiki, Property 7: Remoção de um Documento purga chunks e conteúdo de
wiki derivado.

Scope of this task (per tasks.md 8.8): the **chunks / fallback vector** slice of
Property 7. Removing a document must delete, from the Base_de_Conhecimento
(fallback vector layer), every chunk/embedding tagged with that ``document_id``
while leaving the chunks of every other document intact. The wiki slice of the
same property is covered separately in task 6.6.

The purge logic under test is :meth:`VectorStore.delete_by_document`, the pure
"remove every chunk of this document_id" operation. It is exercised directly on
:class:`InMemoryVectorStore` (the deterministic, dependency-free backend) and
also end to end through :meth:`Servico_Ingestao.remove_document`, which delegates
to it.

Embeddings are deterministic (:class:`FakeEmbeddingProvider`) so the generated
records are stable and reproducible across runs.
"""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from app.models.domain import ChunkRecord
from app.providers.fakes import FakeEmbeddingProvider
from app.services.ingestion import Servico_Ingestao
from app.stores.vector_store import InMemoryVectorStore
from app.stores.wiki_store import WikiStore

# A single deterministic embedding provider shared by the generators: the same
# text always yields the same vector, keeping the generated corpus reproducible.
_EMBEDDER = FakeEmbeddingProvider()

# A small, fixed universe of document ids so that generated corpora routinely
# span several documents and a removed id usually has siblings to preserve.
_DOCUMENT_IDS = ["doc-A", "doc-B", "doc-C", "doc-D"]


@st.composite
def chunk_corpora(draw) -> list[ChunkRecord]:
    """Generate a corpus of ChunkRecords spanning several document ids.

    - ``chunk_id`` values are globally unique (a store keys chunks by id, so
      duplicates would collapse and confuse the counting assertions).
    - each chunk is assigned a ``document_id`` from a small fixed universe, so
      the corpus reliably mixes multiple documents.
    - embeddings are deterministic, derived from the chunk id via the fake
      embedding provider.
    """
    count = draw(st.integers(min_value=0, max_value=25))
    # Unique chunk ids: draw a set, then order it deterministically.
    chunk_ids = draw(
        st.lists(
            st.text(
                alphabet=st.characters(min_codepoint=48, max_codepoint=122),
                min_size=1,
                max_size=12,
            ),
            min_size=count,
            max_size=count,
            unique=True,
        )
    )

    corpus: list[ChunkRecord] = []
    for chunk_id in chunk_ids:
        document_id = draw(st.sampled_from(_DOCUMENT_IDS))
        corpus.append(
            ChunkRecord(
                chunk_id=chunk_id,
                document_id=document_id,
                document_name=f"{document_id}.txt",
                text=f"conteúdo de {chunk_id}",
                embedding=_EMBEDDER.embed_text(chunk_id),
            )
        )
    return corpus


def _remaining_ids_by_document(store: InMemoryVectorStore) -> dict[str, set[str]]:
    """Map each surviving document_id to the set of its surviving chunk_ids.

    Reaches into the backend's private ``_chunks`` map so we observe the full
    stored state directly, independent of the similarity search cut (top-k /
    threshold), which would otherwise hide chunks.
    """
    grouped: dict[str, set[str]] = {}
    for chunk in store._chunks.values():
        grouped.setdefault(chunk.document_id, set()).add(chunk.chunk_id)
    return grouped


# --------------------------------------------------------------------------- #
# Property 7 (chunks / fallback slice)
# --------------------------------------------------------------------------- #
@given(corpus=chunk_corpora(), target_index=st.integers(min_value=0))
def test_delete_by_document_purges_target_and_preserves_others(corpus, target_index):
    """Feature: ai-wiki, Property 7: Remoção de um Documento purga chunks e
    conteúdo de wiki derivado.

    After ``delete_by_document(D)`` on the fallback vector layer:
    (a) no chunk tagged with ``document_id == D`` remains, and
    (b) every chunk of every other document is preserved exactly — same set of
        chunk ids, same count.
    """
    store = InMemoryVectorStore()
    store.add_chunks(corpus)

    # Snapshot the expected survivors, grouped by document, before removal.
    expected_by_document: dict[str, set[str]] = {}
    for chunk in corpus:
        expected_by_document.setdefault(chunk.document_id, set()).add(chunk.chunk_id)

    # Choose a document id to remove. Prefer one actually present so the purge
    # is meaningful; fall back to a never-present id when the corpus is empty.
    present = sorted(expected_by_document)
    if present:
        target = present[target_index % len(present)]
    else:
        target = "doc-not-present"

    store.delete_by_document(target)

    surviving = _remaining_ids_by_document(store)

    # (a) nothing tagged with the target document survives.
    assert target not in surviving

    # (b) every other document keeps exactly its original chunks.
    for document_id, original_ids in expected_by_document.items():
        if document_id == target:
            continue
        assert surviving.get(document_id, set()) == original_ids

    # No document appears that was not in the original corpus.
    assert set(surviving) <= set(expected_by_document)


@given(corpus=chunk_corpora(), target_index=st.integers(min_value=0))
def test_delete_by_document_is_idempotent(corpus, target_index):
    """Feature: ai-wiki, Property 7: Remoção de um Documento purga chunks e
    conteúdo de wiki derivado.

    Removing the same document twice is a no-op on the second call: the store
    state after the first removal equals the state after the second.
    """
    store = InMemoryVectorStore()
    store.add_chunks(corpus)

    present = sorted({chunk.document_id for chunk in corpus})
    target = present[target_index % len(present)] if present else "doc-not-present"

    store.delete_by_document(target)
    after_first = _remaining_ids_by_document(store)

    store.delete_by_document(target)
    after_second = _remaining_ids_by_document(store)

    assert after_second == after_first
    assert target not in after_second


@given(corpus=chunk_corpora())
def test_removing_every_document_empties_the_store(corpus):
    """Feature: ai-wiki, Property 7: Remoção de um Documento purga chunks e
    conteúdo de wiki derivado.

    Purging each distinct document in turn removes every chunk: once all source
    documents are gone, the fallback layer is empty (R3.10 consistency).
    """
    store = InMemoryVectorStore()
    store.add_chunks(corpus)

    for document_id in {chunk.document_id for chunk in corpus}:
        store.delete_by_document(document_id)

    assert store.is_empty() is True


# --------------------------------------------------------------------------- #
# End-to-end via Servico_Ingestao.remove_document (delegates to delete_by_document)
# --------------------------------------------------------------------------- #
@given(corpus=chunk_corpora(), target_index=st.integers(min_value=0))
def test_remove_document_via_service_purges_target_chunks(corpus, target_index, tmp_path_factory):
    """Feature: ai-wiki, Property 7: Remoção de um Documento purga chunks e
    conteúdo de wiki derivado.

    Exercising the same purge through :meth:`Servico_Ingestao.remove_document`
    (which delegates to ``VectorStore.delete_by_document`` and
    ``WikiStore.remove_document_content``) yields the same fallback outcome:
    the target document's chunks are gone and the others are preserved.
    """
    store = InMemoryVectorStore()
    store.add_chunks(corpus)

    # A real WikiStore rooted in a fresh tmp dir: the wiki slice is a no-op here
    # (no derived pages), so removal only exercises the fallback purge.
    wiki = WikiStore(base_dir=tmp_path_factory.mktemp("wiki"))
    service = Servico_Ingestao(wiki_store=wiki, vector_store=store)

    expected_by_document: dict[str, set[str]] = {}
    for chunk in corpus:
        expected_by_document.setdefault(chunk.document_id, set()).add(chunk.chunk_id)

    present = sorted(expected_by_document)
    target = present[target_index % len(present)] if present else "doc-not-present"

    service.remove_document(target)

    surviving = _remaining_ids_by_document(store)

    assert target not in surviving
    for document_id, original_ids in expected_by_document.items():
        if document_id == target:
            continue
        assert surviving.get(document_id, set()) == original_ids
