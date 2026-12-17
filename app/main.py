"""FastAPI application entrypoint for the IA Wiki backend."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import chat as chat_api
from app.api import documents as documents_api
from app.api import wiki as wiki_api
from app.composition import configure_production_dependencies
from app.config import ensure_storage_layout
from app.env import load_env

# Carrega o .env o mais cedo possível: no import do módulo entrypoint. Assim,
# ao rodar ``uvicorn app.main:app``, o .env já está aplicado a ``os.environ``
# antes de qualquer composição de dependências / leitura das env vars.
load_env()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Ensure the storage layout exists before serving requests."""
    ensure_storage_layout()
    yield


def create_app() -> FastAPI:
    """Application factory. Ensures the storage layout exists on startup."""
    # Garante o carregamento do .env antes de compor as dependências (a factory
    # lê ``os.environ``). É idempotente: chamado também no import acima. Manter a
    # chamada aqui cobre chamadas diretas a ``create_app()`` (ex.: TestClient).
    load_env()

    app = FastAPI(title="IA Wiki", version="0.1.0", lifespan=lifespan)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    # Document management (task 12.1), chat (task 12.2) and wiki (task 12.3)
    # endpoints, wired the same way. This only ADDs routers and leaves /health
    # untouched.
    app.include_router(documents_api.router)
    app.include_router(chat_api.router)
    app.include_router(wiki_api.router)

    # Production wiring: compose the real collaborators and register them onto
    # each router seam. Tests that set their own ``dependency_overrides`` after
    # ``create_app()`` still take precedence (they overwrite these entries).
    configure_production_dependencies(app)

    return app


app = create_app()
