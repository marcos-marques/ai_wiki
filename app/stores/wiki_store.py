"""WikiStore -- the curated Markdown knowledge core (``Base_de_Conhecimento_Wiki``).

Manages the ``wiki/`` directory: the per-topic knowledge pages
(``wiki/pages/<id>.md``), the global index (``index.md``) and the append-only
operation log (``log.md``).

This module implements the CRUD + index + log foundation (task 6.1):

- :meth:`WikiStore.create_page` -- write ``wiki/pages/<id>.md`` and add an
  index entry (R2.2, R7.1).
- :meth:`WikiStore.update_page` -- update a page's content and cross-links,
  keeping its single index entry in sync (R2.3, R7.1).
- :meth:`WikiStore.get_page` -- read a page back as a :class:`WikiPage`.
- :meth:`WikiStore.append_log` -- append-only write to ``log.md`` in
  chronological order; existing entries are never truncated or rewritten
  (R7.3).
- :meth:`WikiStore.is_empty` -- whether the wiki has no pages (R3.10).

Task 6.2 adds atomic rollback support and selective derived-content removal:

- :meth:`WikiStore.snapshot` / :meth:`WikiStore.restore` -- capture and revert
  the full wiki state (pages, index, log) for the ingestion rollback (R2.8,
  R2.10).
- :meth:`WikiStore.remove_document_content` -- remove single-source pages and
  drop a document from multi-source pages, preserving content derived from
  other documents, and record a REMOVE log entry (R2.7).

Task 6.3 adds primary retrieval:

- :meth:`WikiStore.search_pages` -- select pages relevant to a query via a
  deterministic, case-insensitive weighted lexical match over title/topic/
  content; an empty list signals insufficiency so the Servico_Chat can fall
  back to the vector store (R3.1).

lint is left for a later task (6.4); the class is structured so it slots in
without churn.

Persistence model
------------------
Each page is serialized to Markdown with a small YAML-like front matter block so
the file is both human-readable (Obsidian-compatible, per the design) and
round-trippable back into a :class:`WikiPage`. The index is a Markdown table of
contents holding exactly one entry per page (R7.1). The log is a strictly
append-only Markdown file; :meth:`append_log` only ever opens it in append mode.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from app import config
from app.enums import OperationType
from app.models.domain import (
    OperationLogEntry,
    WikiIndex,
    WikiIndexEntry,
    WikiPage,
)


@dataclass(frozen=True)
class WikiSnapshot:
    """A complete, restorable snapshot of the wiki state.

    Captures the raw on-disk form of every page (``id -> markdown``), the
    global index and the append-only log. Holding the raw serialized text
    (rather than parsed models) makes :meth:`WikiStore.restore` an exact,
    byte-for-byte reversal of any edits made after the snapshot was taken --
    which is what the atomic ingestion rollback relies on (R2.8, R2.10).
    """

    pages: dict[str, str] = field(default_factory=dict)
    index: str = ""
    log: str = ""


@dataclass(frozen=True)
class LintIssue:
    """A single integrity problem detected (and possibly repaired) by ``lint``.

    ``kind`` is one of the three integrity concerns the design defines:

    - ``"missing_index_entry"`` -- a page exists with no index entry, or an
      index entry points to a page that no longer exists (an orphan entry);
    - ``"broken_link"`` -- a page's ``related_page_ids`` references a page id
      that does not exist;
    - ``"stale_cross_ref"`` -- a page's ``related_page_ids`` contains a
      redundant/duplicated reference that is out of date and can be collapsed.

    ``page_id`` identifies the affected page (for orphan index entries, the id
    the stale entry pointed to). ``auto_fixed`` records whether ``lint`` was
    able to repair the issue in place.
    """

    kind: str  # Literal["broken_link", "missing_index_entry", "stale_cross_ref"]
    page_id: str
    detail: str
    auto_fixed: bool


@dataclass(frozen=True)
class LintReport:
    """The result of a :meth:`WikiStore.lint` run.

    ``issues`` lists every problem found (repaired or not) and ``fixed_count``
    is the number that were auto-corrected. A run over an already-healthy wiki
    yields ``issues == []`` and ``fixed_count == 0`` (idempotence).
    """

    issues: list[LintIssue] = field(default_factory=list)
    fixed_count: int = 0


_FRONT_MATTER_DELIM = "---"
_LOG_HEADER = "# Log de Operações\n\n"
_INDEX_HEADER = "# Índice da Wiki\n\n"


class WikiStoreError(Exception):
    """Raised when a WikiStore operation cannot be completed."""


class WikiStore:
    """Filesystem-backed store for the curated Markdown wiki core.

    The base directory is configurable so tests can point it at a temporary
    directory. When omitted, it falls back to the shared storage layout in
    :mod:`app.config` (``storage/wiki``).
    """

    def __init__(self, base_dir: Path | None = None) -> None:
        if base_dir is None:
            self._base_dir = config.WIKI_DIR
            self._pages_dir = config.WIKI_PAGES_DIR
            self._index_path = config.WIKI_INDEX_PATH
            self._log_path = config.WIKI_LOG_PATH
        else:
            self._base_dir = Path(base_dir)
            self._pages_dir = self._base_dir / "pages"
            self._index_path = self._base_dir / "index.md"
            self._log_path = self._base_dir / "log.md"

        self._ensure_layout()

    # -- layout -------------------------------------------------------------

    def _ensure_layout(self) -> None:
        """Create the wiki directory skeleton and seed index/log if missing."""
        try:
            self._pages_dir.mkdir(parents=True, exist_ok=True)
            if not self._index_path.exists():
                self._index_path.write_text(_INDEX_HEADER, encoding="utf-8")
            if not self._log_path.exists():
                self._log_path.write_text(_LOG_HEADER, encoding="utf-8")
        except OSError as exc:  # pragma: no cover - environment dependent
            raise WikiStoreError(
                f"não foi possível preparar o diretório da wiki: {exc}"
            ) from exc

    # -- paths --------------------------------------------------------------

    def _page_path(self, page_id: str) -> Path:
        return self._pages_dir / f"{page_id}.md"

    # -- page (de)serialization --------------------------------------------

    @staticmethod
    def _serialize_page(page: WikiPage) -> str:
        """Render a :class:`WikiPage` as Markdown with front matter."""
        meta = {
            "id": page.id,
            "title": page.title,
            "topic": page.topic,
            "related_page_ids": page.related_page_ids,
            "source_document_ids": page.source_document_ids,
            "created_at": page.created_at.isoformat(),
            "updated_at": page.updated_at.isoformat(),
        }
        front = json.dumps(meta, ensure_ascii=False, sort_keys=True)
        return (
            f"{_FRONT_MATTER_DELIM}\n"
            f"{front}\n"
            f"{_FRONT_MATTER_DELIM}\n\n"
            f"{page.content}"
        )

    def _deserialize_page(self, page_id: str, raw: str) -> WikiPage:
        """Parse the Markdown+front-matter written by :meth:`_serialize_page`."""
        pattern = (
            rf"^{_FRONT_MATTER_DELIM}\n(?P<meta>.*?)\n{_FRONT_MATTER_DELIM}\n"
            r"\n?(?P<content>.*)$"
        )
        match = re.match(pattern, raw, flags=re.DOTALL)
        if match is None:
            raise WikiStoreError(
                f"página '{page_id}' com front matter inválido ou corrompido"
            )
        try:
            meta = json.loads(match.group("meta"))
        except json.JSONDecodeError as exc:
            raise WikiStoreError(
                f"metadados inválidos na página '{page_id}': {exc}"
            ) from exc

        return WikiPage(
            id=meta["id"],
            path=str(self._page_path(meta["id"])),
            title=meta["title"],
            topic=meta.get("topic", ""),
            content=match.group("content"),
            related_page_ids=list(meta.get("related_page_ids", [])),
            source_document_ids=list(meta.get("source_document_ids", [])),
            created_at=datetime.fromisoformat(meta["created_at"]),
            updated_at=datetime.fromisoformat(meta["updated_at"]),
        )

    def _write_page_file(self, page: WikiPage) -> None:
        target = self._page_path(page.id)
        tmp = target.with_suffix(target.suffix + ".tmp")
        try:
            tmp.write_text(self._serialize_page(page), encoding="utf-8")
            tmp.replace(target)
        except OSError as exc:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise WikiStoreError(
                f"falha ao gravar a página '{page.id}': {exc}"
            ) from exc

    # -- index --------------------------------------------------------------

    def _read_index(self) -> WikiIndex:
        """Load the global index from ``index.md``.

        Entries are stored in an embedded JSON block so the index round-trips
        losslessly while remaining a readable Markdown document.
        """
        if not self._index_path.exists():
            return WikiIndex()
        raw = self._index_path.read_text(encoding="utf-8")
        match = re.search(r"<!--\s*index:(?P<data>.*?)-->", raw, flags=re.DOTALL)
        if match is None:
            return WikiIndex()
        try:
            data = json.loads(match.group("data"))
        except json.JSONDecodeError as exc:  # pragma: no cover - corruption
            raise WikiStoreError(f"índice corrompido: {exc}") from exc
        return WikiIndex(
            entries=[WikiIndexEntry(**entry) for entry in data.get("entries", [])]
        )

    def _write_index(self, index: WikiIndex) -> None:
        """Render ``index.md`` as a Markdown ToC plus an embedded JSON block."""
        lines = [_INDEX_HEADER.rstrip("\n"), ""]
        for entry in index.entries:
            topic = f" — {entry.topic}" if entry.topic else ""
            lines.append(f"- [{entry.title}](pages/{entry.page_id}.md){topic}")
        lines.append("")
        payload = json.dumps(
            {"entries": [e.model_dump(mode="json") for e in index.entries]},
            ensure_ascii=False,
            sort_keys=True,
        )
        lines.append(f"<!-- index:{payload} -->")
        body = "\n".join(lines) + "\n"

        tmp = self._index_path.with_suffix(".md.tmp")
        try:
            tmp.write_text(body, encoding="utf-8")
            tmp.replace(self._index_path)
        except OSError as exc:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise WikiStoreError(f"falha ao atualizar o índice: {exc}") from exc

    def _upsert_index_entry(self, page: WikiPage) -> None:
        """Insert or update the single index entry for ``page`` (R7.1)."""
        index = self._read_index()
        entry = WikiIndexEntry(
            page_id=page.id,
            title=page.title,
            topic=page.topic,
            path=str(self._page_path(page.id)),
        )
        replaced = False
        for i, existing in enumerate(index.entries):
            if existing.page_id == page.id:
                index.entries[i] = entry
                replaced = True
                break
        if not replaced:
            index.entries.append(entry)
        self._write_index(index)

    def read_index(self) -> WikiIndex:
        """Return the current global index (public accessor)."""
        return self._read_index()

    # -- public CRUD --------------------------------------------------------

    def create_page(self, page: WikiPage) -> None:
        """Create a new wiki page and add its entry to the index (R2.2, R7.1).

        Raises :class:`WikiStoreError` if a page with the same id already
        exists.
        """
        if self._page_path(page.id).exists():
            raise WikiStoreError(f"página '{page.id}' já existe")
        self._write_page_file(page)
        self._upsert_index_entry(page)

    def update_page(
        self,
        page_id: str,
        content: str,
        related_page_ids: list[str],
    ) -> None:
        """Update an existing page's content and cross-links (R2.3, R7.1).

        The page's ``updated_at`` is refreshed and its single index entry is
        kept in sync. Raises :class:`WikiStoreError` if the page is absent.
        """
        if not self._page_path(page_id).exists():
            raise WikiStoreError(f"página '{page_id}' não encontrada")
        page = self.get_page(page_id)
        page.content = content
        page.related_page_ids = list(related_page_ids)
        page.updated_at = datetime.now(page.updated_at.tzinfo)
        self._write_page_file(page)
        self._upsert_index_entry(page)

    def get_page(self, page_id: str) -> WikiPage:
        """Read a page back as a :class:`WikiPage`.

        Raises :class:`WikiStoreError` if the page does not exist.
        """
        path = self._page_path(page_id)
        if not path.exists():
            raise WikiStoreError(f"página '{page_id}' não encontrada")
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise WikiStoreError(
                f"falha ao ler a página '{page_id}': {exc}"
            ) from exc
        return self._deserialize_page(page_id, raw)

    def page_exists(self, page_id: str) -> bool:
        """Return whether a page with ``page_id`` is stored."""
        return self._page_path(page_id).exists()

    def list_page_ids(self) -> list[str]:
        """Return the ids of all stored pages, sorted for determinism."""
        return sorted(p.stem for p in self._pages_dir.glob("*.md"))

    def is_empty(self) -> bool:
        """Return whether the wiki has no pages (R3.10)."""
        return not any(self._pages_dir.glob("*.md"))

    # -- primary retrieval --------------------------------------------------

    def search_pages(
        self, query: str, query_embedding: list[float]
    ) -> list[WikiPage]:
        """Primary retrieval: select wiki pages relevant to ``query`` (R3.1).

        This is the *primary* retrieval path of the hybrid design: the
        Servico_Chat calls it first and only falls back to the vector store
        when the result is insufficient. Returning an **empty list** is the
        explicit "insufficient / no relevant page" signal that triggers the
        fallback (see task 10.5).

        Heuristic (deterministic and testable)
        --------------------------------------
        The WikiStore does not persist per-page embeddings in the current
        scope, so relevance is computed from a deterministic, case-insensitive
        **lexical** match of the query terms against each page's index entry
        (title/topic) and its body, with a weighted score:

        - a query term found in the **title** contributes the most
          (``_TITLE_WEIGHT``);
        - a term found in the **topic** contributes a medium weight
          (``_TOPIC_WEIGHT``);
        - a term found in the **content** contributes the least
          (``_CONTENT_WEIGHT``).

        The score for a page is the sum over the *distinct* query terms of the
        single highest-weight field in which each term occurs (so matching a
        term in both title and content counts once, at the title weight). Ties
        are broken deterministically by page id so ordering is stable.

        ``query_embedding`` is accepted to honour the design signature and to
        allow blending in embedding similarity once page-level embeddings are
        stored; while none are available it does not affect the ranking. When
        both ``query`` and ``query_embedding`` carry no usable signal, or no
        page matches any term, an empty list is returned to signal fallback.

        Pages with a non-zero score are returned ordered by descending
        relevance.
        """
        terms = self._query_terms(query)
        if not terms:
            return []

        scored: list[tuple[float, str, WikiPage]] = []
        for page_id in self.list_page_ids():
            page = self.get_page(page_id)
            score = self._page_score(page, terms)
            if score > 0.0:
                scored.append((score, page_id, page))

        # Highest score first; ties broken by page id for deterministic order.
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [page for _score, _pid, page in scored]

    def related_document_ids(self, document_id: str) -> list[str]:
        """Documentos diretamente relacionados a ``document_id`` via a wiki.

        Documentos se relacionam **através** das páginas da wiki. A relação
        *direta* de um documento ``D`` é resolvida em quatro passos (sem
        travessia transitiva):

        1. localizar todas as páginas ``P`` em que ``D`` aparece em
           ``source_document_ids`` (as páginas derivadas de ``D``);
        2. reunir o conjunto ``R`` de ``related_page_ids`` dessas páginas
           (os vínculos cruzados a partir das páginas de ``D``);
        3. os documentos relacionados são a união de ``source_document_ids``
           de cada página cujo id está em ``R`` (as páginas diretamente
           vinculadas às páginas de ``D``);
        4. excluir o próprio ``D`` do resultado.

        Retorna uma lista de ids de documentos ordenada e sem duplicatas.
        Se ``document_id`` não for fonte de nenhuma página, retorna ``[]``.
        Apenas relação **direta** é considerada — não há fechamento
        transitivo (não se seguem os vínculos das páginas relacionadas
        adiante).
        """
        # Passo 1: páginas derivadas de ``document_id`` e o conjunto de ids
        # de páginas relacionadas a elas (passo 2).
        related_page_ids: set[str] = set()
        is_source_of_any = False
        for page_id in self.list_page_ids():
            page = self.get_page(page_id)
            if document_id in page.source_document_ids:
                is_source_of_any = True
                related_page_ids.update(page.related_page_ids)

        if not is_source_of_any:
            return []

        # Passo 3: união das fontes das páginas diretamente vinculadas.
        related_documents: set[str] = set()
        for page_id in related_page_ids:
            if not self.page_exists(page_id):
                continue
            page = self.get_page(page_id)
            related_documents.update(page.source_document_ids)

        # Passo 4: excluir o próprio documento.
        related_documents.discard(document_id)
        return sorted(related_documents)

    @staticmethod
    def _query_terms(query: str) -> list[str]:
        """Extract distinct, lower-cased alphanumeric terms from ``query``.

        Splitting on non-word characters keeps the matcher robust to
        punctuation and case; duplicates are collapsed so a term repeated in
        the query cannot inflate a page's score.
        """
        seen: set[str] = set()
        terms: list[str] = []
        for raw in re.findall(r"\w+", query.lower(), flags=re.UNICODE):
            if raw not in seen:
                seen.add(raw)
                terms.append(raw)
        return terms

    @classmethod
    def _page_score(cls, page: WikiPage, terms: list[str]) -> float:
        """Weighted lexical score of ``page`` against the query ``terms``.

        Each distinct term contributes the weight of the single highest-value
        field it appears in (title > topic > content), so a term is never
        counted more than once for the same page.
        """
        title = page.title.lower()
        topic = page.topic.lower()
        content = page.content.lower()

        score = 0.0
        for term in terms:
            if term in title:
                score += cls._TITLE_WEIGHT
            elif term in topic:
                score += cls._TOPIC_WEIGHT
            elif term in content:
                score += cls._CONTENT_WEIGHT
        return score

    # Field weights for the lexical relevance score (title most significant).
    _TITLE_WEIGHT = 3.0
    _TOPIC_WEIGHT = 2.0
    _CONTENT_WEIGHT = 1.0

    # -- append-only log ----------------------------------------------------

    def append_log(self, entry: OperationLogEntry) -> None:
        """Append an operation to ``log.md`` (append-only, chronological) (R7.3).

        Existing log content is never truncated or rewritten: the file is only
        ever opened in append mode. Each entry is a self-contained Markdown
        block carrying an embedded JSON payload for lossless round-tripping.
        """
        block = self._render_log_block(entry)
        try:
            # Append-only: open in "a" mode so prior entries are preserved.
            with self._log_path.open("a", encoding="utf-8") as fh:
                fh.write(block)
        except OSError as exc:
            raise WikiStoreError(f"falha ao anexar ao log: {exc}") from exc

    @staticmethod
    def _render_log_block(entry: OperationLogEntry) -> str:
        op = (
            entry.operation.value
            if isinstance(entry.operation, OperationType)
            else str(entry.operation)
        )
        payload = json.dumps(
            {
                "id": entry.id,
                "timestamp": entry.timestamp.isoformat(),
                "operation": op,
                "document_id": entry.document_id,
                "affected_page_ids": entry.affected_page_ids,
                "summary": entry.summary,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        header = f"## {entry.timestamp.isoformat()} — {op}"
        doc = f" (documento: {entry.document_id})" if entry.document_id else ""
        summary = entry.summary or ""
        return (
            f"{header}{doc}\n\n"
            f"{summary}\n\n"
            f"<!-- log:{payload} -->\n\n"
        )

    def read_log_entries(self) -> list[OperationLogEntry]:
        """Parse ``log.md`` back into ordered :class:`OperationLogEntry` objects.

        Entries are returned in file (chronological) order.
        """
        if not self._log_path.exists():
            return []
        raw = self._log_path.read_text(encoding="utf-8")
        entries: list[OperationLogEntry] = []
        for match in re.finditer(r"<!--\s*log:(?P<data>.*?)-->", raw, flags=re.DOTALL):
            data = json.loads(match.group("data"))
            entries.append(
                OperationLogEntry(
                    id=data["id"],
                    timestamp=datetime.fromisoformat(data["timestamp"]),
                    operation=OperationType(data["operation"]),
                    document_id=data.get("document_id"),
                    affected_page_ids=list(data.get("affected_page_ids", [])),
                    summary=data.get("summary", ""),
                )
            )
        return entries

    # -- snapshot / restore (atomic ingestion rollback) ---------------------

    def snapshot(self) -> WikiSnapshot:
        """Capture the full wiki state so it can be restored later (R2.8, R2.10).

        Reads every page file plus ``index.md`` and ``log.md`` in their raw
        form. The result is sufficient for :meth:`restore` to revert the wiki
        exactly to this point -- including undoing page creations, content and
        index edits, and log appends made after the snapshot.
        """
        pages: dict[str, str] = {}
        for page_file in self._pages_dir.glob("*.md"):
            try:
                pages[page_file.stem] = page_file.read_text(encoding="utf-8")
            except OSError as exc:  # pragma: no cover - environment dependent
                raise WikiStoreError(
                    f"falha ao ler a página '{page_file.stem}' para snapshot: {exc}"
                ) from exc
        index = (
            self._index_path.read_text(encoding="utf-8")
            if self._index_path.exists()
            else _INDEX_HEADER
        )
        log = (
            self._log_path.read_text(encoding="utf-8")
            if self._log_path.exists()
            else _LOG_HEADER
        )
        return WikiSnapshot(pages=pages, index=index, log=log)

    def restore(self, snapshot: WikiSnapshot) -> None:
        """Revert the wiki exactly to the state captured in ``snapshot``.

        Pages created after the snapshot are removed, page contents are reset
        to their snapshot form, and ``index.md`` / ``log.md`` are rewritten to
        their snapshot contents. Used by the ingestion service to roll back all
        wiki edits (pages, index entries, log records) on any failure.
        """
        # Remove pages that did not exist in the snapshot.
        for existing in list(self._pages_dir.glob("*.md")):
            if existing.stem not in snapshot.pages:
                try:
                    existing.unlink()
                except OSError as exc:
                    raise WikiStoreError(
                        f"falha ao remover a página '{existing.stem}' no restore: {exc}"
                    ) from exc
        # Restore the raw content of every page that existed in the snapshot.
        for page_id, raw in snapshot.pages.items():
            self._atomic_write(self._page_path(page_id), raw)
        # Restore index and log verbatim.
        self._atomic_write(self._index_path, snapshot.index)
        self._atomic_write(self._log_path, snapshot.log)

    def _atomic_write(self, target: Path, text: str) -> None:
        """Write ``text`` to ``target`` atomically via a temp file + replace."""
        tmp = target.with_suffix(target.suffix + ".tmp")
        try:
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(target)
        except OSError as exc:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise WikiStoreError(
                f"falha ao gravar '{target.name}' no restore: {exc}"
            ) from exc

    # -- selective removal of derived content -------------------------------

    def remove_document_content(self, document_id: str) -> None:
        """Remove wiki content derived exclusively from ``document_id`` (R2.7).

        For each page:

        - if the document is its *only* source
          (``source_document_ids == [document_id]``), the page and its index
          entry are removed;
        - if the page has *multiple* sources, ``document_id`` is dropped from
          ``source_document_ids`` and the page is kept (its content, derived
          from other documents, is preserved);
        - pages that do not reference the document are left untouched.

        The operation is recorded in the append-only log as a REMOVE entry
        listing the affected pages. Index and log are kept in sync.
        """
        removed: list[str] = []
        updated: list[str] = []

        for page_id in self.list_page_ids():
            page = self.get_page(page_id)
            sources = page.source_document_ids
            if document_id not in sources:
                continue
            if sources == [document_id]:
                # Single-source page: purge page + index entry.
                self._delete_page_file(page_id)
                self._remove_index_entry(page_id)
                removed.append(page_id)
            else:
                # Multi-source page: drop this document, keep the page.
                page.source_document_ids = [
                    src for src in sources if src != document_id
                ]
                page.updated_at = datetime.now(page.updated_at.tzinfo)
                self._write_page_file(page)
                self._upsert_index_entry(page)
                updated.append(page_id)

        if not removed and not updated:
            return

        affected = sorted(removed + updated)
        summary = (
            f"Remoção do documento {document_id}: "
            f"{len(removed)} página(s) removida(s), "
            f"{len(updated)} página(s) atualizada(s)."
        )
        self.append_log(
            OperationLogEntry(
                id=str(uuid.uuid4()),
                timestamp=datetime.now(timezone.utc),
                operation=OperationType.REMOVE,
                document_id=document_id,
                affected_page_ids=affected,
                summary=summary,
            )
        )

    def _delete_page_file(self, page_id: str) -> None:
        target = self._page_path(page_id)
        try:
            target.unlink(missing_ok=True)
        except OSError as exc:
            raise WikiStoreError(
                f"falha ao remover a página '{page_id}': {exc}"
            ) from exc

    def _remove_index_entry(self, page_id: str) -> None:
        """Drop the index entry for ``page_id`` if present."""
        index = self._read_index()
        remaining = [e for e in index.entries if e.page_id != page_id]
        if len(remaining) != len(index.entries):
            self._write_index(WikiIndex(entries=remaining))

    # -- lint (integrity verification + idempotent auto-repair) -------------

    def lint(self) -> LintReport:
        """Verify and auto-repair wiki integrity, returning a report (R7.4-7.6).

        Three classes of issue are checked and, where safe, fixed in place so
        the invariants of Property 14 hold afterwards:

        1. ``missing_index_entry`` -- ``index.md`` must contain **exactly one**
           entry per existing page. A page with no entry gets one added; an
           orphan entry (pointing to a page that no longer exists) is removed.
        2. ``broken_link`` -- any id in a page's ``related_page_ids`` that does
           not correspond to an existing page is dropped from that page.
        3. ``stale_cross_ref`` -- a duplicated id in ``related_page_ids`` is a
           redundant, out-of-date reference; duplicates are collapsed while the
           first occurrence is kept.

        Only structural/link hygiene is repaired -- curated page *content* is
        never altered. Every applied fix is recorded as a :class:`LintIssue`
        with ``auto_fixed=True``.

        **Idempotence** (Property 14): running ``lint`` again over an
        already-healthy wiki finds nothing to do and returns an empty report
        (``issues == []``, ``fixed_count == 0``); in that case no LINT entry is
        appended, keeping the operation log free of no-op noise. A LINT entry
        is logged only when at least one fix was applied.
        """
        issues: list[LintIssue] = []
        page_ids = set(self.list_page_ids())

        # 1. Index integrity: remove orphan entries, then add missing ones.
        index = self._read_index()
        indexed_ids = {e.page_id for e in index.entries}

        orphan_entries = [e for e in index.entries if e.page_id not in page_ids]
        surviving = [e for e in index.entries if e.page_id in page_ids]
        # Collapse any duplicate entries for the same page (keep the first).
        deduped: list[WikiIndexEntry] = []
        seen_entry_ids: set[str] = set()
        removed_duplicate = False
        for entry in surviving:
            if entry.page_id in seen_entry_ids:
                removed_duplicate = True
                continue
            seen_entry_ids.add(entry.page_id)
            deduped.append(entry)

        index_dirty = bool(orphan_entries) or removed_duplicate
        for orphan in orphan_entries:
            issues.append(
                LintIssue(
                    kind="missing_index_entry",
                    page_id=orphan.page_id,
                    detail=(
                        f"entrada de índice órfã para página inexistente "
                        f"'{orphan.page_id}' removida"
                    ),
                    auto_fixed=True,
                )
            )

        # Add index entries for pages that have none.
        for page_id in sorted(page_ids - indexed_ids):
            page = self.get_page(page_id)
            deduped.append(
                WikiIndexEntry(
                    page_id=page.id,
                    title=page.title,
                    topic=page.topic,
                    path=str(self._page_path(page.id)),
                )
            )
            index_dirty = True
            issues.append(
                LintIssue(
                    kind="missing_index_entry",
                    page_id=page_id,
                    detail=f"entrada de índice ausente para página '{page_id}' adicionada",
                    auto_fixed=True,
                )
            )

        if index_dirty:
            self._write_index(WikiIndex(entries=deduped))

        # 2 & 3. Per-page cross-link hygiene: broken links + stale duplicates.
        for page_id in sorted(page_ids):
            page = self.get_page(page_id)
            related = page.related_page_ids
            cleaned: list[str] = []
            seen: set[str] = set()
            page_issues: list[LintIssue] = []
            for ref in related:
                if ref not in page_ids:
                    page_issues.append(
                        LintIssue(
                            kind="broken_link",
                            page_id=page_id,
                            detail=(
                                f"cross-link quebrado '{ref}' removido da página "
                                f"'{page_id}'"
                            ),
                            auto_fixed=True,
                        )
                    )
                    continue
                if ref in seen:
                    page_issues.append(
                        LintIssue(
                            kind="stale_cross_ref",
                            page_id=page_id,
                            detail=(
                                f"cross-ref duplicado '{ref}' colapsado na página "
                                f"'{page_id}'"
                            ),
                            auto_fixed=True,
                        )
                    )
                    continue
                seen.add(ref)
                cleaned.append(ref)

            if cleaned != related:
                # Rewrite the page in place, preserving all curated content.
                page.related_page_ids = cleaned
                self._write_page_file(page)
                self._upsert_index_entry(page)
            issues.extend(page_issues)

        fixed_count = sum(1 for issue in issues if issue.auto_fixed)

        # Idempotence: only log when something actually changed.
        if issues:
            self.append_log(
                OperationLogEntry(
                    id=str(uuid.uuid4()),
                    timestamp=datetime.now(timezone.utc),
                    operation=OperationType.LINT,
                    document_id=None,
                    affected_page_ids=sorted(
                        {issue.page_id for issue in issues if issue.page_id in page_ids}
                    ),
                    summary=(
                        f"Lint: {len(issues)} problema(s) detectado(s), "
                        f"{fixed_count} auto-corrigido(s)."
                    ),
                )
            )

        return LintReport(issues=issues, fixed_count=fixed_count)


# Design-fidelity alias: the design names this component "Base_de_Conhecimento_Wiki".
Base_de_Conhecimento_Wiki = WikiStore


__all__ = [
    "WikiStore",
    "WikiSnapshot",
    "LintIssue",
    "LintReport",
    "Base_de_Conhecimento_Wiki",
    "WikiStoreError",
]
