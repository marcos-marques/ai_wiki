"""Tests for the ``max_tokens`` → ``max_completion_tokens`` fallback.

Newer OpenAI models (o-series and newer chat models) renamed the token-limit
parameter from ``max_tokens`` to ``max_completion_tokens`` in the chat
completions API. :meth:`OpenAiLlmProvider._create_chat_completion` must attempt
``max_tokens`` first (for older models like gpt-4o-mini) and only retry with
``max_completion_tokens`` when the API rejects the request specifically for that
reason. Unrelated errors (auth, unknown model) must NOT be swallowed.

No network is involved: we monkeypatch ``_import_openai`` to hand the provider a
fake SDK whose fake client records every ``chat.completions.create`` call.
"""

from __future__ import annotations

import types
from typing import Any

import pytest

import app.providers.openai_provider as provider_mod
from app.providers.openai_provider import OpenAiLlmProvider

# The exact production error message reported by the OpenAI API.
_REAL_400 = (
    "Error code: 400 - Unsupported parameter: 'max_tokens' is not supported "
    "with this model. Use 'max_completion_tokens' instead."
)


class _FakeMessage:
    def __init__(self, content: str) -> None:
        self.content = content


class _FakeChoice:
    def __init__(self, content: str) -> None:
        self.message = _FakeMessage(content)


class _FakeResponse:
    def __init__(self, content: str) -> None:
        self.choices = [_FakeChoice(content)]


class _FakeCompletions:
    """Records calls and drives the create() behavior from a script."""

    def __init__(self, behavior) -> None:
        self._behavior = behavior
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any):
        self.calls.append(kwargs)
        return self._behavior(len(self.calls), kwargs)


class _FakeChat:
    def __init__(self, completions: _FakeCompletions) -> None:
        self.completions = completions


class _FakeClient:
    def __init__(self, behavior) -> None:
        self.chat = _FakeChat(_FakeCompletions(behavior))


def _install_fake_sdk(monkeypatch: pytest.MonkeyPatch, behavior) -> _FakeClient:
    """Make the provider use a fake ``openai`` SDK and return the fake client."""
    client = _FakeClient(behavior)

    def _fake_openai_ctor(**_kwargs: Any) -> _FakeClient:
        return client

    fake_openai = types.SimpleNamespace(OpenAI=_fake_openai_ctor)
    monkeypatch.setattr(provider_mod, "_import_openai", lambda: fake_openai)
    return client


def test_retries_with_max_completion_tokens_when_max_tokens_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def behavior(call_number: int, kwargs: dict[str, Any]):
        if call_number == 1:
            # First attempt must send max_tokens; simulate the real 400.
            assert "max_tokens" in kwargs
            raise Exception(_REAL_400)
        # Retry must send max_completion_tokens and NOT max_tokens.
        assert "max_completion_tokens" in kwargs
        assert "max_tokens" not in kwargs
        return _FakeResponse("resposta ok")

    client = _install_fake_sdk(monkeypatch, behavior)
    provider = OpenAiLlmProvider(api_key="k", model="o3-mini", max_tokens=256)

    answer = provider.generate_answer("q", "ctx", "")

    assert answer == "resposta ok"
    calls = client.chat.completions.calls
    assert len(calls) == 2
    # First attempt used max_tokens.
    assert calls[0]["max_tokens"] == 256
    assert "max_completion_tokens" not in calls[0]
    # Retry used max_completion_tokens.
    assert calls[1]["max_completion_tokens"] == 256
    assert "max_tokens" not in calls[1]
    # Same model and messages on both calls.
    assert calls[0]["model"] == calls[1]["model"] == "o3-mini"
    assert calls[0]["messages"] == calls[1]["messages"]


def test_no_retry_when_max_tokens_supported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def behavior(call_number: int, kwargs: dict[str, Any]):
        # Older model: max_tokens works on the first try.
        assert "max_tokens" in kwargs
        return _FakeResponse("resposta antiga")

    client = _install_fake_sdk(monkeypatch, behavior)
    provider = OpenAiLlmProvider(api_key="k", model="gpt-4o-mini", max_tokens=128)

    answer = provider.generate_answer("q", "ctx", "")

    assert answer == "resposta antiga"
    calls = client.chat.completions.calls
    assert len(calls) == 1
    assert calls[0]["max_tokens"] == 128


def test_unrelated_error_is_not_swallowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def behavior(call_number: int, kwargs: dict[str, Any]):
        raise Exception("Error code: 401 - invalid api key")

    client = _install_fake_sdk(monkeypatch, behavior)
    provider = OpenAiLlmProvider(api_key="k", model="gpt-4o-mini", max_tokens=128)

    with pytest.raises(Exception, match="invalid api key"):
        provider.generate_answer("q", "ctx", "")

    # No retry attempted for unrelated errors.
    assert len(client.chat.completions.calls) == 1


# The exact production error message reported by the OpenAI API for temperature.
_REAL_TEMPERATURE_400 = (
    "Error code: 400 - Unsupported value: 'temperature' does not support 0.5 "
    "with this model. Only the default (1) value is supported."
)


def test_retries_without_temperature_when_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def behavior(call_number: int, kwargs: dict[str, Any]):
        if call_number == 1:
            # First attempt must send temperature; simulate the real 400.
            assert "temperature" in kwargs
            raise Exception(_REAL_TEMPERATURE_400)
        # Retry must NOT include temperature (model default applies).
        assert "temperature" not in kwargs
        return _FakeResponse("ok temp")

    client = _install_fake_sdk(monkeypatch, behavior)
    # max_tokens=None so only temperature is in play.
    provider = OpenAiLlmProvider(api_key="k", model="o3-mini", max_tokens=None)

    answer = provider.generate_answer("q", "ctx", "")

    assert answer == "ok temp"
    calls = client.chat.completions.calls
    assert len(calls) == 2
    # First attempt carried temperature; retry dropped it.
    assert "temperature" in calls[0]
    assert "temperature" not in calls[1]
    # Model and messages unchanged across both calls.
    assert calls[0]["model"] == calls[1]["model"] == "o3-mini"
    assert calls[0]["messages"] == calls[1]["messages"]


def test_retries_dropping_both_max_tokens_and_temperature(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def behavior(call_number: int, kwargs: dict[str, Any]):
        # Reject based on which offending key is present so ordering is
        # deterministic regardless of retry sequence.
        if "max_tokens" in kwargs:
            raise Exception(_REAL_400)
        if "temperature" in kwargs:
            raise Exception(_REAL_TEMPERATURE_400)
        # Neither offending key remains: succeed.
        return _FakeResponse("ok both")

    client = _install_fake_sdk(monkeypatch, behavior)
    provider = OpenAiLlmProvider(api_key="k", model="o3-mini", max_tokens=256)

    answer = provider.generate_answer("q", "ctx", "")

    assert answer == "ok both"
    calls = client.chat.completions.calls
    final = calls[-1]
    # Final successful call has the renamed token param and neither offender.
    assert final["max_completion_tokens"] == 256
    assert "temperature" not in final
    assert "max_tokens" not in final


def test_bounded_attempts_do_not_loop_forever(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def behavior(call_number: int, kwargs: dict[str, Any]):
        # Always raise a temperature-signature error, even after it is dropped,
        # to prove the retry loop is bounded and eventually re-raises.
        raise Exception(_REAL_TEMPERATURE_400)

    client = _install_fake_sdk(monkeypatch, behavior)
    provider = OpenAiLlmProvider(api_key="k", model="o3-mini", max_tokens=None)

    with pytest.raises(Exception, match="does not support"):
        provider.generate_answer("q", "ctx", "")

    # A small, bounded number of attempts (never an unbounded loop).
    assert len(client.chat.completions.calls) <= 5
