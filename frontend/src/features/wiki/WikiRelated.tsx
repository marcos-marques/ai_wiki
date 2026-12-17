/*
 * Relacionados navegáveis de uma Pagina_Wiki (task 21.2, R8.3 / R8.4 / R8.6).
 *
 * Renderiza os Cross_Links automáticos da página aberta como chips/links
 * navegáveis, usando o campo `related` (lista de {page_id, title, topic}) já
 * resolvido pelo backend (GET /wiki/pages/{id}). Clicar em um relacionado
 * solicita a abertura da página-alvo (o WikiArea recarrega o detalhe, que por
 * sua vez exibe os próprios relacionados da nova página — R8.4).
 *
 * A área é SOMENTE LEITURA (R8.6): apenas expõe os relacionamentos gerados na
 * ingestão, sem qualquer affordance de criação/edição/remoção de relações.
 */

import type { RelatedPage } from "../../api/types";

export interface WikiRelatedProps {
  related: RelatedPage[];
  /** Abre a página-alvo de um relacionado. */
  onNavigate: (pageId: string) => void;
}

export function WikiRelated({ related, onNavigate }: WikiRelatedProps) {
  if (related.length === 0) {
    return null;
  }

  return (
    <div
      className="wiki-related"
      role="group"
      aria-label="Páginas relacionadas"
      data-testid="wiki-related"
    >
      <span className="wiki-related__label">Relacionados:</span>
      <ul className="wiki-related__chips">
        {related.map((page) => (
          <li key={page.page_id}>
            <button
              type="button"
              className="wiki-related__chip"
              data-testid="wiki-related-chip"
              onClick={() => onNavigate(page.page_id)}
              title={`${page.title} — ${page.topic}`}
            >
              <span className="wiki-related__chip-title">{page.title}</span>
              <span className="wiki-related__chip-topic">{page.topic}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

export default WikiRelated;
