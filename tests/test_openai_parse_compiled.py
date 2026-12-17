"""Tests for the defensive JSON parser used by the real LLM providers.

``_parse_compiled_knowledge`` turns a model's (possibly messy) text response
into a :class:`CompiledKnowledge`. It must never raise: malformed or missing
output degrades to a reasonable page derived from the source text. No network
is involved — the parser is a pure function.
"""

from __future__ import annotations

from app.providers.base import CompiledKnowledge
from app.providers.openai_provider import _parse_compiled_knowledge


def test_parses_well_formed_json() -> None:
    raw = (
        '{"title": "T", "topic": "Tópico", "content": "corpo", '
        '"related_topics": ["A", "B"], "summary": "resumo"}'
    )
    result = _parse_compiled_knowledge(raw, "texto de origem")
    assert isinstance(result, CompiledKnowledge)
    assert result.title == "T"
    assert result.topic == "Tópico"
    assert result.content == "corpo"
    assert result.related_topics == ["A", "B"]
    assert result.summary == "resumo"


def test_extracts_json_wrapped_in_prose_and_fences() -> None:
    raw = 'Claro! Aqui está:\n```json\n{"topic": "X", "content": "c"}\n```\nfim'
    result = _parse_compiled_knowledge(raw, "origem")
    assert result.topic == "X"
    assert result.content == "c"
    # Missing title falls back to the topic.
    assert result.title == "X"


def test_invalid_json_degrades_to_source_derived_page() -> None:
    result = _parse_compiled_knowledge("isto não é json", "Primeira linha\nresto")
    assert result.topic == "Primeira linha"
    assert result.content == "Primeira linha\nresto"
    assert result.related_topics == []
    assert result.summary  # non-empty fallback summary


def test_empty_response_degrades_gracefully() -> None:
    result = _parse_compiled_knowledge("", "conteúdo")
    assert result.topic == "conteúdo"
    assert result.content == "conteúdo"


def test_non_list_related_topics_is_ignored() -> None:
    raw = '{"topic": "X", "content": "c", "related_topics": "nao-e-lista"}'
    result = _parse_compiled_knowledge(raw, "origem")
    assert result.related_topics == []
