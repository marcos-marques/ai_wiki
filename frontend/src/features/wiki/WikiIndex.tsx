/*
 * Índice/sumário de navegação da Wiki (task 21.1, R8.1).
 *
 * Lista as Paginas_Wiki compiladas (a partir de GET /wiki/pages), exibindo,
 * para cada uma, seu título e seu tópico. Cada item é um botão selecionável
 * que solicita a abertura da página correspondente (o carregamento do detalhe
 * é responsabilidade do WikiArea). A página atualmente aberta recebe destaque
 * (`wiki-index__item--active` + aria-current) para orientação do usuário.
 *
 * Quando a lista está vazia, o estado de "wiki vazia" (R8.5) é tratado pelo
 * WikiArea; aqui assumimos ao menos uma página.
 */

import type { WikiPageSummary } from "../../api/types";

export interface WikiIndexProps {
  pages: WikiPageSummary[];
  /** page_id atualmente aberto (para destaque), ou null. */
  activePageId: string | null;
  /** Solicita a abertura de uma página pelo seu id. */
  onSelect: (pageId: string) => void;
}

export function WikiIndex({ pages, activePageId, onSelect }: WikiIndexProps) {
  return (
    <nav className="wiki-index" aria-label="Índice de páginas da wiki">
      <ul className="wiki-index__list">
        {pages.map((page) => {
          const isActive = page.page_id === activePageId;
          return (
            <li key={page.page_id}>
              <button
                type="button"
                className={`wiki-index__item${
                  isActive ? " wiki-index__item--active" : ""
                }`}
                aria-current={isActive ? "true" : undefined}
                onClick={() => onSelect(page.page_id)}
                data-testid="wiki-index-item"
              >
                <span className="wiki-index__title">{page.title}</span>
                <span className="wiki-index__topic">{page.topic}</span>
              </button>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

export default WikiIndex;
