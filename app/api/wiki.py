"""REST endpoints for the curated Markdown wiki core (task 12.3).

Exposes the wiki surface of the design's "Endpoints da API REST":

- ``GET  /wiki/pages``       — list the compiled wiki pages from ``index.md`` (R2, R3)
- ``GET  /wiki/pages/{id}``  — retrieve a single compiled wiki page (R3.5, R5.5)
- ``POST /wiki/lint``        — run Lint (verify/repair wiki integrity) and
  return the report (R2, R7.4, R7.6)

The router wires the :class:`WikiStore` (``Base_de_Conhecimento_Wiki``) through
FastAPI dependency injection (``Depends``) so tests can override it with a
temporary store via ``app.dependency_overrides`` — mirroring the documents
(``app/api/documents.py``) and chat (``app/api/chat.py``) routers.

Endpoint behaviour
------------------
- ``GET /wiki/pages`` reads the global index (``WikiStore.read_index``) and
  returns one lightweight entry per compiled page (page_id, title, topic, and
  the storage path). This is the table-of-contents view the SPA renders; the
  full page body is fetched on demand via the detail endpoint (R2, R3).
- ``GET /wiki/pages/{id}`` loads a full page (``WikiStore.get_page``) and
  returns its id, title, topic, content, cross-links and source documents so
  the UI can render the page and its citations (R3.5, R5.5). A missing page
  (``WikiStoreError``) maps to ``404``.
- ``POST /wiki/lint`` runs ``WikiStore.lint`` and returns the serialized
  :class:`LintReport` — every issue found (repaired or not) plus the count of
  auto-corrections. Over an already-healthy wiki this is an empty report
  (``issues == []``, ``fixed_count == 0``) (R7.6).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.stores.wiki_store import LintReport, WikiStore, WikiStoreError

router = APIRouter(tags=["wiki"])


# --------------------------------------------------------------------------- #
# Response models
# --------------------------------------------------------------------------- #
class WikiPageSummaryResponse(BaseModel):
    """One entry of the wiki table of contents (from ``index.md``) (R2, R3).

    A lightweight projection of a :class:`WikiIndexEntry`: enough for the SPA to
    render the list and link to the detail view, without loading page bodies.
    """

    page_id: str
    title: str
    topic: str = ""
    path: str


class RelatedPageResponse(BaseModel):
    """A resolved cross-link to another wiki page (R8.3).

    The detail endpoint resolves each id in ``related_page_ids`` against the
    global index so the UI can render navigable names (title/topic) without a
    second request per related page.
    """

    page_id: str
    title: str
    topic: str = ""


class WikiPageResponse(BaseModel):
    """A fully compiled wiki page for the detail view (R3.5, R5.5, R8.3).

    Carries the page body plus its cross-links and the documents it was
    compiled from, so the UI can render the page and attribute its sources.
    ``related_page_ids`` is kept for backward compatibility; ``related`` adds
    the same cross-links resolved to ``{page_id, title, topic}`` (R8.3).
    """

    id: str
    title: str
    topic: str = ""
    content: str = ""
    related_page_ids: list[str] = Field(default_factory=list)
    related: list[RelatedPageResponse] = Field(default_factory=list)
    source_document_ids: list[str] = Field(default_factory=list)


class LintIssueResponse(BaseModel):
    """A single integrity issue reported by Lint (repaired or not) (R7.4)."""

    kind: str
    page_id: str
    detail: str
    auto_fixed: bool


class LintReportResponse(BaseModel):
    """The serialized result of a :meth:`WikiStore.lint` run (R7.4, R7.6).

    ``issues`` lists every problem found and ``fixed_count`` is how many were
    auto-corrected. An already-healthy wiki yields an empty report.
    """

    issues: list[LintIssueResponse] = Field(default_factory=list)
    fixed_count: int = 0

    @classmethod
    def from_report(cls, report: LintReport) -> "LintReportResponse":
        return cls(
            issues=[
                LintIssueResponse(
                    kind=issue.kind,
                    page_id=issue.page_id,
                    detail=issue.detail,
                    auto_fixed=issue.auto_fixed,
                )
                for issue in report.issues
            ],
            fixed_count=report.fixed_count,
        )


# --------------------------------------------------------------------------- #
# Dependency-injection seam
# --------------------------------------------------------------------------- #
# Raises by default: the application factory (or tests) MUST override it with a
# concrete ``WikiStore`` via ``app.dependency_overrides`` — same convention as
# the documents and chat routers' seams.
def get_wiki_store() -> WikiStore:  # pragma: no cover - overridden
    raise RuntimeError(
        "WikiStore não configurado; sobrescreva get_wiki_store "
        "via app.dependency_overrides"
    )


# --------------------------------------------------------------------------- #
# Endpoints
# --------------------------------------------------------------------------- #
@router.get("/wiki/pages", response_model=list[WikiPageSummaryResponse])
def list_wiki_pages(
    wiki_store: WikiStore = Depends(get_wiki_store),
) -> list[WikiPageSummaryResponse]:
    """List the compiled wiki pages from the global index (R2, R3).

    Returns one entry per index entry (page_id, title, topic, path); an empty
    wiki yields an empty list. The full page body is fetched on demand via
    ``GET /wiki/pages/{id}``.
    """
    index = wiki_store.read_index()
    return [
        WikiPageSummaryResponse(
            page_id=entry.page_id,
            title=entry.title,
            topic=entry.topic,
            path=entry.path,
        )
        for entry in index.entries
    ]


@router.get("/wiki/pages/{page_id}", response_model=WikiPageResponse)
def get_wiki_page(
    page_id: str,
    wiki_store: WikiStore = Depends(get_wiki_store),
) -> WikiPageResponse:
    """Retrieve a single compiled wiki page by id (R3.5, R5.5, R8.3).

    Responds ``404`` (``WikiStoreError``) if the page does not exist.

    Each id in ``related_page_ids`` is resolved against the global index to a
    ``{page_id, title, topic}`` entry (cheaper than loading each page). Dangling
    ids with no index entry are skipped (not fabricated) (R8.3).
    """
    try:
        page = wiki_store.get_page(page_id)
    except WikiStoreError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc

    # Resolve cross-links via the index (title/topic) without loading each page.
    index = wiki_store.read_index()
    entries_by_id = {entry.page_id: entry for entry in index.entries}
    related = [
        RelatedPageResponse(
            page_id=entry.page_id,
            title=entry.title,
            topic=entry.topic,
        )
        for related_id in page.related_page_ids
        if (entry := entries_by_id.get(related_id)) is not None
    ]

    return WikiPageResponse(
        id=page.id,
        title=page.title,
        topic=page.topic,
        content=page.content,
        related_page_ids=page.related_page_ids,
        related=related,
        source_document_ids=page.source_document_ids,
    )


@router.post("/wiki/lint", response_model=LintReportResponse)
def lint_wiki(
    wiki_store: WikiStore = Depends(get_wiki_store),
) -> LintReportResponse:
    """Run Lint over the wiki and return the integrity report (R2, R7.4, R7.6).

    Verifies and auto-repairs wiki integrity (broken cross-links, missing/orphan
    index entries, stale cross-refs). Over an already-healthy wiki the report is
    empty (``issues == []``, ``fixed_count == 0``).
    """
    report = wiki_store.lint()
    return LintReportResponse.from_report(report)


__all__ = [
    "router",
    "get_wiki_store",
    "WikiPageSummaryResponse",
    "RelatedPageResponse",
    "WikiPageResponse",
    "LintIssueResponse",
    "LintReportResponse",
]
