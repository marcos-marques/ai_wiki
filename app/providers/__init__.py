"""Pluggable LLM and embedding providers.

Exposes the abstract provider interfaces (:class:`LlmProvider`,
:class:`EmbeddingProvider`) and the deterministic fakes used in tests.
"""

from __future__ import annotations

from app.providers.base import (
    CompiledKnowledge,
    EmbeddingProvider,
    LlmProvider,
)
from app.providers.factory import (
    build_embedding_provider,
    build_llm_provider,
)
from app.providers.fakes import (
    DEFAULT_EMBEDDING_DIMENSION,
    FakeEmbeddingProvider,
    FakeLlmProvider,
)

__all__ = [
    "CompiledKnowledge",
    "LlmProvider",
    "EmbeddingProvider",
    "DEFAULT_EMBEDDING_DIMENSION",
    "FakeEmbeddingProvider",
    "FakeLlmProvider",
    "build_llm_provider",
    "build_embedding_provider",
]
