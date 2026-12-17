"""Production dependency composition (real wiring) for the IA Wiki backend.

The API routers (``app/api/documents.py``, ``app/api/chat.py``,
``app/api/wiki.py``) intentionally define their collaborators as FastAPI
``Depends`` *seams* that raise by default. Tests override those seams with
in-memory / temporary fakes via ``app.dependency_overrides``. Until now,
``create_app()`` only registered the routers and never performed the real
composition, so the actual server answered every endpoint with HTTP 500
(``RuntimeError: ... não configurada; sobrescreva ... via
app.dependency_overrides``).

This module builds the real collaborators (the "production wiring") and exposes
:func:`configure_production_dependencies`, which registers them onto
``app.dependency_overrides`` for each seam. The seams and their defaults are
kept intact: tests that call ``create_app()`` and then set their *own*
``dependency_overrides`` continue to win, because they override these entries
afterwards.

Composition steps
-----------------
1. Ensure the storage layout exists and build an on-disk SQLite engine
   (``config.DB_PATH``). Crucially, run ``init_db`` so the metadata tables
   exist — the server never called it before, so even with wiring the queries
   would fail on a missing schema.
2. Instantiate the real stores (``LocalFileStore``, ``WikiStore`` and, for the
   fallback vector layer, ``ChromaVectorStore`` with a resilient fallback to
   ``InMemoryVectorStore`` when chromadb is unavailable).
3. Select the LLM / embedding providers via environment variables through
   ``app.providers.factory`` (``build_llm_provider`` / ``build_embedding_provider``).
   With no env vars set, both default to the deterministic fakes, so the current
   behaviour is preserved. Set ``AI_WIKI_LLM_PROVIDER`` / ``AI_WIKI_EMBEDDING_PROVIDER``
   (and the matching API keys) to use OpenAI or Anthropic — see the factory and
   the README section "Provedores de IA (LLM e embeddings)".
4. Compose the services sharing the *same* store / provider / session-factory
   instances.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import FastAPI

from app import config
from app.api import chat as chat_api
from app.api import documents as documents_api
from app.api import wiki as wiki_api
from app.logging import get_logger
from app.models.db import init_db, make_engine, make_session_factory
from app.providers.factory import build_embedding_provider, build_llm_provider
from app.services.chat import Servico_Chat
from app.services.ingestion import Servico_Ingestao
from app.services.upload import Servico_Upload
from app.stores.file_store import LocalFileStore
from app.stores.vector_store import InMemoryVectorStore, VectorStore
from app.stores.wiki_store import WikiStore

_LOGGER = get_logger(__name__)


@dataclass
class ProductionDependencies:
    """The concrete collaborators wired for the real (production) server.

    Holding them together keeps their lifetimes tied to the app and makes the
    wiring inspectable/testable without reaching into ``dependency_overrides``.
    """

    session_factory: object
    file_store: LocalFileStore
    wiki_store: WikiStore
    vector_store: VectorStore
    upload_service: Servico_Upload
    ingestion_service: Servico_Ingestao
    chat_service: Servico_Chat


def _build_vector_store() -> VectorStore:
    """Build the fallback vector store, resilient to a missing chromadb.

    Prefer the persistent :class:`ChromaVectorStore` rooted at
    ``config.VECTOR_DIR``. ``chromadb`` is a heavy native dependency and may not
    be installed; if constructing the Chroma backend fails for any reason, fall
    back to the dependency-free :class:`InMemoryVectorStore` so the server still
    starts (the fallback layer simply starts empty).
    """
    try:
        # Imported here so a missing/broken chromadb never breaks module import
        # or the whole startup — only this call site degrades gracefully.
        from app.stores.vector_store import ChromaVectorStore

        return ChromaVectorStore(persist_dir=config.VECTOR_DIR)
    except Exception as exc:  # noqa: BLE001 - deliberate resilient fallback
        _LOGGER.error(
            "ChromaVectorStore indisponível; usando InMemoryVectorStore como "
            "fallback (a camada de fallback iniciará vazia). Detalhe: %s",
            exc,
        )
        return InMemoryVectorStore()


def build_production_dependencies() -> ProductionDependencies:
    """Compose the real collaborators for the production server.

    Ensures the storage layout and the SQLite schema exist, builds the stores
    and providers, and wires the three services sharing the same instances.
    """
    # 1. Storage layout + on-disk SQLite engine + schema.
    config.ensure_storage_layout()
    engine = make_engine(str(config.DB_PATH))
    # The tables MUST exist in the production database: the server never called
    # init_db before, so without this even the wired GET/POST would fail.
    init_db(engine)
    session_factory = make_session_factory(engine)

    # 2. Real stores.
    file_store = LocalFileStore(raw_dir=config.RAW_DIR)
    wiki_store = WikiStore(base_dir=config.WIKI_DIR)
    vector_store = _build_vector_store()

    # 3. Providers. >>> SWAP POINT <<< Provider selection is driven by
    # environment variables through ``app.providers.factory``. With no env vars
    # set, both default to the deterministic fakes (current behaviour). Set
    # ``AI_WIKI_LLM_PROVIDER`` / ``AI_WIKI_EMBEDDING_PROVIDER`` (plus the matching
    # API keys) to use OpenAI or Anthropic — see the factory module and the
    # README section "Provedores de IA (LLM e embeddings)".
    llm_provider = build_llm_provider()
    embedding_provider = build_embedding_provider()

    # 4. Services — sharing the same store / provider / session-factory
    # instances so ingestion writes and chat reads see the same state.
    ingestion_service = Servico_Ingestao(
        llm_provider=llm_provider,
        wiki_store=wiki_store,
        file_store=file_store,
        vector_store=vector_store,
        embedding_provider=embedding_provider,
        session_factory=session_factory,
    )
    upload_service = Servico_Upload(
        file_store=file_store,
        session_factory=session_factory,
    )
    chat_service = Servico_Chat(
        session_factory=session_factory,
        wiki_store=wiki_store,
        vector_store=vector_store,
        embedding_provider=embedding_provider,
        llm_provider=llm_provider,
    )

    return ProductionDependencies(
        session_factory=session_factory,
        file_store=file_store,
        wiki_store=wiki_store,
        vector_store=vector_store,
        upload_service=upload_service,
        ingestion_service=ingestion_service,
        chat_service=chat_service,
    )


def configure_production_dependencies(app: FastAPI) -> ProductionDependencies:
    """Register the real collaborators onto ``app.dependency_overrides``.

    Points every router seam at a composed instance. Tests that set their own
    ``dependency_overrides`` after ``create_app()`` still take precedence — they
    simply overwrite these entries.

    Returns the :class:`ProductionDependencies` so callers can keep a reference
    (and tests can assert against it) if needed.
    """
    deps = build_production_dependencies()

    app.dependency_overrides[documents_api.get_upload_service] = (
        lambda: deps.upload_service
    )
    app.dependency_overrides[documents_api.get_ingestion_service] = (
        lambda: deps.ingestion_service
    )
    app.dependency_overrides[documents_api.get_file_store] = lambda: deps.file_store
    app.dependency_overrides[documents_api.get_session_factory] = (
        lambda: deps.session_factory
    )
    app.dependency_overrides[chat_api.get_chat_service] = lambda: deps.chat_service
    app.dependency_overrides[wiki_api.get_wiki_store] = lambda: deps.wiki_store

    return deps


__all__ = [
    "ProductionDependencies",
    "build_production_dependencies",
    "configure_production_dependencies",
]
