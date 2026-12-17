"""REST endpoints for document management (task 12.1).

Exposes the document-management surface of the design's "Endpoints da API REST":

- ``POST   /documents``               — batch upload (1..20 files, multipart) (R1)
- ``GET    /documents``               — list documents with metadata + status (R4.1, R2.4/2.5)
- ``GET    /documents/{id}/status``   — individual status for polling (R2.4, R2.5)
- ``DELETE /documents/{id}``          — remove a document and its derived content (R2.7, R4.3)
- ``POST   /documents/{id}/reprocess``— reprocess a failed document (R4.5)

The router wires :class:`Servico_Upload` and :class:`Servico_Ingestao` through
FastAPI dependency injection (``Depends``) so tests can override every
collaborator with in-memory / temporary fakes via ``app.dependency_overrides``.

Upload flow (R1, R2.4):
- Incoming multipart ``UploadFile`` objects are read into
  :class:`IncomingFile` values and handed to ``Servico_Upload.upload_batch``.
- A :class:`BatchSizeError` (empty batch or > 20 files) is translated into an
  HTTP ``400`` carrying the service's user-facing message (R1.2, R1.3).
- For every accepted file, ingestion is scheduled in the background via
  FastAPI ``BackgroundTasks`` calling ``Servico_Ingestao.ingest`` (the design's
  "dispara em background"). The response reports one result per file — accepted
  files carry their ``document_id``; rejected files carry the reason.
"""

from __future__ import annotations

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    UploadFile,
    status,
)
from pydantic import BaseModel
from sqlalchemy import select

from app.api import wiki as wiki_api
from app.enums import DocumentStatus
from app.models.db import DocumentORM, document_from_orm
from app.models.domain import DocumentListItem
from app.services.ingestion import Servico_Ingestao
from app.services.upload import BatchSizeError, IncomingFile, Servico_Upload
from app.stores.file_store import FileStore, StorageError
from app.stores.wiki_store import WikiStore

router = APIRouter(tags=["documents"])


# --------------------------------------------------------------------------- #
# Response models
# --------------------------------------------------------------------------- #
class UploadResultItemResponse(BaseModel):
    """One per-file outcome inside an :class:`UploadBatchResponse` (R1.8)."""

    filename: str
    accepted: bool
    document_id: str | None = None
    reason: str | None = None


class UploadBatchResponse(BaseModel):
    """Aggregated result of a batch upload, one item per input file (R1.8)."""

    results: list[UploadResultItemResponse]


class DocumentStatusResponse(BaseModel):
    """Individual document status for polling (R2.4, R2.5)."""

    id: str
    status: DocumentStatus
    error_reason: str | None = None
    chunk_count: int = 0


class RelatedDocumentResponse(BaseModel):
    """Um documento diretamente relacionado (id + nome) para o escopo do chat."""

    id: str
    name: str


# --------------------------------------------------------------------------- #
# Dependency-injection seams
# --------------------------------------------------------------------------- #
# These providers raise by default: the application factory (or tests) MUST
# override them with concrete collaborators via ``app.dependency_overrides``.
# Keeping them as thin seams lets 12.2 (chat) and 12.3 (wiki) wire their own
# dependencies onto the same ``create_app`` without colliding with these.
def get_upload_service() -> Servico_Upload:  # pragma: no cover - overridden
    raise RuntimeError(
        "Servico_Upload não configurado; sobrescreva get_upload_service "
        "via app.dependency_overrides"
    )


def get_ingestion_service() -> Servico_Ingestao:  # pragma: no cover - overridden
    raise RuntimeError(
        "Servico_Ingestao não configurado; sobrescreva get_ingestion_service "
        "via app.dependency_overrides"
    )


def get_file_store() -> FileStore:  # pragma: no cover - overridden
    raise RuntimeError(
        "FileStore não configurado; sobrescreva get_file_store "
        "via app.dependency_overrides"
    )


def get_session_factory():  # pragma: no cover - overridden
    raise RuntimeError(
        "session_factory não configurada; sobrescreva get_session_factory "
        "via app.dependency_overrides"
    )


# --------------------------------------------------------------------------- #
# Endpoints
# --------------------------------------------------------------------------- #
@router.post(
    "/documents",
    response_model=UploadBatchResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_documents(
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    upload_service: Servico_Upload = Depends(get_upload_service),
    ingestion_service: Servico_Ingestao = Depends(get_ingestion_service),
) -> UploadBatchResponse:
    """Upload a batch of 1..20 files (multipart) and schedule ingestion (R1, R2.4).

    Each ``UploadFile`` is read into an :class:`IncomingFile` (bytes are read
    eagerly so validation uses the true size) and handed to
    ``Servico_Upload.upload_batch``. An invalid batch size is rejected as a
    ``400`` with the service message (R1.2, R1.3). Ingestion is dispatched in
    the background for every accepted file (R2.4).
    """
    incoming: list[IncomingFile] = []
    for upload in files:
        content = await upload.read()
        incoming.append(
            IncomingFile(
                filename=upload.filename or "",
                size_bytes=len(content),
                content=content,
            )
        )

    try:
        results = upload_service.upload_batch(incoming)
    except BatchSizeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message
        ) from exc

    # Schedule ingestion for accepted files (R2.4). Runs after the response.
    for item in results:
        if item.accepted and item.document_id is not None:
            background_tasks.add_task(ingestion_service.ingest, item.document_id)

    return UploadBatchResponse(
        results=[
            UploadResultItemResponse(
                filename=item.filename,
                accepted=item.accepted,
                document_id=item.document_id,
                reason=item.reason,
            )
            for item in results
        ]
    )


@router.get("/documents", response_model=list[DocumentListItem])
def list_documents(
    session_factory=Depends(get_session_factory),
) -> list[DocumentListItem]:
    """List every document with name, type, size, upload date and status (R4.1).

    Ordered by upload date (newest first) so the UI can render a stable list;
    the status field also serves the polling flow (R2.4, R2.5).
    """
    with session_factory() as session:
        rows = session.execute(
            select(DocumentORM).order_by(DocumentORM.uploaded_at.desc())
        ).scalars().all()
        documents = [document_from_orm(row) for row in rows]

    return [DocumentListItem.from_document(doc) for doc in documents]


@router.get("/documents/{document_id}/status", response_model=DocumentStatusResponse)
def get_document_status(
    document_id: str,
    session_factory=Depends(get_session_factory),
) -> DocumentStatusResponse:
    """Return the individual processing status of a document for polling (R2.4, R2.5).

    Responds ``404`` if the document does not exist.
    """
    document = _load_document_or_404(session_factory, document_id)
    return DocumentStatusResponse(
        id=document.id,
        status=document.status,
        error_reason=document.error_reason,
        chunk_count=document.chunk_count,
    )


@router.get(
    "/documents/{document_id}/related",
    response_model=list[RelatedDocumentResponse],
)
def get_related_documents(
    document_id: str,
    session_factory=Depends(get_session_factory),
    wiki_store: WikiStore = Depends(wiki_api.get_wiki_store),
) -> list[RelatedDocumentResponse]:
    """Lista os documentos diretamente relacionados a ``document_id`` (escopo do chat).

    Documentos se relacionam **através** das páginas da wiki: descobrimos as
    páginas derivadas de ``document_id``, seguimos seus vínculos cruzados
    (``related_page_ids``) e reunimos as fontes dessas páginas vizinhas — o
    próprio ``document_id`` é excluído. Apenas a relação **direta** é
    considerada (sem travessia transitiva).

    Isso permite que o seletor de escopo do chat inclua automaticamente os
    documentos relacionados. Responde ``404`` se o documento não existir; se
    o documento não gerar nenhuma relação, retorna uma lista vazia.

    Os ids relacionados vêm de :meth:`WikiStore.related_document_ids`; apenas
    ids que ainda existem como documentos no banco são incluídos, projetados
    para ``{id, name}`` e ordenados por nome.
    """
    _load_document_or_404(session_factory, document_id)

    related_ids = wiki_store.related_document_ids(document_id)
    if not related_ids:
        return []

    with session_factory() as session:
        rows = session.execute(
            select(DocumentORM).where(DocumentORM.id.in_(related_ids))
        ).scalars().all()

    # Mantém apenas ids que ainda existem como documentos, ordenados por nome.
    related = sorted(rows, key=lambda row: (row.name, row.id))
    return [RelatedDocumentResponse(id=row.id, name=row.name) for row in related]


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(
    document_id: str,
    session_factory=Depends(get_session_factory),
    ingestion_service: Servico_Ingestao = Depends(get_ingestion_service),
    file_store: FileStore = Depends(get_file_store),
) -> None:
    """Remove a document, its derived content and its raw source (R2.7, R4.3).

    Order of operations:

    1. verify the document exists (``404`` otherwise);
    2. purge derived content from both knowledge layers via
       ``Servico_Ingestao.remove_document`` (wiki pages of single source +
       fallback chunks) (R2.7);
    3. remove the immutable raw source via ``FileStore.remove``;
    4. delete the metadata record.
    """
    _load_document_or_404(session_factory, document_id)

    # 2. derived content (wiki + fallback chunks) — R2.7
    ingestion_service.remove_document(document_id)

    # 3. raw source — R4.3
    try:
        file_store.remove(document_id)
    except StorageError as exc:  # pragma: no cover - environment dependent
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)
        ) from exc

    # 4. metadata record
    with session_factory() as session:
        row = session.get(DocumentORM, document_id)
        if row is not None:
            session.delete(row)
            session.commit()


@router.post(
    "/documents/{document_id}/reprocess",
    response_model=DocumentStatusResponse,
)
def reprocess_document(
    document_id: str,
    session_factory=Depends(get_session_factory),
    ingestion_service: Servico_Ingestao = Depends(get_ingestion_service),
) -> DocumentStatusResponse:
    """Reprocess a failed document (R4.5).

    Responds ``404`` if the document does not exist and ``409`` if the document
    is not in the ``falha`` state — per the design, reprocessing targets failed
    documents (the machine-state transition is ``falha --> em_processamento``).
    On success the document is re-ingested and its refreshed status is returned.
    """
    document = _load_document_or_404(session_factory, document_id)

    if document.status != DocumentStatus.FALHA:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="apenas documentos com falha no processamento podem ser reprocessados",
        )

    ingestion_service.reprocess(document_id)

    refreshed = _load_document_or_404(session_factory, document_id)
    return DocumentStatusResponse(
        id=refreshed.id,
        status=refreshed.status,
        error_reason=refreshed.error_reason,
        chunk_count=refreshed.chunk_count,
    )


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _load_document_or_404(session_factory, document_id: str):
    """Load a :class:`Document` by id or raise ``404``."""
    with session_factory() as session:
        row = session.get(DocumentORM, document_id)
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"documento {document_id} não encontrado",
            )
        return document_from_orm(row)


__all__ = [
    "router",
    "get_upload_service",
    "get_ingestion_service",
    "get_file_store",
    "get_session_factory",
    "UploadBatchResponse",
    "UploadResultItemResponse",
    "DocumentStatusResponse",
    "RelatedDocumentResponse",
]
