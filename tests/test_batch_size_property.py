"""Property-based tests for batch-size validation (task 4.3).

Feature: ai-wiki, Property 2: Limite de tamanho do lote.

Design statement (design.md "Correctness Properties", Property 2):
    Para qualquer quantidade n de arquivos em uma operação de upload, a
    operação SHALL ser aceita se e somente se 1 <= n <= 20; caso contrário
    SHALL ser rejeitada com a mensagem de limite correspondente (lote vazio ou
    acima de 20).

The logic under test is ``validate_batch_size`` (app/services/upload.py): it
returns ``None`` (accepts) when the batch size is within range and raises
``BatchSizeError`` carrying the specific ``RejectionRule`` otherwise
(``BATCH_EMPTY`` for n <= 0, ``BATCH_TOO_LARGE`` for n > MAX_FILES_PER_BATCH).
"""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.constants import MAX_FILES_PER_BATCH
from app.services.upload import BatchSizeError, RejectionRule, validate_batch_size

# --------------------------------------------------------------------------- #
# Generators
# --------------------------------------------------------------------------- #
# An arbitrary batch count spanning well below the empty boundary (negative
# counts are guarded as empty) up to comfortably above the upper limit, so the
# "if and only if" is exercised on both sides of both boundaries.
_batch_counts = st.integers(min_value=-5, max_value=MAX_FILES_PER_BATCH + 20)


# --------------------------------------------------------------------------- #
# Property 2: Limite de tamanho do lote
# --------------------------------------------------------------------------- #
@given(n=_batch_counts)
def test_batch_size_accepted_iff_within_range(n):
    """Feature: ai-wiki, Property 2: Limite de tamanho do lote.

    For an arbitrary batch count n, validation accepts (does not raise) if and
    only if 1 <= n <= MAX_FILES_PER_BATCH; otherwise it rejects with the rule
    matching the violated boundary.
    """
    within_range = 1 <= n <= MAX_FILES_PER_BATCH

    if within_range:
        # Accepted: returns None and raises nothing.
        assert validate_batch_size(n) is None
    else:
        with pytest.raises(BatchSizeError) as exc_info:
            validate_batch_size(n)

        error = exc_info.value
        if n <= 0:
            assert error.rule == RejectionRule.BATCH_EMPTY
        else:
            assert error.rule == RejectionRule.BATCH_TOO_LARGE
        # A rejection always carries a user-facing limit message.
        assert error.message
        assert str(error) == error.message
