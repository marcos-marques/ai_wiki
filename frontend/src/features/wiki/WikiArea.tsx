/*
 * Área de navegação da Wiki (tasks 21.1 + 21.2).
 *
 * Orquestra a navegação pelas Paginas_Wiki compiladas:
 *
 *   - R8.1: carrega o índice via listWikiPages() e o exibe (título + tópico).
 *   - R8.2: ao selecionar uma página, carrega o detalhe via getWikiPage(id) e
 *           renderiza o Markdown curado.
 *   - R8.3/R8.4: exibe os relacionados (`related`) como chips navegáveis;
 *           clicar em um deles abre a página-alvo, que por sua vez mostra os
 *           seus próprios relacionados (o mesmo fluxo de open()).
 *   - R8.5: quando o índice está vazio, exibe o estado de "wiki vazia".
 *   - R8.6: área somente leitura — nenhuma affordance de edição de relações.
 *
 * As dependências da API são injetáveis (default: client real) para permitir
 * o mock nos testes de UI (task 21.3), seguindo o padrão de DocumentsArea.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import "./wiki.css";
import {
  getWikiPage as defaultGetWikiPage,
  listWikiPages as defaultListWikiPages,
} from "../../api/client";
import type { WikiPage, WikiPageSummary } from "../../api/types";
import { WikiIndex } from "./WikiIndex";
import { WikiPageDetail } from "./WikiPageDetail";

export interface WikiAreaProps {
  /** Injetáveis para teste; por padrão usam o client real da API. */
  listWikiPages?: () => Promise<WikiPageSummary[]>;
  getWikiPage?: (pageId: string) => Promise<WikiPage>;
}

export function WikiArea({
  listWikiPages = defaultListWikiPages,
  getWikiPage = defaultGetWikiPage,
}: WikiAreaProps = {}) {
  const [pages, setPages] = useState<WikiPageSummary[]>([]);
  const [indexLoading, setIndexLoading] = useState(true);
  const [indexError, setIndexError] = useState<string | null>(null);

  const [activePageId, setActivePageId] = useState<string | null>(null);
  const [page, setPage] = useState<WikiPage | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  const mountedRef = useRef(true);
  // Sequenciador para descartar respostas obsoletas em navegações rápidas
  // (ex.: clicar em vários relacionados em sequência).
  const requestSeqRef = useRef(0);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  // Carga inicial do índice (R8.1).
  useEffect(() => {
    void (async () => {
      try {
        const result = await listWikiPages();
        if (!mountedRef.current) return;
        setPages(result);
        setIndexError(null);
      } catch (err) {
        if (!mountedRef.current) return;
        setIndexError(
          err instanceof Error
            ? err.message
            : "Falha ao carregar o índice da wiki.",
        );
      } finally {
        if (mountedRef.current) setIndexLoading(false);
      }
    })();
  }, [listWikiPages]);

  // Abre uma página pelo id: carrega o detalhe e o exibe (R8.2/R8.4).
  const open = useCallback(
    async (pageId: string) => {
      const seq = requestSeqRef.current + 1;
      requestSeqRef.current = seq;

      setActivePageId(pageId);
      setDetailLoading(true);
      setDetailError(null);

      try {
        const result = await getWikiPage(pageId);
        // Ignora respostas de uma seleção anterior já substituída.
        if (!mountedRef.current || requestSeqRef.current !== seq) return;
        setPage(result);
      } catch (err) {
        if (!mountedRef.current || requestSeqRef.current !== seq) return;
        setPage(null);
        setDetailError(
          err instanceof Error ? err.message : "Falha ao carregar a página.",
        );
      } finally {
        if (mountedRef.current && requestSeqRef.current === seq) {
          setDetailLoading(false);
        }
      }
    },
    [getWikiPage],
  );

  const isEmpty = !indexLoading && !indexError && pages.length === 0;

  return (
    <section aria-label="Wiki" className="wiki-area">
      <h2 className="card-title">Wiki</h2>

      {indexLoading ? (
        <p className="muted" role="status" data-testid="wiki-index-loading">
          Carregando índice da wiki…
        </p>
      ) : indexError ? (
        <p className="wiki-detail__error" role="alert">
          {indexError}
        </p>
      ) : isEmpty ? (
        // R8.5: estado de wiki vazia.
        <p className="muted" data-testid="wiki-empty">
          Ainda não há páginas de conhecimento compiladas. Envie documentos na
          área de Documentos para que a wiki seja gerada.
        </p>
      ) : (
        <div className="wiki-layout">
          <WikiIndex
            pages={pages}
            activePageId={activePageId}
            onSelect={open}
          />
          <WikiPageDetail
            page={page}
            isLoading={detailLoading}
            error={detailError}
            onNavigateRelated={open}
          />
        </div>
      )}
    </section>
  );
}

export default WikiArea;
