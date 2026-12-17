"""Property-based tests for per-file validation precedence (task 4.2).

Feature: ai-wiki, Property 1: Validação de arquivo por precedência.

Design statement (design.md, Correctness Properties):
    *Para qualquer* arquivo com tipo, nome e tamanho arbitrários, a validação
    SHALL aceitá-lo se e somente se o tipo pertence a Fonte_Suportada E o nome
    tem no máximo 255 caracteres E o tamanho é no máximo 50 MB; quando
    rejeitado, o motivo retornado SHALL corresponder à primeira regra violada
    na ordem de precedência formato → nome → tamanho.

The generators intentionally cover the whole input space: supported *and*
unsupported extensions, filenames on both sides of the 255-char limit, and
sizes on both sides of the 50 MB limit — including files that violate several
rules at once, which is where the precedence order actually matters.
"""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from app.constants import (
    MAX_FILE_SIZE_BYTES,
    MAX_FILENAME_LENGTH,
    SUPPORTED_TYPES,
)
from app.services.upload import IncomingFile, RejectionRule, validate_file

# --------------------------------------------------------------------------- #
# Generators
# --------------------------------------------------------------------------- #
# A handful of extensions inside and outside the supported set, plus the empty
# extension (files with no dot / trailing dot), so both branches of the format
# rule are exercised.
_SUPPORTED = sorted(SUPPORTED_TYPES)
_UNSUPPORTED = ["exe", "png", "zip", "json", "html", ""]


def _extensions() -> st.SearchStrategy[str]:
    return st.sampled_from(_SUPPORTED + _UNSUPPORTED)


@st.composite
def incoming_files(draw) -> IncomingFile:
    """An arbitrary file with an arbitrary extension, name length and size.

    The filename is built as ``<stem>.<ext>`` (or a bare ``<stem>`` when the
    drawn extension is empty), with the stem length chosen to land on either
    side of the 255-char limit. The declared size is chosen to land on either
    side of the 50 MB limit. ``content`` is left ``None`` so ``size_bytes`` is
    authoritative (validating the declared-size path).
    """
    ext = draw(_extensions())
    # Stem length spans below, at and above the filename limit.
    stem_len = draw(st.integers(min_value=1, max_value=MAX_FILENAME_LENGTH + 20))
    stem = "a" * stem_len
    filename = f"{stem}.{ext}" if ext else stem
    # Size spans below, at and above the byte limit.
    size = draw(
        st.integers(min_value=0, max_value=MAX_FILE_SIZE_BYTES + 1_000_000)
    )
    return IncomingFile(filename=filename, size_bytes=size)


def _is_supported(file: IncomingFile) -> bool:
    return file.extension in SUPPORTED_TYPES


def _name_ok(file: IncomingFile) -> bool:
    return len(file.filename) <= MAX_FILENAME_LENGTH


def _size_ok(file: IncomingFile) -> bool:
    return file.effective_size <= MAX_FILE_SIZE_BYTES


def _expected_rule(file: IncomingFile) -> RejectionRule | None:
    """The first rule violated in precedence order formato → nome → tamanho.

    Independent re-derivation of the expected outcome from the raw fields, so
    the test does not just mirror the implementation's control flow.
    """
    if not _is_supported(file):
        return RejectionRule.UNSUPPORTED_FORMAT
    if not _name_ok(file):
        return RejectionRule.FILENAME_TOO_LONG
    if not _size_ok(file):
        return RejectionRule.FILE_TOO_LARGE
    return None


# --------------------------------------------------------------------------- #
# Property 1
# --------------------------------------------------------------------------- #
@given(file=incoming_files())
def test_accepts_iff_all_rules_satisfied(file):
    """Feature: ai-wiki, Property 1: Validação de arquivo por precedência.

    A file is accepted if and only if its type is a Fonte_Suportada AND its
    name is at most 255 characters AND its size is at most 50 MB.
    """
    outcome = validate_file(file)

    expected_accepted = _is_supported(file) and _name_ok(file) and _size_ok(file)
    assert outcome.accepted is expected_accepted


@given(file=incoming_files())
def test_rejection_reports_first_violated_rule_in_precedence_order(file):
    """Feature: ai-wiki, Property 1: Validação de arquivo por precedência.

    When rejected, the returned rule is the first one violated in the
    precedence order formato → nome → tamanho — so a file that is both an
    unsupported format and oversized is reported as a format error, etc.
    """
    outcome = validate_file(file)
    expected_rule = _expected_rule(file)

    if expected_rule is None:
        assert outcome.accepted is True
        assert outcome.rule is None
    else:
        assert outcome.accepted is False
        assert outcome.rule is expected_rule
        # A rejection always carries a user-facing reason (R1.5-R1.7).
        assert outcome.reason


@given(file=incoming_files())
def test_accepted_file_carries_normalized_file_type(file):
    """Feature: ai-wiki, Property 1: Validação de arquivo por precedência.

    An accepted file exposes its normalized (lowercased, dot-stripped) type,
    which is necessarily one of the supported types.
    """
    outcome = validate_file(file)

    if outcome.accepted:
        assert outcome.file_type == file.extension
        assert outcome.file_type in SUPPORTED_TYPES
        assert outcome.rule is None
