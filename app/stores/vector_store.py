"""VectorStore abstraction for the fallback vector layer (Base_de_Conhecimento).

This is the **support** (fallback) retrieval layer of the hybrid design. It
stores the chunks derived from the raw sources together with their embeddings
and is queried only when retrieval from the curated wiki pages is insufficient.

Every stored chunk carries its ``document_id`` as metadata so a document's
vectors can be removed selectively (R2.7) and the origin of a retrieved chunk
can be tracked for citation (``SourceReference`` of kind CHUNK).

Two backends implement the same :class:`VectorStore` interface:

- :class:`ChromaVectorStore` — a persistent ChromaDB-backed implementation
  (cosine similarity, metadata filtering). ChromaDB is a heavy native
  dependency, so its import is guarded: importing this module never fails when
  chromadb is absent; the error surfaces only when the store is instantiated.
- :class:`InMemoryVectorStore` — a dependency-free, deterministic
  implementation (cosine similarity) used by the tests.

Focus of task 7.1: ``add_chunks``, ``delete_by_document`` and ``is_empty``.
``search`` is implemented here (threshold ``SIMILARITY_THRESHOLD`` + top-``TOP_K``
ordering) so the interface is usable end to end; task 7.2 refines/validates it.
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING

from app import config
from app.constants import SIMILARITY_THRESHOLD, TOP_K
from app.models.domain import ChunkRecord

if TYPE_CHECKING:  # pragma: no cover - typing only
    from pathlib import Path


# --------------------------------------------------------------------------- #
# Retrieved chunk
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class RetrievedChunk:
    """A chunk returned by a fallback search together with its score.

    ``score`` is the normalized cosine similarity in ``[0.0, 1.0]`` between the
    query embedding and the chunk embedding.
    """

    chunk: ChunkRecord
    score: float


# --------------------------------------------------------------------------- #
# Similarity helpers
# --------------------------------------------------------------------------- #
def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Return the normalized cosine similarity of two vectors in ``[0.0, 1.0]``.

    Standard cosine similarity lives in ``[-1.0, 1.0]``; it is rescaled to
    ``[0.0, 1.0]`` via ``(cos + 1) / 2`` so it can be compared against
    :data:`SIMILARITY_THRESHOLD`. Mismatched lengths or a zero-norm vector
    yield ``0.0`` (no meaningful similarity).
    """
    if len(a) != len(b) or not a:
        return 0.0

    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for x, y in zip(a, b):
        dot += x * y
        norm_a += x * x
        norm_b += y * y

    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0

    cos = dot / (math.sqrt(norm_a) * math.sqrt(norm_b))
    # Guard against tiny floating-point excursions outside [-1, 1].
    cos = max(-1.0, min(1.0, cos))
    return (cos + 1.0) / 2.0


def _rank(
    scored: list[RetrievedChunk],
    threshold: float = SIMILARITY_THRESHOLD,
    top_k: int = TOP_K,
) -> list[RetrievedChunk]:
    """Apply the threshold filter and the top-``k`` cut, ordered by score desc.

    Shared by both backends so filtering/ordering is identical regardless of
    where the raw scores come from.
    """
    eligible = [item for item in scored if item.score >= threshold]
    eligible.sort(key=lambda item: item.score, reverse=True)
    return eligible[:top_k]


# --------------------------------------------------------------------------- #
# VectorStore interface
# --------------------------------------------------------------------------- #
class VectorStore(ABC):
    """Abstract fallback vector store over the raw-source chunks.

    Implementations persist :class:`ChunkRecord` entries (id + embedding +
    ``document_id``/``document_name`` metadata + text payload), support
    selective removal by document and a similarity ``search`` that already
    applies the threshold and top-``k`` cut.
    """

    @abstractmethod
    def add_chunks(self, chunks: list[ChunkRecord]) -> None:
        """Add ``chunks`` to the store.

        Each chunk is stored with ``document_id`` as metadata to enable
        :meth:`delete_by_document` and origin tracking. Adding an empty list is
        a no-op. Re-adding an existing ``chunk_id`` overwrites it (idempotent
        upsert).
        """

    @abstractmethod
    def delete_by_document(self, document_id: str) -> None:
        """Remove every chunk whose metadata ``document_id`` matches (R2.7).

        Idempotent: deleting a document with no stored chunks is a no-op.
        Chunks belonging to other documents are left untouched.
        """

    @abstractmethod
    def is_empty(self) -> bool:
        """Return whether the store holds no chunks at all (R3.10)."""

    @abstractmethod
    def search(
        self,
        query_embedding: list[float],
        document_ids: list[str] | None = None,
    ) -> list[RetrievedChunk]:
        """Return at most :data:`TOP_K` chunks with score >= threshold.

        Results are ordered by descending score. Returns an empty list when no
        chunk is eligible; on the fallback path the caller (Servico_Chat)
        interprets an empty list as "insufficient information" (R3.7).

        When ``document_ids`` is provided and non-empty, the search is confined
        to chunks whose metadata ``document_id`` belongs to that set
        (Escopo_de_Documentos, R3.12): candidates are filtered *before* the
        threshold and top-``k`` cut. When ``document_ids`` is ``None`` or empty,
        the whole base is considered, preserving the default behaviour (R3.13).
        """


# --------------------------------------------------------------------------- #
# In-memory backend (tests / no native dependency)
# --------------------------------------------------------------------------- #
class InMemoryVectorStore(VectorStore):
    """Deterministic, dependency-free :class:`VectorStore` for tests.

    Keeps chunks in an insertion-ordered dict keyed by ``chunk_id`` and scores
    them with :func:`cosine_similarity`. Behaviourally equivalent to the
    ChromaDB backend for the operations covered here.
    """

    def __init__(self) -> None:
        self._chunks: dict[str, ChunkRecord] = {}

    def add_chunks(self, chunks: list[ChunkRecord]) -> None:
        for chunk in chunks:
            # Store a copy so external mutation of the caller's object cannot
            # silently alter the persisted record.
            self._chunks[chunk.chunk_id] = chunk.model_copy(deep=True)

    def delete_by_document(self, document_id: str) -> None:
        to_remove = [
            chunk_id
            for chunk_id, chunk in self._chunks.items()
            if chunk.document_id == document_id
        ]
        for chunk_id in to_remove:
            del self._chunks[chunk_id]

    def is_empty(self) -> bool:
        return not self._chunks

    def search(
        self,
        query_embedding: list[float],
        document_ids: list[str] | None = None,
    ) -> list[RetrievedChunk]:
        scope = set(document_ids) if document_ids else None
        scored = [
            RetrievedChunk(
                chunk=chunk,
                score=cosine_similarity(query_embedding, chunk.embedding),
            )
            for chunk in self._chunks.values()
            # Confine candidates to the Escopo_de_Documentos before ranking
            # (R3.12); an absent/empty scope considers the whole base (R3.13).
            if scope is None or chunk.document_id in scope
        ]
        return _rank(scored)


# --------------------------------------------------------------------------- #
# ChromaDB backend (persistent)
# --------------------------------------------------------------------------- #
# The collection name for the fallback chunks inside the persistent client.
_COLLECTION_NAME = "fallback_chunks"


class ChromaVectorStore(VectorStore):
    """Persistent ChromaDB-backed :class:`VectorStore`.

    Uses a persistent client rooted at ``config.VECTOR_DIR`` and a single
    collection configured for cosine similarity. Each chunk is stored with its
    embedding, the ``text`` as the document payload and
    ``document_id``/``document_name`` as metadata so vectors can be filtered
    and removed by document (R2.7) and cited by origin.

    The ``chromadb`` import is deferred to construction so importing this module
    never fails when the (heavy, native) dependency is absent.
    """

    def __init__(
        self,
        persist_dir: "Path | str | None" = None,
        *,
        collection_name: str = _COLLECTION_NAME,
    ) -> None:
        try:
            import chromadb
        except ImportError as exc:  # pragma: no cover - depends on environment
            raise RuntimeError(
                "ChromaVectorStore requer o pacote 'chromadb'; instale-o ou use "
                "InMemoryVectorStore. Detalhe: " + str(exc)
            ) from exc

        directory = config.VECTOR_DIR if persist_dir is None else persist_dir
        self._client = chromadb.PersistentClient(path=str(directory))
        # cosine space so the collection ranks by cosine similarity.
        self._collection = self._client.get_or_create_collection(
            name=collection_name,
            metadata={"hnsw:space": "cosine"},
        )

    def add_chunks(self, chunks: list[ChunkRecord]) -> None:
        if not chunks:
            return
        ids = [chunk.chunk_id for chunk in chunks]
        embeddings = [list(chunk.embedding) for chunk in chunks]
        documents = [chunk.text for chunk in chunks]
        metadatas = [
            {
                "document_id": chunk.document_id,
                "document_name": chunk.document_name,
            }
            for chunk in chunks
        ]
        # upsert keeps add_chunks idempotent on repeated chunk_ids.
        self._collection.upsert(
            ids=ids,
            embeddings=embeddings,
            documents=documents,
            metadatas=metadatas,
        )

    def delete_by_document(self, document_id: str) -> None:
        self._collection.delete(where={"document_id": document_id})

    def is_empty(self) -> bool:
        return self._collection.count() == 0

    def search(
        self,
        query_embedding: list[float],
        document_ids: list[str] | None = None,
    ) -> list[RetrievedChunk]:
        if self.is_empty():
            return []

        # Confine the query to the Escopo_de_Documentos (R3.12) via a metadata
        # filter, mirroring delete_by_document's where clause but with $in for a
        # set of ids. An absent/empty scope leaves where=None (whole base, R3.13).
        where = (
            {"document_id": {"$in": list(document_ids)}} if document_ids else None
        )
        result = self._collection.query(
            query_embeddings=[list(query_embedding)],
            n_results=TOP_K,
            where=where,
            include=["documents", "metadatas", "distances"],
        )

        ids = (result.get("ids") or [[]])[0]
        documents = (result.get("documents") or [[]])[0]
        metadatas = (result.get("metadatas") or [[]])[0]
        distances = (result.get("distances") or [[]])[0]

        scored: list[RetrievedChunk] = []
        for chunk_id, text, metadata, distance in zip(
            ids, documents, metadatas, distances
        ):
            metadata = metadata or {}
            score = self._score_from_distance(distance)
            # The stored embedding is not returned by the query; the retrieved
            # chunk carries text + origin metadata, which is what the fallback
            # citation path needs.
            chunk = ChunkRecord(
                chunk_id=chunk_id,
                document_id=str(metadata.get("document_id", "")),
                document_name=str(metadata.get("document_name", "")),
                text=text or "",
                embedding=[],
            )
            scored.append(RetrievedChunk(chunk=chunk, score=score))

        return _rank(scored)

    @staticmethod
    def _score_from_distance(distance: float | None) -> float:
        """Convert a ChromaDB cosine *distance* into a ``[0.0, 1.0]`` score.

        ChromaDB's cosine space returns ``distance = 1 - cosine`` in
        ``[0.0, 2.0]``. Recovering ``cosine = 1 - distance`` and normalizing via
        ``(cosine + 1) / 2`` matches :func:`cosine_similarity`.
        """
        if distance is None:
            return 0.0
        cos = 1.0 - float(distance)
        cos = max(-1.0, min(1.0, cos))
        return (cos + 1.0) / 2.0


__all__ = [
    "RetrievedChunk",
    "VectorStore",
    "InMemoryVectorStore",
    "ChromaVectorStore",
    "cosine_similarity",
]
