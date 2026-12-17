"""Tests for the environment-driven provider factory.

These tests exercise the selection and validation logic of
``app.providers.factory`` **without any network call**. The ``env`` mapping is
always passed explicitly, so the real ``os.environ`` is never touched and the
tests are deterministic.

For the real providers we only assert selection/validation and clear error
messages; where the SDKs may or may not be installed in the environment, the
tests simulate a missing SDK via ``monkeypatch`` on ``builtins.__import__``
rather than depending on install state.
"""

from __future__ import annotations

import builtins

import pytest

from app.providers import factory
from app.providers.fakes import FakeEmbeddingProvider, FakeLlmProvider

# --- Default / fake selection ----------------------------------------------


def test_llm_defaults_to_fake_when_env_empty() -> None:
    provider = factory.build_llm_provider(env={})
    assert isinstance(provider, FakeLlmProvider)


def test_embedding_defaults_to_fake_when_env_empty() -> None:
    provider = factory.build_embedding_provider(env={})
    assert isinstance(provider, FakeEmbeddingProvider)


def test_llm_explicit_fake() -> None:
    provider = factory.build_llm_provider(env={factory.ENV_LLM_PROVIDER: "fake"})
    assert isinstance(provider, FakeLlmProvider)


def test_embedding_explicit_fake() -> None:
    provider = factory.build_embedding_provider(
        env={factory.ENV_EMBEDDING_PROVIDER: "fake"}
    )
    assert isinstance(provider, FakeEmbeddingProvider)


def test_blank_value_falls_back_to_fake() -> None:
    provider = factory.build_llm_provider(env={factory.ENV_LLM_PROVIDER: "   "})
    assert isinstance(provider, FakeLlmProvider)


def test_selection_is_case_insensitive() -> None:
    provider = factory.build_llm_provider(env={factory.ENV_LLM_PROVIDER: "FAKE"})
    assert isinstance(provider, FakeLlmProvider)


# --- Missing API key errors -------------------------------------------------


def test_openai_llm_without_key_raises_clear_error() -> None:
    with pytest.raises(ValueError) as exc:
        factory.build_llm_provider(env={factory.ENV_LLM_PROVIDER: "openai"})
    assert factory.ENV_OPENAI_API_KEY in str(exc.value)


def test_anthropic_llm_without_key_raises_clear_error() -> None:
    with pytest.raises(ValueError) as exc:
        factory.build_llm_provider(env={factory.ENV_LLM_PROVIDER: "anthropic"})
    assert factory.ENV_ANTHROPIC_API_KEY in str(exc.value)


def test_openai_embedding_without_key_raises_clear_error() -> None:
    with pytest.raises(ValueError) as exc:
        factory.build_embedding_provider(
            env={factory.ENV_EMBEDDING_PROVIDER: "openai"}
        )
    assert factory.ENV_OPENAI_API_KEY in str(exc.value)


# --- Invalid / unsupported selections --------------------------------------


def test_invalid_llm_provider_raises() -> None:
    with pytest.raises(ValueError) as exc:
        factory.build_llm_provider(env={factory.ENV_LLM_PROVIDER: "bogus"})
    assert "bogus" in str(exc.value)


def test_anthropic_embedding_is_unsupported() -> None:
    with pytest.raises(ValueError) as exc:
        factory.build_embedding_provider(
            env={factory.ENV_EMBEDDING_PROVIDER: "anthropic"}
        )
    message = str(exc.value)
    assert "anthropic" in message.lower()
    assert "embeddings" in message.lower()


def test_invalid_embedding_provider_raises() -> None:
    with pytest.raises(ValueError) as exc:
        factory.build_embedding_provider(
            env={factory.ENV_EMBEDDING_PROVIDER: "bogus"}
        )
    assert "bogus" in str(exc.value)


# --- Bad numeric options ----------------------------------------------------


def test_invalid_temperature_raises_clear_error() -> None:
    env = {
        factory.ENV_LLM_PROVIDER: "openai",
        factory.ENV_OPENAI_API_KEY: "sk-test",
        factory.ENV_LLM_TEMPERATURE: "not-a-number",
    }
    with pytest.raises(ValueError) as exc:
        factory.build_llm_provider(env=env)
    assert factory.ENV_LLM_TEMPERATURE in str(exc.value)


def test_invalid_max_tokens_raises_clear_error() -> None:
    env = {
        factory.ENV_LLM_PROVIDER: "anthropic",
        factory.ENV_ANTHROPIC_API_KEY: "sk-test",
        factory.ENV_LLM_MAX_TOKENS: "lots",
    }
    with pytest.raises(ValueError) as exc:
        factory.build_llm_provider(env=env)
    assert factory.ENV_LLM_MAX_TOKENS in str(exc.value)


# --- Missing SDK errors (simulated, no network) -----------------------------


def _block_import(monkeypatch: pytest.MonkeyPatch, blocked: str) -> None:
    """Make ``import <blocked>`` raise ImportError, leaving other imports intact."""
    real_import = builtins.__import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):  # noqa: A002
        if name == blocked or name.startswith(blocked + "."):
            raise ImportError(f"No module named {blocked!r} (simulated)")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", fake_import)


def test_openai_llm_missing_sdk_raises_clear_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _block_import(monkeypatch, "openai")
    env = {
        factory.ENV_LLM_PROVIDER: "openai",
        factory.ENV_OPENAI_API_KEY: "sk-test",
    }
    with pytest.raises(RuntimeError) as exc:
        factory.build_llm_provider(env=env)
    assert "openai" in str(exc.value).lower()


def test_anthropic_llm_missing_sdk_raises_clear_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _block_import(monkeypatch, "anthropic")
    env = {
        factory.ENV_LLM_PROVIDER: "anthropic",
        factory.ENV_ANTHROPIC_API_KEY: "sk-test",
    }
    with pytest.raises(RuntimeError) as exc:
        factory.build_llm_provider(env=env)
    assert "anthropic" in str(exc.value).lower()


def test_openai_embedding_missing_sdk_raises_clear_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _block_import(monkeypatch, "openai")
    env = {
        factory.ENV_EMBEDDING_PROVIDER: "openai",
        factory.ENV_OPENAI_API_KEY: "sk-test",
    }
    with pytest.raises(RuntimeError) as exc:
        factory.build_embedding_provider(env=env)
    assert "openai" in str(exc.value).lower()
