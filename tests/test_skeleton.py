"""Skeleton verification tests.

These confirm the project scaffold is wired correctly: imports resolve, the
FastAPI app builds, the storage layout can be created, and the Hypothesis
profile enforces the >=100 iterations minimum.
"""

from __future__ import annotations

from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from app import config
from app.main import create_app


def test_app_imports_and_builds():
    app = create_app()
    assert app.title == "IA Wiki"


def test_storage_layout_created(tmp_path: Path):
    base = tmp_path / "storage"
    config.ensure_storage_layout(base=base)

    assert (base / "raw").is_dir()
    assert (base / "wiki").is_dir()
    assert (base / "wiki" / "pages").is_dir()
    assert (base / "wiki" / "index.md").is_file()
    assert (base / "wiki" / "log.md").is_file()


def test_storage_layout_is_idempotent(tmp_path: Path):
    base = tmp_path / "storage"
    config.ensure_storage_layout(base=base)
    marker = base / "wiki" / "log.md"
    marker.write_text("preexisting log content", encoding="utf-8")

    # Running again must not clobber existing files.
    config.ensure_storage_layout(base=base)
    assert marker.read_text(encoding="utf-8") == "preexisting log content"


def test_hypothesis_profile_meets_minimum_iterations():
    assert settings().max_examples >= 100


@given(st.integers())
def test_property_harness_runs(n: int):
    # Confirms Hypothesis is wired and can drive a property with the profile.
    assert isinstance(n, int)
