"""Property-based tests for the chunking invariant (task 8.2).

Feature: ai-wiki, Property 5: Invariante de chunking e cobertura.

Per design.md (Property 5, Requirements 2.2): *para qualquer* texto de entrada
não vazio, cada Chunk gerado tem no máximo 1000 caracteres, e a concatenação
ordenada dos Chunks reconstrói o texto original sem perda nem duplicação de
conteúdo.

The tests exercise :func:`app.services.ingestion.chunk_text` over arbitrary
text — including Unicode/multibyte codepoints, the empty string and inputs
larger than ``MAX_CHUNK_CHARS`` — asserting the size bound, the exact lossless
reconstruction and the coverage edge cases (non-empty text yields at least one
chunk; empty text yields an empty list).
"""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from app.constants import MAX_CHUNK_CHARS
from app.services.ingestion import chunk_text

# --------------------------------------------------------------------------- #
# Generators
# --------------------------------------------------------------------------- #
# Arbitrary text spanning the full Unicode range (including multibyte
# codepoints such as emoji and CJK), sized to comfortably cross several
# MAX_CHUNK_CHARS boundaries so the splitting logic is genuinely exercised.
_arbitrary_text = st.text(max_size=MAX_CHUNK_CHARS * 3 + 7)

# Text guaranteed to be larger than a single chunk, to exercise the
# multi-chunk path explicitly.
_large_text = st.text(min_size=MAX_CHUNK_CHARS + 1, max_size=MAX_CHUNK_CHARS * 3 + 7)


# --------------------------------------------------------------------------- #
# Property 5: chunking invariant and coverage
# --------------------------------------------------------------------------- #
@given(text=_arbitrary_text)
def test_chunk_size_and_lossless_reconstruction(text):
    """Feature: ai-wiki, Property 5: Invariante de chunking e cobertura.

    For arbitrary text (Unicode included), every chunk is at most
    ``MAX_CHUNK_CHARS`` characters and the ordered concatenation of the chunks
    reconstructs the original text exactly — no loss, no duplication.
    """
    chunks = chunk_text(text)

    # (a) size bound: every chunk fits within the limit.
    assert all(len(chunk) <= MAX_CHUNK_CHARS for chunk in chunks)

    # (b) lossless, duplication-free reconstruction.
    assert "".join(chunks) == text


@given(text=st.text(min_size=1, max_size=MAX_CHUNK_CHARS * 3 + 7))
def test_non_empty_text_yields_at_least_one_chunk(text):
    """Feature: ai-wiki, Property 5: Invariante de chunking e cobertura.

    Any non-empty text produces at least one chunk (coverage), and no chunk is
    empty — every character of the input is carried by exactly one chunk.
    """
    chunks = chunk_text(text)

    assert len(chunks) >= 1
    assert all(len(chunk) >= 1 for chunk in chunks)
    assert "".join(chunks) == text


@given(text=_large_text)
def test_large_text_is_split_into_full_then_remainder_chunks(text):
    """Feature: ai-wiki, Property 5: Invariante de chunking e cobertura.

    Text larger than the limit is split into more than one chunk, all but the
    last being exactly ``MAX_CHUNK_CHARS`` long, and the whole still
    reconstructs the original without loss or duplication.
    """
    chunks = chunk_text(text)

    assert len(chunks) >= 2
    # Every chunk but the last is a full-size fragment.
    assert all(len(chunk) == MAX_CHUNK_CHARS for chunk in chunks[:-1])
    assert 1 <= len(chunks[-1]) <= MAX_CHUNK_CHARS
    assert "".join(chunks) == text


def test_empty_text_yields_empty_list():
    """Feature: ai-wiki, Property 5: Invariante de chunking e cobertura.

    The empty-text edge case: no content means no chunks (an empty list), so
    the reconstruction ``"".join([]) == ""`` still holds trivially.
    """
    chunks = chunk_text("")

    assert chunks == []
    assert "".join(chunks) == ""
