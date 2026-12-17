import type { SourceReference } from "../../api/types";
import "./SourceReferences.css";

/**
 * Exibição das referências de origem (citações) de uma resposta do assistente
 * (task 15.2).
 *
 * Distingue visualmente as duas origens possíveis (R5.5, R3.5):
 *   - kind "wiki_page"  → citação de uma Pagina_Wiki (recuperação primária).
 *   - kind "chunk"      → citação de um Chunk/Documento do Fallback_Vetorial.
 *
 * Cada referência vira um chip; o conjunto recebe um cabeçalho curto ("Fontes:")
 * e os chips fluem em linha (wrap). A distinção é feita por cor e ícone:
 *   - wiki_page: tom teal (--color-secondary), ícone de página "📄".
 *   - chunk:     tom neutro (--color-text-muted), ícone de documento "🗎".
 */

interface SourceReferencesProps {
  sources: SourceReference[];
}

/**
 * Rótulo legível para uma referência.
 *
 * - wiki_page usa o título da página; recorre ao nome do documento e, por fim,
 *   a um rótulo genérico quando ambos ausentes.
 * - chunk usa o nome do documento, com o mesmo encadeamento de fallback.
 */
function referenceLabel(source: SourceReference): string {
  if (source.kind === "wiki_page") {
    return source.page_title ?? source.document_name ?? "Página da wiki";
  }
  return source.document_name ?? source.page_title ?? "Documento";
}

/** Uma chave estável o suficiente para a lista de chips. */
function referenceKey(source: SourceReference, index: number): string {
  const id =
    source.kind === "wiki_page"
      ? source.page_id ?? source.document_id
      : source.document_id ?? source.page_id;
  return `${source.kind}-${id ?? "anon"}-${index}`;
}

export function SourceReferences({ sources }: SourceReferencesProps) {
  // Sem fontes: nada é renderizado (mantém a bolha limpa).
  if (sources.length === 0) {
    return null;
  }

  return (
    <div className="sources" role="group" aria-label="Fontes da resposta">
      <span className="sources__label">Fontes:</span>
      <ul className="sources__chips">
        {sources.map((source, index) => {
          const isWiki = source.kind === "wiki_page";
          const label = referenceLabel(source);
          const typeLabel = isWiki ? "Página da wiki" : "Documento";
          return (
            <li key={referenceKey(source, index)}>
              <span
                className={`sources__chip sources__chip--${
                  isWiki ? "wiki" : "chunk"
                }`}
                data-testid="source-chip"
                data-kind={source.kind}
                title={`${typeLabel}: ${label}`}
              >
                <span className="sources__chip-icon" aria-hidden="true">
                  {isWiki ? "📄" : "🗎"}
                </span>
                <span className="sources__chip-type sr-only">{typeLabel}</span>
                <span className="sources__chip-label">{label}</span>
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

export default SourceReferences;
