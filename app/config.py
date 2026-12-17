"""Central configuration for the IA Wiki backend.

Defines the local storage layout used by the FileStore (``storage/raw/``),
the WikiStore (``storage/wiki/`` with ``index.md``, ``log.md`` and
``pages/``) and the SQLite metadata database.
"""

from __future__ import annotations

from pathlib import Path

# Base storage directory (overridable via STORAGE_DIR env var at runtime).
BASE_DIR = Path(__file__).resolve().parent.parent
STORAGE_DIR = BASE_DIR / "storage"

# Raw immutable sources.
RAW_DIR = STORAGE_DIR / "raw"

# Wiki core (curated Markdown knowledge).
WIKI_DIR = STORAGE_DIR / "wiki"
WIKI_PAGES_DIR = WIKI_DIR / "pages"
WIKI_INDEX_PATH = WIKI_DIR / "index.md"
WIKI_LOG_PATH = WIKI_DIR / "log.md"

# Vector store (ChromaDB) persistence directory.
VECTOR_DIR = STORAGE_DIR / "vector"

# SQLite metadata database.
DB_PATH = STORAGE_DIR / "metadata.db"


def ensure_storage_layout(base: Path | None = None) -> None:
    """Create the storage directory skeleton if it does not exist.

    Idempotent: safe to call at startup on every run.
    """
    storage = STORAGE_DIR if base is None else base
    raw = storage / "raw"
    wiki = storage / "wiki"
    pages = wiki / "pages"
    vector = storage / "vector"

    for directory in (storage, raw, wiki, pages, vector):
        directory.mkdir(parents=True, exist_ok=True)

    index_path = wiki / "index.md"
    log_path = wiki / "log.md"
    if not index_path.exists():
        index_path.write_text("# Índice da Wiki\n\n", encoding="utf-8")
    if not log_path.exists():
        log_path.write_text("# Log de Operações\n\n", encoding="utf-8")
