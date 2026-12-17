"""Real LLM provider backed by the Anthropic (Claude) SDK.

Implements :class:`LlmProvider` using the official ``anthropic`` Python SDK via
the Messages API. The SDK is an **optional** dependency: it is imported lazily
(inside ``__init__`` / helpers) so importing this module never fails when
``anthropic`` is missing. A clear pt-BR error is raised only when a real
provider is actually requested.

Anthropic has **no embeddings API**, so there is deliberately no embedding
provider here — embeddings come from :mod:`app.providers.openai_provider` (or
the deterministic fake).

- ``generate_answer`` uses the Messages API with a ``system`` prompt.
- ``compile_knowledge`` asks the model for a structured JSON object and parses
  it defensively (reusing the OpenAI provider's tolerant parser).
"""

from __future__ import annotations

from app.providers.base import CompiledKnowledge, LlmProvider
from app.providers.openai_provider import _parse_compiled_knowledge

DEFAULT_ANTHROPIC_LLM_MODEL = "claude-3-5-sonnet-latest"
_DEFAULT_MAX_TOKENS = 1024

_MISSING_SDK_MESSAGE = (
    "O provedor Anthropic (Claude) requer o pacote 'anthropic', que não está "
    "instalado. Instale com: pip install anthropic  (ou pip install -e \".[llm]\")."
)


def _import_anthropic():
    """Lazily import the ``anthropic`` SDK, raising a clear pt-BR error if absent."""
    try:
        import anthropic  # noqa: PLC0415 - lazy import is intentional
    except ImportError as exc:  # pragma: no cover - exercised via monkeypatch
        raise RuntimeError(_MISSING_SDK_MESSAGE) from exc
    return anthropic


class AnthropicLlmProvider(LlmProvider):
    """LLM provider backed by the Anthropic (Claude) Messages API."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = DEFAULT_ANTHROPIC_LLM_MODEL,
        max_tokens: int = _DEFAULT_MAX_TOKENS,
        temperature: float = 0.2,
    ) -> None:
        anthropic = _import_anthropic()
        self._model = model
        self._max_tokens = max_tokens
        self._temperature = temperature
        self._client = anthropic.Anthropic(api_key=api_key)

    def _message(self, system: str, user: str) -> str:
        response = self._client.messages.create(
            model=self._model,
            max_tokens=self._max_tokens,
            temperature=self._temperature,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        return _extract_text(response)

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
        return self._message(system, "\n\n".join(user_parts))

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
        raw = self._message(system, "\n\n".join(user_parts))
        return _parse_compiled_knowledge(raw, text)


def _extract_text(response: object) -> str:
    """Concatenate the text blocks of an Anthropic Messages response.

    The Messages API returns ``content`` as a list of blocks; text blocks expose
    a ``.text`` attribute. Non-text blocks (if any) are ignored.
    """
    content = getattr(response, "content", None)
    if not content:
        return ""
    parts: list[str] = []
    for block in content:
        text = getattr(block, "text", None)
        if isinstance(text, str):
            parts.append(text)
    return "".join(parts)


__all__ = [
    "DEFAULT_ANTHROPIC_LLM_MODEL",
    "AnthropicLlmProvider",
]
