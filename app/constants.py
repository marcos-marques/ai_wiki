"""Central domain constants for the IA Wiki backend.

These values are the single source of truth for the domain limits referenced
throughout the design (upload validation, ingestion, hybrid retrieval and
chat). They are intentionally plain module-level constants so they can be
imported cheaply by services, stores and tests.
"""

from __future__ import annotations

# --- Upload / file validation (Servico_Upload) -----------------------------

# Supported source file types (extensions without the leading dot).
SUPPORTED_TYPES: frozenset[str] = frozenset({"pdf", "docx", "txt", "md", "csv"})

# Batch limits and per-file constraints.
MAX_FILES_PER_BATCH: int = 20
MAX_FILENAME_LENGTH: int = 255
MAX_FILE_SIZE_BYTES: int = 50 * 1024 * 1024  # 50 MB

# --- Ingestion (Servico_Ingestao) ------------------------------------------

# Maximum characters per fallback chunk.
MAX_CHUNK_CHARS: int = 1000
# Per-document ingestion time budget.
INGESTION_TIMEOUT_SECONDS: int = 60

# --- Vector fallback retrieval (Base_de_Conhecimento) ----------------------

# Minimum normalized similarity score for a chunk to be eligible.
SIMILARITY_THRESHOLD: float = 0.7
# Maximum number of chunks returned by a fallback search.
TOP_K: int = 5

# --- Chat (Servico_Chat) ----------------------------------------------------

# Question length bounds (inclusive).
MIN_QUESTION_LENGTH: int = 1
MAX_QUESTION_LENGTH: int = 2000
# Rolling history window kept per chat session.
MAX_HISTORY_MESSAGES: int = 50
# Number of persisted sessions listed in the conversations sidebar (R5.7).
MAX_LISTED_SESSIONS: int = 50
# Derived session title (from the first question) truncated length (R5.9).
MAX_SESSION_TITLE_CHARS: int = 60
# Answer generation and total request time budgets.
ANSWER_TIMEOUT_SECONDS: int = 30
REQUEST_TIMEOUT_SECONDS: int = 60


__all__ = [
    "SUPPORTED_TYPES",
    "MAX_FILES_PER_BATCH",
    "MAX_FILENAME_LENGTH",
    "MAX_FILE_SIZE_BYTES",
    "MAX_CHUNK_CHARS",
    "INGESTION_TIMEOUT_SECONDS",
    "SIMILARITY_THRESHOLD",
    "TOP_K",
    "MIN_QUESTION_LENGTH",
    "MAX_QUESTION_LENGTH",
    "MAX_HISTORY_MESSAGES",
    "MAX_LISTED_SESSIONS",
    "MAX_SESSION_TITLE_CHARS",
    "ANSWER_TIMEOUT_SECONDS",
    "REQUEST_TIMEOUT_SECONDS",
]
