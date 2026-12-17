"""Abstract interfaces for the pluggable LLM and embedding providers.

The design accesses the language model and the embedding model through
pluggable providers so that a local backend (e.g. Ollama) or a remote one can
be swapped in without touching the services. Two abstractions are defined:

- :class:`LlmProvider` — the language model, which plays two roles:
  * knowledge compilation during ingestion (create/update wiki pages), and
  * answer generation for the chat.
- :class:`EmbeddingProvider` — turns a piece of text into a numeric vector
  used for similarity search.

These are :class:`abc.ABC` base classes with no concrete behaviour; concrete
implementations live alongside this module (see ``fakes.py`` for the
deterministic test doubles and, later, the real local/remote providers).
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field


@dataclass(frozen=True)
class CompiledKnowledge:
    """Outcome of compiling a document's text into curated wiki knowledge.

    This is the provider-level result of the knowledge-compilation role of the
    LLM. It describes the curated page content the model produced together with
    the cross-links and a human-readable summary. The ingestion service turns
    this into concrete ``WikiPage``/``index``/``log`` writes; the provider
    itself performs no I/O.
    """

    title: str
    """Title of the wiki page produced/updated."""

    topic: str
    """Main topic/subject of the page."""

    content: str
    """Curated Markdown content compiled from the source text."""

    related_topics: list[str] = field(default_factory=list)
    """Topics of related pages that should be cross-linked."""

    summary: str = ""
    """Human-readable summary of what was compiled (for the operation log)."""


class LlmProvider(abc.ABC):
    """Language model provider.

    Fulfils the two roles the design assigns to the LLM: compiling knowledge
    during ingestion and generating grounded answers during chat.
    """

    @abc.abstractmethod
    def compile_knowledge(
        self,
        text: str,
        existing_pages: list[CompiledKnowledge] | None = None,
    ) -> CompiledKnowledge:
        """Compile ``text`` into curated wiki knowledge.

        Given the extracted text of a source and, optionally, the knowledge
        already compiled (``existing_pages``), the provider returns the curated
        page content to create or update. The caller (Servico_Ingestao) is
        responsible for persisting the result and updating the index/log.

        Args:
            text: The extracted textual content of the document.
            existing_pages: Knowledge already compiled, provided as context so
                the model can reconcile and cross-link. May be ``None``/empty.

        Returns:
            A :class:`CompiledKnowledge` describing the page to write.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def generate_answer(self, question: str, context: str, history: str = "") -> str:
        """Generate a grounded answer to ``question``.

        Args:
            question: The user's question.
            context: The retrieved context (wiki pages or fallback chunks) that
                the answer must be grounded in.
            history: Optional serialized recent conversation history.

        Returns:
            The generated answer text.
        """
        raise NotImplementedError


class EmbeddingProvider(abc.ABC):
    """Embedding model provider: turns text into a numeric vector."""

    @property
    @abc.abstractmethod
    def dimension(self) -> int:
        """Dimensionality of the vectors produced by this provider."""
        raise NotImplementedError

    @abc.abstractmethod
    def embed_text(self, text: str) -> list[float]:
        """Return the embedding vector for a single piece of ``text``."""
        raise NotImplementedError

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Return embeddings for several texts.

        The default implementation delegates to :meth:`embed_text` for each
        item; providers that support batching may override it.
        """
        return [self.embed_text(text) for text in texts]


__all__ = [
    "CompiledKnowledge",
    "LlmProvider",
    "EmbeddingProvider",
]
