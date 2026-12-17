"""Tests for the pluggable provider interfaces and their deterministic fakes.

Covers the contract of the abstract interfaces (they cannot be instantiated
directly) and the determinism guarantees of the fakes, which is what makes them
safe to use inside property-based tests.
"""

from __future__ import annotations

import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.providers import (
    CompiledKnowledge,
    EmbeddingProvider,
    FakeEmbeddingProvider,
    FakeLlmProvider,
    LlmProvider,
)


def test_abstract_providers_cannot_be_instantiated():
    with pytest.raises(TypeError):
        LlmProvider()  # type: ignore[abstract]
    with pytest.raises(TypeError):
        EmbeddingProvider()  # type: ignore[abstract]


def test_fakes_implement_the_interfaces():
    assert isinstance(FakeLlmProvider(), LlmProvider)
    assert isinstance(FakeEmbeddingProvider(), EmbeddingProvider)


# --- FakeEmbeddingProvider --------------------------------------------------


def test_embedding_has_configured_dimension():
    provider = FakeEmbeddingProvider(dimension=16)
    assert provider.dimension == 16
    assert len(provider.embed_text("hello")) == 16


def test_embedding_rejects_non_positive_dimension():
    with pytest.raises(ValueError):
        FakeEmbeddingProvider(dimension=0)


def test_embedding_is_deterministic_for_same_text():
    provider = FakeEmbeddingProvider()
    assert provider.embed_text("same text") == provider.embed_text("same text")


def test_embedding_differs_for_different_text():
    provider = FakeEmbeddingProvider()
    assert provider.embed_text("alpha") != provider.embed_text("beta")


def test_embedding_is_unit_normalized():
    provider = FakeEmbeddingProvider()
    vector = provider.embed_text("normalize me")
    norm = math.sqrt(sum(component * component for component in vector))
    assert math.isclose(norm, 1.0, rel_tol=1e-9)


def test_embed_texts_matches_individual_calls():
    provider = FakeEmbeddingProvider()
    texts = ["one", "two", "three"]
    assert provider.embed_texts(texts) == [provider.embed_text(t) for t in texts]


@given(st.text())
def test_embedding_determinism_property(text: str):
    # Two independent provider instances must agree, proving the vector depends
    # only on the input text (stable hash), not on process/instance state.
    assert FakeEmbeddingProvider().embed_text(text) == FakeEmbeddingProvider().embed_text(text)


# --- FakeLlmProvider --------------------------------------------------------


def test_compile_knowledge_produces_non_empty_topic():
    result = FakeLlmProvider().compile_knowledge("First line topic\nmore body")
    assert isinstance(result, CompiledKnowledge)
    assert result.topic == "First line topic"
    assert result.content == "First line topic\nmore body"


def test_compile_knowledge_handles_blank_text_deterministically():
    provider = FakeLlmProvider()
    first = provider.compile_knowledge("   \n  ")
    second = provider.compile_knowledge("   \n  ")
    assert first.topic == second.topic
    assert first.topic  # non-empty


def test_compile_knowledge_cross_links_existing_topics():
    existing = [CompiledKnowledge(title="Other", topic="Other", content="x")]
    result = FakeLlmProvider().compile_knowledge("New topic", existing_pages=existing)
    assert "Other" in result.related_topics


def test_generate_answer_includes_question_and_context():
    answer = FakeLlmProvider().generate_answer("What is X?", context="X is a thing")
    assert "What is X?" in answer
    assert "X is a thing" in answer


def test_generate_answer_is_deterministic():
    provider = FakeLlmProvider()
    a = provider.generate_answer("q", "ctx", history="h")
    b = provider.generate_answer("q", "ctx", history="h")
    assert a == b
