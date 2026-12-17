"""Smoke test for the supported source file types.

Confirms that SUPPORTED_TYPES advertises the full set of formats the upload
and ingestion pipeline must accept.

_Requirements: 1.10_
"""

from __future__ import annotations

import pytest

from app.constants import SUPPORTED_TYPES

EXPECTED_TYPES = ("pdf", "docx", "txt", "md", "csv")


@pytest.mark.parametrize("file_type", EXPECTED_TYPES)
def test_supported_types_contains_expected_format(file_type: str):
    assert file_type in SUPPORTED_TYPES


def test_supported_types_covers_full_expected_set():
    assert set(EXPECTED_TYPES) <= SUPPORTED_TYPES
