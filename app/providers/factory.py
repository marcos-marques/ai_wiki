"""Environment-driven selection of LLM and embedding providers.

Pure, testable functions that read environment variables and build the
configured :class:`LlmProvider` / :class:`EmbeddingProvider`. The ``env``
mapping is injectable (defaults to :data:`os.environ`) so tests can exercise the
selection and validation logic without mutating the real process environment or
making any network call.

Selection is independent for the LLM and the embeddings:

- ``AI_WIKI_LLM_PROVIDER`` ∈ {``fake`` (default), ``openai``, ``anthropic``}
- ``AI_WIKI_EMBEDDING_PROVIDER`` ∈ {``fake`` (default), ``openai``}

Anthropic has no embeddings API, so it is intentionally not a valid embedding
provider. If the user picks Claude for the LLM, embeddings still come from the
configured embedding provider (``openai``) or the fake.

Fallback / error policy
-----------------------
- Variable unset → use the deterministic ``fake`` (preserves current behaviour,
  never breaks startup).
- A real provider explicitly requested (``openai`` / ``anthropic``) but the SDK
  is missing or the API key is absent → raise a clear pt-BR error at startup.
  We deliberately do **not** silently fall back to the fake in that case: if the
  user explicitly asked for a real provider, failing clearly beats answering
  with synthetic content.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from app.providers.base import EmbeddingProvider, LlmProvider
from app.providers.fakes import FakeEmbeddingProvider, FakeLlmProvider

# --- Environment variable names --------------------------------------------

ENV_LLM_PROVIDER = "AI_WIKI_LLM_PROVIDER"
ENV_LLM_MODEL = "AI_WIKI_LLM_MODEL"
ENV_LLM_MAX_TOKENS = "AI_WIKI_LLM_MAX_TOKENS"
ENV_LLM_TEMPERATURE = "AI_WIKI_LLM_TEMPERATURE"

ENV_EMBEDDING_PROVIDER = "AI_WIKI_EMBEDDING_PROVIDER"
ENV_EMBEDDING_MODEL = "AI_WIKI_EMBEDDING_MODEL"

ENV_OPENAI_API_KEY = "OPENAI_API_KEY"
ENV_OPENAI_BASE_URL = "OPENAI_BASE_URL"
ENV_ANTHROPIC_API_KEY = "ANTHROPIC_API_KEY"

# --- Defaults --------------------------------------------------------------

DEFAULT_PROVIDER = "fake"


def _resolve_env(env: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if env is None else env


def _selection(env: Mapping[str, str], name: str) -> str:
    """Return the lowercased, trimmed value of ``name`` (default ``fake``)."""
    value = env.get(name)
    if value is None or not value.strip():
        return DEFAULT_PROVIDER
    return value.strip().lower()


def _require(env: Mapping[str, str], name: str, provider: str, hint: str) -> str:
    value = env.get(name)
    if value is None or not value.strip():
        raise ValueError(
            f"O provedor '{provider}' foi selecionado, mas a variável de "
            f"ambiente {name} não está definida. {hint}"
        )
    return value.strip()


def _optional_float(env: Mapping[str, str], name: str) -> float | None:
    value = env.get(name)
    if value is None or not value.strip():
        return None
    try:
        return float(value.strip())
    except ValueError as exc:
        raise ValueError(
            f"O valor da variável {name} ('{value}') não é um número válido."
        ) from exc


def _optional_int(env: Mapping[str, str], name: str) -> int | None:
    value = env.get(name)
    if value is None or not value.strip():
        return None
    try:
        return int(value.strip())
    except ValueError as exc:
        raise ValueError(
            f"O valor da variável {name} ('{value}') não é um inteiro válido."
        ) from exc


def build_llm_provider(env: Mapping[str, str] | None = None) -> LlmProvider:
    """Build the LLM provider selected by the environment.

    Args:
        env: Mapping to read variables from (defaults to :data:`os.environ`).

    Returns:
        The configured :class:`LlmProvider` (``FakeLlmProvider`` by default).

    Raises:
        ValueError: A real provider was requested but its API key is missing.
        RuntimeError: A real provider was requested but its SDK is not installed.
    """
    env = _resolve_env(env)
    provider = _selection(env, ENV_LLM_PROVIDER)

    if provider == "fake":
        return FakeLlmProvider()

    if provider == "openai":
        from app.providers.openai_provider import (
            DEFAULT_OPENAI_LLM_MODEL,
            OpenAiLlmProvider,
        )

        api_key = _require(
            env,
            ENV_OPENAI_API_KEY,
            "openai",
            "Defina OPENAI_API_KEY com sua chave da OpenAI.",
        )
        model = env.get(ENV_LLM_MODEL, "").strip() or DEFAULT_OPENAI_LLM_MODEL
        base_url = env.get(ENV_OPENAI_BASE_URL, "").strip() or None
        temperature = _optional_float(env, ENV_LLM_TEMPERATURE)
        max_tokens = _optional_int(env, ENV_LLM_MAX_TOKENS)
        kwargs: dict[str, object] = {
            "api_key": api_key,
            "model": model,
            "base_url": base_url,
        }
        if temperature is not None:
            kwargs["temperature"] = temperature
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens
        return OpenAiLlmProvider(**kwargs)

    if provider == "anthropic":
        from app.providers.anthropic_provider import (
            DEFAULT_ANTHROPIC_LLM_MODEL,
            AnthropicLlmProvider,
        )

        api_key = _require(
            env,
            ENV_ANTHROPIC_API_KEY,
            "anthropic",
            "Defina ANTHROPIC_API_KEY com sua chave da Anthropic (Claude).",
        )
        model = env.get(ENV_LLM_MODEL, "").strip() or DEFAULT_ANTHROPIC_LLM_MODEL
        temperature = _optional_float(env, ENV_LLM_TEMPERATURE)
        max_tokens = _optional_int(env, ENV_LLM_MAX_TOKENS)
        kwargs = {"api_key": api_key, "model": model}
        if temperature is not None:
            kwargs["temperature"] = temperature
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens
        return AnthropicLlmProvider(**kwargs)

    raise ValueError(
        f"Valor inválido para {ENV_LLM_PROVIDER}: '{provider}'. "
        "Valores aceitos: 'fake', 'openai', 'anthropic'."
    )


def build_embedding_provider(env: Mapping[str, str] | None = None) -> EmbeddingProvider:
    """Build the embedding provider selected by the environment.

    Args:
        env: Mapping to read variables from (defaults to :data:`os.environ`).

    Returns:
        The configured :class:`EmbeddingProvider` (``FakeEmbeddingProvider`` by
        default).

    Raises:
        ValueError: A real provider was requested but its API key is missing, or
            an unsupported provider was selected (e.g. ``anthropic``).
        RuntimeError: A real provider was requested but its SDK is not installed.
    """
    env = _resolve_env(env)
    provider = _selection(env, ENV_EMBEDDING_PROVIDER)

    if provider == "fake":
        return FakeEmbeddingProvider()

    if provider == "openai":
        from app.providers.openai_provider import (
            DEFAULT_OPENAI_EMBEDDING_MODEL,
            OpenAiEmbeddingProvider,
        )

        api_key = _require(
            env,
            ENV_OPENAI_API_KEY,
            "openai",
            "Defina OPENAI_API_KEY com sua chave da OpenAI.",
        )
        model = env.get(ENV_EMBEDDING_MODEL, "").strip() or DEFAULT_OPENAI_EMBEDDING_MODEL
        base_url = env.get(ENV_OPENAI_BASE_URL, "").strip() or None
        return OpenAiEmbeddingProvider(api_key=api_key, model=model, base_url=base_url)

    if provider == "anthropic":
        raise ValueError(
            "O provedor de embeddings 'anthropic' não existe: a Anthropic "
            "(Claude) não oferece API de embeddings. Use "
            f"{ENV_EMBEDDING_PROVIDER}=openai (ou 'fake') para os embeddings."
        )

    raise ValueError(
        f"Valor inválido para {ENV_EMBEDDING_PROVIDER}: '{provider}'. "
        "Valores aceitos: 'fake', 'openai'."
    )


__all__ = [
    "ENV_LLM_PROVIDER",
    "ENV_LLM_MODEL",
    "ENV_LLM_MAX_TOKENS",
    "ENV_LLM_TEMPERATURE",
    "ENV_EMBEDDING_PROVIDER",
    "ENV_EMBEDDING_MODEL",
    "ENV_OPENAI_API_KEY",
    "ENV_OPENAI_BASE_URL",
    "ENV_ANTHROPIC_API_KEY",
    "DEFAULT_PROVIDER",
    "build_llm_provider",
    "build_embedding_provider",
]
