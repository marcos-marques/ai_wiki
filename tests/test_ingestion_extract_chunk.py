"""Unit tests for Servico_Ingestao text extraction and chunking (task 8.1).

Covers:
- ``chunk_text``: text shorter than the limit (single chunk), longer than the
  limit (multiple chunks, each <= limit, concatenation reconstructs the
  original) and empty text (no chunks).
- ``extract_text``: TXT/MD direct decode, CSV parsing, and (when the optional
  dependencies are available) small PDF/DOCX samples generated in-test.
- Failure path: unsupported type and empty/whitespace-only extraction.

The chunking property test (Property 5) is task 8.2 and is intentionally NOT
implemented here.

_Requirements: 2.1, 2.2, 2.6_
"""

from __future__ import annotations

import io

import pytest

from app.constants import MAX_CHUNK_CHARS
from app.services.ingestion import (
    EmptyExtractionError,
    ExtractionError,
    chunk_text,
    extract_text,
)


# --------------------------------------------------------------------------- #
# chunk_text
# --------------------------------------------------------------------------- #
def test_chunk_text_shorter_than_limit_returns_single_chunk():
    text = "conteúdo curto"
    chunks = chunk_text(text)
    assert chunks == [text]
    assert len(chunks) == 1
    assert len(chunks[0]) <= MAX_CHUNK_CHARS


def test_chunk_text_exactly_at_limit_returns_single_chunk():
    text = "a" * MAX_CHUNK_CHARS
    chunks = chunk_text(text)
    assert chunks == [text]
    assert len(chunks[0]) == MAX_CHUNK_CHARS


def test_chunk_text_longer_than_limit_splits_into_bounded_chunks():
    text = "b" * (MAX_CHUNK_CHARS * 2 + 137)
    chunks = chunk_text(text)

    # More than one chunk, every chunk within the limit.
    assert len(chunks) == 3
    assert all(len(chunk) <= MAX_CHUNK_CHARS for chunk in chunks)
    # Lossless and duplication-free: ordered concat reconstructs the original.
    assert "".join(chunks) == text


def test_chunk_text_empty_returns_no_chunks():
    assert chunk_text("") == []


def test_chunk_text_reconstructs_multibyte_text_without_breaking_codepoints():
    # Each emoji is a single codepoint; slicing must never split one.
    text = "😀" * (MAX_CHUNK_CHARS + 50)
    chunks = chunk_text(text)
    assert all(len(chunk) <= MAX_CHUNK_CHARS for chunk in chunks)
    assert "".join(chunks) == text
    # No replacement/garbage characters introduced.
    assert set("".join(chunks)) == {"😀"}


def test_chunk_text_rejects_non_positive_limit():
    with pytest.raises(ValueError):
        chunk_text("abc", max_chars=0)


# --------------------------------------------------------------------------- #
# extract_text — TXT / MD (direct decode)
# --------------------------------------------------------------------------- #
def test_extract_text_txt_direct_decode_utf8():
    content = "Olá, mundo!\nSegunda linha.".encode("utf-8")
    assert extract_text(content, "txt") == "Olá, mundo!\nSegunda linha."


def test_extract_text_md_direct_decode():
    content = "# Título\n\nParágrafo com **negrito**.".encode("utf-8")
    assert extract_text(content, "md") == "# Título\n\nParágrafo com **negrito**."


def test_extract_text_falls_back_when_not_utf8():
    # Latin-1 encoded bytes that are invalid UTF-8; must decode via fallback.
    content = "café".encode("latin-1")
    text = extract_text(content, "txt")
    assert "caf" in text  # decoded without raising


def test_extract_text_type_is_case_insensitive_and_dot_tolerant():
    content = b"hello"
    assert extract_text(content, "TXT") == "hello"
    assert extract_text(content, ".txt") == "hello"


# --------------------------------------------------------------------------- #
# extract_text — CSV
# --------------------------------------------------------------------------- #
def test_extract_text_csv_concatenates_rows_readably():
    content = "nome,idade\nAna,30\nBruno,25".encode("utf-8")
    text = extract_text(content, "csv")
    lines = text.split("\n")
    assert lines[0] == "nome\tidade"
    assert lines[1] == "Ana\t30"
    assert lines[2] == "Bruno\t25"


def test_extract_text_csv_handles_quoted_fields_with_commas():
    content = 'campo,descricao\n"a,b","com, virgula"'.encode("utf-8")
    text = extract_text(content, "csv")
    lines = text.split("\n")
    assert lines[1] == "a,b\tcom, virgula"


# --------------------------------------------------------------------------- #
# extract_text — failure path (R2.6)
# --------------------------------------------------------------------------- #
def test_extract_text_unsupported_type_raises():
    with pytest.raises(ExtractionError):
        extract_text(b"data", "xlsx")


def test_extract_text_empty_content_raises_empty_extraction():
    with pytest.raises(EmptyExtractionError):
        extract_text(b"", "txt")


def test_extract_text_whitespace_only_raises_empty_extraction():
    with pytest.raises(EmptyExtractionError):
        extract_text("   \n\t  ".encode("utf-8"), "txt")


def test_empty_extraction_error_is_extraction_error():
    # ingest (task 8.4) catches ExtractionError; the empty case must qualify.
    assert issubclass(EmptyExtractionError, ExtractionError)


# --------------------------------------------------------------------------- #
# extract_text — PDF / DOCX (small samples generated in-test)
# --------------------------------------------------------------------------- #
def _make_pdf_bytes(text: str) -> bytes:
    reportlab = pytest.importorskip(
        "reportlab", reason="reportlab not available to synthesize a PDF"
    )
    from reportlab.pdfgen import canvas  # type: ignore

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer)
    pdf.drawString(72, 720, text)
    pdf.save()
    return buffer.getvalue()


def test_extract_text_pdf_reads_embedded_text():
    pytest.importorskip("pypdf", reason="pypdf not installed")
    sample = "Texto de amostra em PDF"
    try:
        content = _make_pdf_bytes(sample)
    except pytest.skip.Exception:
        raise
    text = extract_text(content, "pdf")
    assert "amostra" in text


def test_extract_text_docx_reads_paragraphs():
    docx = pytest.importorskip("docx", reason="python-docx not installed")

    buffer = io.BytesIO()
    document = docx.Document()
    document.add_paragraph("Primeiro parágrafo do DOCX.")
    document.add_paragraph("Segundo parágrafo.")
    document.save(buffer)

    text = extract_text(buffer.getvalue(), "docx")
    assert "Primeiro parágrafo do DOCX." in text
    assert "Segundo parágrafo." in text
