"""Real LLM and embedding providers backed by the OpenAI SDK.

These implement the :class:`LlmProvider` / :class:`EmbeddingProvider` contracts
from :mod:`app.providers.base` using the official ``openai`` Python SDK. The SDK
is an **optional** dependency: it is imported lazily (inside ``__init__`` /
helpers) so that merely importing this module never fails when ``openai`` is not
installed. When the SDK is missing, a clear pt-BR error is raised only at the
moment a real provider is actually requested.

Design notes
------------
- ``OpenAiLlmProvider.generate_answer`` uses the chat completions API, building a
  ``system`` + ``user`` message pair from the retrieved context and history.
- ``OpenAiLlmProvider.compile_knowledge`` asks the model for a structured JSON
  object (title/topic/content/related_topics/summary) and parses it defensively.
  If parsing fails, it degrades to a reasonable :class:`CompiledKnowledge`
  derived from the input text rather than raising.
- ``OpenAiEmbeddingProvider`` batches ``embed_texts`` into a single API call.
"""

from __future__ import annotations

import json

from app.providers.base import CompiledKnowledge, EmbeddingProvider, LlmProvider

# Default model names (sensible per-provider defaults). Overridable via env.
DEFAULT_OPENAI_LLM_MODEL = "gpt-4o-mini"
DEFAULT_OPENAI_EMBEDDING_MODEL = "text-embedding-3-small"

# Known embedding dimensions per model, so ``dimension`` is correct without a
# network round-trip. Falls back to 1536 (text-embedding-3-small) for unknowns.
_EMBEDDING_DIMENSIONS = {
    "text-embedding-3-small": 1536,
    "text-embedding-3-large": 3072,
    "text-embedding-ada-002": 1536,
}
_DEFAULT_EMBEDDING_DIMENSION = 1536

_MISSING_SDK_MESSAGE = (
    "O provedor OpenAI requer o pacote 'openai', que não está instalado. "
    "Instale com: pip install openai  (ou pip install -e \".[llm]\")."
)


def _import_openai():
    """Lazily import the ``openai`` SDK, raising a clear pt-BR error if absent."""
    try:
        import openai  # noqa: PLC0415 - lazy import is intentional
    except ImportError as exc:  # pragma: no cover - exercised via monkeypatch
        raise RuntimeError(_MISSING_SDK_MESSAGE) from exc
    return openai


class OpenAiLlmProvider(LlmProvider):
    """LLM provider backed by the OpenAI chat completions API."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = DEFAULT_OPENAI_LLM_MODEL,
        base_url: str | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> None:
        openai = _import_openai()
        self._model = model
        self._temperature = temperature
        self._max_tokens = max_tokens
        client_kwargs: dict[str, object] = {"api_key": api_key}
        if base_url:
            client_kwargs["base_url"] = base_url
        self._client = openai.OpenAI(**client_kwargs)

    def _create_chat_completion(self, messages: list[dict[str, str]]):
        """Call the chat completions API, adapting to model-specific parameter
        restrictions across retries.

        Newer OpenAI models (the o-series and newer chat models) impose two
        restrictions that older models (e.g. gpt-4o-mini) do not:

        - The token-limit parameter was renamed from ``max_tokens`` to
          ``max_completion_tokens``.
        - ``temperature`` only accepts its default value (1); any explicit,
          non-default ``temperature`` is rejected with a 400.

        We cannot know a model's vintage up front, so we start with the
        backward-compatible request (explicit ``temperature`` plus
        ``max_tokens`` when set) and adapt only in response to the API's own
        error signatures. Each matching 400 mutates the pending kwargs — either
        renaming ``max_tokens`` → ``max_completion_tokens`` or dropping
        ``temperature`` entirely so the model default applies — and we retry.
        The two conditions are handled independently, so a model that rejects
        BOTH still converges to a request with neither offending parameter.

        A bounded attempt count guards against looping forever, and any error
        that matches neither signature is re-raised untouched so unrelated
        failures (auth, unknown model, rate limits) are never masked.
        """
        kwargs: dict[str, object] = {
            "model": self._model,
            "messages": messages,
            "temperature": self._temperature,
        }
        if self._max_tokens is not None:
            kwargs["max_tokens"] = self._max_tokens

        # Up to a handful of attempts: initial call plus one retry per distinct
        # offending parameter we know how to adapt (temperature, token limit).
        max_attempts = 4
        for _ in range(max_attempts):
            try:
                return self._client.chat.completions.create(**kwargs)
            except Exception as exc:  # noqa: BLE001 - inspect message, then re-raise
                message = str(exc).lower()
                # Rename max_tokens → max_completion_tokens if that is the issue
                # and we have not already renamed it.
                if "max_tokens" in kwargs and _is_max_tokens_unsupported(message):
                    kwargs["max_completion_tokens"] = kwargs.pop("max_tokens")
                    continue
                # Drop temperature so the model default applies, if that is the
                # issue and temperature is still present.
                if "temperature" in kwargs and _is_temperature_unsupported(message):
                    del kwargs["temperature"]
                    continue
                # Not a signature we know how to adapt: re-raise untouched.
                raise
        # Exhausted attempts without a matching-and-adaptable error: make one
        # final attempt so any remaining failure surfaces to the caller.
        return self._client.chat.completions.create(**kwargs)

    def _chat(self, messages: list[dict[str, str]]) -> str:
        response = self._create_chat_completion(messages)
        content = response.choices[0].message.content
        return content or ""

    def generate_answer(self, question: str, context: str, history: str = "") -> str:
        system = (
            "Você é um assistente que responde perguntas SOMENTE com base no "
            "contexto fornecido. Se o contexto for insuficiente, diga que não "
            "há informação suficiente. Responda em português do Brasil."
        )
        user_parts = []
        if history.strip():
            user_parts.append(f"Histórico recente da conversa:\n{history.strip()}")
        user_parts.append(f"Contexto:\n{context.strip()}")
        user_parts.append(f"Pergunta:\n{question.strip()}")
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": "\n\n".join(user_parts)},
        ]
        return self._chat(messages)

    def compile_knowledge(
        self,
        text: str,
        existing_pages: list[CompiledKnowledge] | None = None,
    ) -> CompiledKnowledge:
        existing_topics = [p.topic for p in (existing_pages or [])]
        system = (
            "Você compila texto em conhecimento curado para uma wiki. "
            "Responda EXCLUSIVAMENTE com um objeto JSON com as chaves: "
            '"title" (string), "topic" (string), "content" (string em Markdown), '
            '"related_topics" (lista de strings) e "summary" (string). '
            "Escreva em português do Brasil. Não inclua texto fora do JSON."
        )
        user_parts = [f"Texto de origem:\n{text.strip()}"]
        if existing_topics:
            user_parts.append(
                "Tópicos de páginas já existentes (para relacionar): "
                + ", ".join(existing_topics)
            )
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": "\n\n".join(user_parts)},
        ]
        raw = self._chat(messages)
        return _parse_compiled_knowledge(raw, text)


class OpenAiEmbeddingProvider(EmbeddingProvider):
    """Embedding provider backed by the OpenAI embeddings API."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = DEFAULT_OPENAI_EMBEDDING_MODEL,
        base_url: str | None = None,
    ) -> None:
        openai = _import_openai()
        self._model = model
        self._dimension = _EMBEDDING_DIMENSIONS.get(model, _DEFAULT_EMBEDDING_DIMENSION)
        client_kwargs: dict[str, object] = {"api_key": api_key}
        if base_url:
            client_kwargs["base_url"] = base_url
        self._client = openai.OpenAI(**client_kwargs)

    @property
    def dimension(self) -> int:
        return self._dimension

    def embed_text(self, text: str) -> list[float]:
        response = self._client.embeddings.create(model=self._model, input=text)
        return list(response.data[0].embedding)

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        # Batch into a single call for efficiency. The OpenAI API returns the
        # embeddings in the same order as the inputs, but we sort defensively by
        # ``index`` to be robust.
        if not texts:
            return []
        response = self._client.embeddings.create(model=self._model, input=texts)
        ordered = sorted(response.data, key=lambda item: item.index)
        return [list(item.embedding) for item in ordered]


def _parse_compiled_knowledge(raw: str, source_text: str) -> CompiledKnowledge:
    """Parse a model JSON response into :class:`CompiledKnowledge` defensively.

    Falls back to a reasonable page derived from ``source_text`` when the model
    output is missing, not valid JSON, or lacks the expected fields — never
    raising, so a flaky response degrades instead of exploding.
    """
    data: object = None
    if raw and raw.strip():
        candidate = _extract_json_object(raw)
        try:
            data = json.loads(candidate)
        except (ValueError, TypeError):
            data = None

    fallback_topic = _fallback_topic(source_text)
    if not isinstance(data, dict):
        return CompiledKnowledge(
            title=fallback_topic,
            topic=fallback_topic,
            content=source_text.strip(),
            related_topics=[],
            summary=f"Página '{fallback_topic}' compilada a partir do texto de origem.",
        )

    topic = _as_str(data.get("topic")) or fallback_topic
    title = _as_str(data.get("title")) or topic
    content = _as_str(data.get("content")) or source_text.strip()
    summary = _as_str(data.get("summary"))
    related = data.get("related_topics")
    related_topics = (
        [str(item) for item in related if _as_str(item)]
        if isinstance(related, list)
        else []
    )
    return CompiledKnowledge(
        title=title,
        topic=topic,
        content=content,
        related_topics=related_topics,
        summary=summary,
    )


def _extract_json_object(raw: str) -> str:
    """Return the substring from the first ``{`` to the last ``}`` (best effort).

    Handles models that wrap JSON in prose or Markdown code fences.
    """
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end != -1 and end > start:
        return raw[start : end + 1]
    return raw


def _is_max_tokens_unsupported(message: str) -> bool:
    """True when an (already lowercased) error signals ``max_tokens`` should be
    ``max_completion_tokens``.

    Matched robustly on message content instead of a specific SDK exception
    class: either the message mentions both parameter names, or it flags an
    unsupported parameter alongside the ``max_completion_tokens`` alternative.
    """
    if "max_completion_tokens" not in message:
        return False
    return (
        "max_tokens" in message
        or "unsupported_parameter" in message
        or "unsupported parameter" in message
    )


def _is_temperature_unsupported(message: str) -> bool:
    """True when an (already lowercased) error signals that an explicit
    ``temperature`` value is not accepted by the model.

    Newer OpenAI models restrict ``temperature`` to the default value (1) and
    reject any other value with a 400. We match robustly on message content
    instead of a specific SDK exception class: the message must mention
    ``temperature`` AND carry one of the known "not allowed" phrasings, so we
    do not drop temperature on unrelated errors that merely happen to contain
    the word.
    """
    if "temperature" not in message:
        return False
    return (
        "unsupported_value" in message
        or "unsupported value" in message
        or "does not support" in message
        or "only the default" in message
    )


def _as_str(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _fallback_topic(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped[:60]
    return "Página compilada"


__all__ = [
    "DEFAULT_OPENAI_LLM_MODEL",
    "DEFAULT_OPENAI_EMBEDDING_MODEL",
    "OpenAiLlmProvider",
    "OpenAiEmbeddingProvider",
]
