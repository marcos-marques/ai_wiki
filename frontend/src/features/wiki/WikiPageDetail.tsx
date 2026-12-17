/*
 * Detalhe de uma Pagina_Wiki aberta (task 21.1 + 21.2).
 *
 * Exibe o cabeçalho (título + tópico), o conteúdo Markdown curado (via
 * WikiMarkdown, R8.2) e a seção de relacionados navegáveis (via WikiRelated,
 * R8.3/R8.4). Os estados de carregamento e de erro do detalhe são passados
 * pelo WikiArea; aqui tratamos a renderização de cada um deles.
 */

import type { WikiPage } from "../../api/types";
import { WikiMarkdown } from "./WikiMarkdown";
import { WikiRelated } from "./WikiRelated";

export interface WikiPageDetailProps {
  page: WikiPage | null;
  isLoading: boolean;
  error: string | null;
  /** Abre a página-alvo de um relacionado (R8.4). */
  onNavigateRelated: (pageId: string) => void;
}

export function WikiPageDetail({
  page,
  isLoading,
  error,
  onNavigateRelated,
}: WikiPageDetailProps) {
  if (isLoading) {
    return (
      <div
        className="wiki-detail wiki-detail--status"
        role="status"
        aria-label="Carregando página"
        data-testid="wiki-detail-loading"
      >
        <p className="muted">Carregando página…</p>
      </div>
    );
  }

  if (error) {
    return (
      <div className="wiki-detail wiki-detail--status">
        <p className="wiki-detail__error" role="alert">
          {error}
        </p>
      </div>
    );
  }

  if (!page) {
    return (
      <div
        className="wiki-detail wiki-detail--status"
        data-testid="wiki-detail-placeholder"
      >
        <p className="muted">
          Selecione uma página no índice para ver o seu conteúdo.
        </p>
      </div>
    );
  }

  return (
    <article className="wiki-detail" aria-label={`Página: ${page.title}`}>
      <header className="wiki-detail__header">
        <h3 className="wiki-detail__title">{page.title}</h3>
        <span className="wiki-detail__topic">{page.topic}</span>
      </header>

      {/*
       * Layout de duas colunas: o corpo da página à esquerda e o painel de
       * relacionados à direita (em telas estreitas, empilha — ver wiki.css).
       */}
      <div className="wiki-detail__body">
        <div className="wiki-detail__main">
          <WikiMarkdown content={page.content} />
        </div>

        {page.related.length > 0 ? (
          <aside
            className="wiki-detail__aside"
            aria-label="Painel de relacionados"
          >
            <WikiRelated
              related={page.related}
              onNavigate={onNavigateRelated}
            />
          </aside>
        ) : null}
      </div>
    </article>
  );
}

export default WikiPageDetail;
