"""Smoke test: Lint sobre uma wiki íntegra (task 6.7).

Cobre o cenário nominal da operação de Lint do WikiStore (R7.6): rodar ``lint``
sobre uma wiki pequena, mas *íntegra* — páginas com cross-links válidos entre si
e um índice consistente mantido via ``create_page`` — não deve encontrar nada a
corrigir.

O teste confirma que:

- o :class:`LintReport` tem ``issues == []`` e ``fixed_count == 0`` (nenhuma
  correção; integridade preservada);
- nenhuma entrada ``LINT`` é anexada ao log quando não há correções (o log não
  acumula ruído de operações no-op — comportamento da task 6.4).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.enums import OperationType
from app.models.domain import WikiPage
from app.stores.wiki_store import WikiStore


@pytest.fixture()
def store(tmp_path: Path) -> WikiStore:
    return WikiStore(base_dir=tmp_path / "wiki")


def _page(page_id: str, **overrides) -> WikiPage:
    data = {
        "id": page_id,
        "path": f"pages/{page_id}.md",
        "title": f"Título {page_id}",
        "topic": "tópico",
        "content": f"Conteúdo da página {page_id}",
        "related_page_ids": [],
        "source_document_ids": ["doc-1"],
    }
    data.update(overrides)
    return WikiPage(**data)


def _build_healthy_wiki(store: WikiStore) -> None:
    """Monta uma wiki pequena e íntegra: cross-links válidos e índice consistente.

    Três páginas que se referenciam mutuamente, apenas com ids existentes e sem
    duplicatas. Cada ``create_page`` mantém exatamente uma entrada de índice,
    logo a wiki resultante satisfaz os invariantes verificados pelo Lint.
    """
    store.create_page(_page("p1", related_page_ids=["p2", "p3"]))
    store.create_page(_page("p2", related_page_ids=["p1"]))
    store.create_page(_page("p3", related_page_ids=["p1", "p2"]))


def test_lint_on_healthy_wiki_reports_no_fixes(store: WikiStore):
    """Lint sobre wiki íntegra retorna relatório vazio (R7.6)."""
    _build_healthy_wiki(store)

    report = store.lint()

    assert report.issues == []
    assert report.fixed_count == 0


def test_lint_on_healthy_wiki_logs_no_lint_entry(store: WikiStore):
    """Sem correções, nenhuma entrada LINT é anexada ao log (task 6.4)."""
    _build_healthy_wiki(store)

    store.lint()

    log = store.read_log_entries()
    assert not any(e.operation == OperationType.LINT for e in log)


def test_lint_preserves_healthy_wiki_pages_and_index(store: WikiStore):
    """Integridade preservada: páginas, cross-links e índice ficam intactos."""
    _build_healthy_wiki(store)

    store.lint()

    # Páginas e seus cross-links continuam exatamente como criados.
    assert store.list_page_ids() == ["p1", "p2", "p3"]
    assert store.get_page("p1").related_page_ids == ["p2", "p3"]
    assert store.get_page("p2").related_page_ids == ["p1"]
    assert store.get_page("p3").related_page_ids == ["p1", "p2"]

    # Índice segue com exatamente uma entrada por página, sem duplicatas.
    index = store.read_index()
    page_ids = [e.page_id for e in index.entries]
    assert sorted(page_ids) == ["p1", "p2", "p3"]
    assert len(page_ids) == len(set(page_ids))
