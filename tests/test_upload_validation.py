"""Unit tests for Servico_Upload validation building blocks.

Covers batch-size validation (1..20, R1.2/R1.3) and per-file validation in
strict precedence order formato → nome → tamanho (R1.4-R1.7, R1.10).
"""

from __future__ import annotations

import pytest

from app.constants import (
    MAX_FILE_SIZE_BYTES,
    MAX_FILENAME_LENGTH,
    MAX_FILES_PER_BATCH,
    SUPPORTED_TYPES,
)
from app.services.upload import (
    BatchSizeError,
    IncomingFile,
    RejectionRule,
    validate_batch_size,
    validate_file,
)


# --- batch-size validation (R1.2, R1.3) ------------------------------------- #


def test_empty_batch_is_rejected_with_selection_message():
    with pytest.raises(BatchSizeError) as exc:
        validate_batch_size(0)
    assert exc.value.rule is RejectionRule.BATCH_EMPTY
    assert "ao menos um arquivo deve ser selecionado" in exc.value.message


def test_batch_over_limit_is_rejected_with_limit_message():
    with pytest.raises(BatchSizeError) as exc:
        validate_batch_size(MAX_FILES_PER_BATCH + 1)
    assert exc.value.rule is RejectionRule.BATCH_TOO_LARGE
    assert str(MAX_FILES_PER_BATCH) in exc.value.message


def test_batch_at_lower_bound_is_valid():
    validate_batch_size(1)  # must not raise


def test_batch_at_upper_bound_is_valid():
    validate_batch_size(MAX_FILES_PER_BATCH)  # must not raise


# --- per-file: accepted formats (R1.4, R1.10) ------------------------------- #


@pytest.mark.parametrize("ext", sorted(SUPPORTED_TYPES))
def test_supported_formats_are_accepted(ext: str):
    outcome = validate_file(IncomingFile(filename=f"doc.{ext}", size_bytes=10))
    assert outcome.accepted is True
    assert outcome.file_type == ext
    assert outcome.rule is None


def test_extension_is_normalized_case_insensitively():
    outcome = validate_file(IncomingFile(filename="REPORT.PDF", size_bytes=10))
    assert outcome.accepted is True
    assert outcome.file_type == "pdf"


# --- per-file: format rejection (R1.5) -------------------------------------- #


def test_unsupported_format_is_rejected_with_accepted_formats_message():
    outcome = validate_file(IncomingFile(filename="virus.exe", size_bytes=10))
    assert outcome.accepted is False
    assert outcome.rule is RejectionRule.UNSUPPORTED_FORMAT
    for ext in SUPPORTED_TYPES:
        assert ext in outcome.reason


def test_file_without_extension_is_rejected_as_unsupported():
    outcome = validate_file(IncomingFile(filename="README", size_bytes=10))
    assert outcome.accepted is False
    assert outcome.rule is RejectionRule.UNSUPPORTED_FORMAT


# --- per-file: filename length rejection (R1.6) ----------------------------- #


def test_filename_over_255_is_rejected_with_name_limit_message():
    long_name = "a" * (MAX_FILENAME_LENGTH + 1 - len(".txt")) + ".txt"
    assert len(long_name) > MAX_FILENAME_LENGTH
    outcome = validate_file(IncomingFile(filename=long_name, size_bytes=10))
    assert outcome.accepted is False
    assert outcome.rule is RejectionRule.FILENAME_TOO_LONG
    assert str(MAX_FILENAME_LENGTH) in outcome.reason


def test_filename_exactly_255_is_accepted():
    name = "a" * (MAX_FILENAME_LENGTH - len(".txt")) + ".txt"
    assert len(name) == MAX_FILENAME_LENGTH
    outcome = validate_file(IncomingFile(filename=name, size_bytes=10))
    assert outcome.accepted is True


# --- per-file: size rejection (R1.7) ---------------------------------------- #


def test_file_over_50mb_is_rejected_with_size_limit_message():
    outcome = validate_file(
        IncomingFile(filename="big.pdf", size_bytes=MAX_FILE_SIZE_BYTES + 1)
    )
    assert outcome.accepted is False
    assert outcome.rule is RejectionRule.FILE_TOO_LARGE


def test_file_exactly_50mb_is_accepted():
    outcome = validate_file(
        IncomingFile(filename="big.pdf", size_bytes=MAX_FILE_SIZE_BYTES)
    )
    assert outcome.accepted is True


def test_content_length_overrides_declared_size():
    # Declared size is small but actual content exceeds the limit.
    outcome = validate_file(
        IncomingFile(
            filename="lie.txt",
            size_bytes=1,
            content=b"x" * (MAX_FILE_SIZE_BYTES + 1),
        )
    )
    assert outcome.accepted is False
    assert outcome.rule is RejectionRule.FILE_TOO_LARGE


# --- precedence: formato → nome → tamanho (R1.4-R1.7) ----------------------- #


def test_format_takes_precedence_over_size():
    # Unsupported format AND oversized → reported as format error.
    outcome = validate_file(
        IncomingFile(filename="huge.exe", size_bytes=MAX_FILE_SIZE_BYTES + 1)
    )
    assert outcome.rule is RejectionRule.UNSUPPORTED_FORMAT


def test_format_takes_precedence_over_filename_length():
    # Unsupported format AND name too long → reported as format error.
    long_bad = "a" * (MAX_FILENAME_LENGTH + 1) + ".exe"
    outcome = validate_file(IncomingFile(filename=long_bad, size_bytes=10))
    assert outcome.rule is RejectionRule.UNSUPPORTED_FORMAT


def test_filename_takes_precedence_over_size():
    # Supported format, name too long AND oversized → reported as name error.
    long_name = "a" * (MAX_FILENAME_LENGTH + 1) + ".pdf"
    outcome = validate_file(
        IncomingFile(filename=long_name, size_bytes=MAX_FILE_SIZE_BYTES + 1)
    )
    assert outcome.rule is RejectionRule.FILENAME_TOO_LONG
