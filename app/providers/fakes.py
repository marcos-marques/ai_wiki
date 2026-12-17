"""Deterministic fake providers for use in tests.

These test doubles implement the provider interfaces without any external
dependency or network call. They are fully **deterministic**: the same input
always yields the same output, which is essential for reproducible
property-based tests (Hypothesis) and stable example tests.

- :class:`FakeEmbeddingProvider` produces hash-based embeddings. Because the
  vector is derived from a stable hash of the text (not Python's salted
  ``hash()``), embeddings are identical across processes and runs.
- :class:`FakeLlmProvider` compiles knowledge and generates answers using
  simple, deterministic string transformations that echo their inputs, so
  tests can assert on the retrieved context without a real model.
"""

from __future__ import annotations

import hashlib
import math

from app.providers.base import CompiledKnowledge, EmbeddingProvider, LlmProvider

# Default dimensionality for the fake embedding vectors. Small enough to keep
# property tests fast, large enough to be a meaningful vector.
DEFAULT_EMBEDDING_DIMENSION = 16


class FakeEmbeddingProvider(EmbeddingProvider):
    """Deterministic, hash-based embedding provider for tests.

    The embedding of a text is derived from its SHA-256 digest, so it is stable
    across runs and processes (unlike the built-in salted ``hash``). Vectors are
    L2-normalized, which keeps cosine-similarity based tests well behaved.
    """

    def __init__(self, dimension: int = DEFAULT_EMBEDDING_DIMENSION) -> None:
        if dimension <= 0:
            raise ValueError("dimension must be a positive integer")
        self._dimension = dimension

    @property
    def dimension(self) -> int:
        return self._dimension

    def embed_text(self, text: str) -> list[float]:
        # Derive enough deterministic bytes from the text to fill the vector.
        # Each dimension consumes 8 bytes; expand the digest by hashing with a
        # per-block counter until we have enough material.
        needed_bytes = self._dimension * 8
        material = bytearray()
        counter = 0
        seed = text.encode("utf-8")
        while len(material) < needed_bytes:
            block = hashlib.sha256(seed + counter.to_bytes(4, "big")).digest()
            material.extend(block)
            counter += 1

        vector: list[float] = []
        for i in range(self._dimension):
            chunk = material[i * 8 : i * 8 + 8]
            # Map the 8 bytes to a float in [-1.0, 1.0).
            as_int = int.from_bytes(chunk, "big")
            value = (as_int / 2**64) * 2.0 - 1.0
            vector.append(value)

        return _l2_normalize(vector)


def _l2_normalize(vector: list[float]) -> list[float]:
    """Return the L2-normalized copy of ``vector`` (unit vector).

    A zero vector is returned unchanged to avoid division by zero.
    """
    norm = math.sqrt(sum(component * component for component in vector))
    if norm == 0.0:
        return vector
    return [component / norm for component in vector]


class FakeLlmProvider(LlmProvider):
    """Deterministic fake LLM for tests.

    ``compile_knowledge`` derives a stable title/topic from the input text and
    echoes a trimmed version as curated content. ``generate_answer`` produces a
    deterministic answer that embeds the question and the provided context, so
    tests can assert that the retrieved context reached the model.
    """

    def compile_knowledge(
        self,
        text: str,
        existing_pages: list[CompiledKnowledge] | None = None,
    ) -> CompiledKnowledge:
        topic = _derive_topic(text)
        related = [page.topic for page in (existing_pages or []) if page.topic != topic]
        return CompiledKnowledge(
            title=topic,
            topic=topic,
            content=text.strip(),
            related_topics=related,
            summary=f"Compiled page '{topic}' from {len(text)} characters",
        )

    def generate_answer(self, question: str, context: str, history: str = "") -> str:
        parts = [f"Q: {question.strip()}"]
        if history:
            parts.append(f"H: {history.strip()}")
        parts.append(f"A(context): {context.strip()}")
        return "\n".join(parts)


def _derive_topic(text: str) -> str:
    """Derive a stable, human-readable topic from ``text``.

    Uses the first non-empty line when available, otherwise falls back to a
    short hash-based label so the result is always deterministic and non-empty.
    """
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped[:60]
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
    return f"topic-{digest}"


__all__ = [
    "DEFAULT_EMBEDDING_DIMENSION",
    "FakeEmbeddingProvider",
    "FakeLlmProvider",
]
