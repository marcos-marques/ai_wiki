/*
 * Seletor de Escopo_de_Documentos do chat (task 22.2, R5.11).
 *
 * Em vez de listar TODOS os documentos como chips (o que não escala), este
 * controle oferece uma BUSCA POR NOME: o usuário digita parte do nome de um
 * documento, escolhe um resultado e ele é adicionado ao escopo. Ao adicionar
 * um documento, os seus RELACIONADOS DIRETOS (via Cross_Links das páginas de
 * wiki) são incluídos automaticamente no escopo — a inclusão é feita pelo
 * ChatView, que consulta listRelatedDocuments(id).
 *
 * O escopo atual é mostrado como chips REMOVÍVEIS: cada chip tem um "×" que
 * remove aquele documento individualmente (inclusive os incluídos como
 * relacionados). Sem escopo, a consulta usa a base inteira (comportamento
 * padrão): o ChatView envia sendMessage sem `document_ids`.
 */

import { useMemo, useRef, useState } from "react";
import type { DocumentListItem } from "../../api/types";

/** Máximo de resultados exibidos na lista de busca. */
const MAX_RESULTS = 8;

/** Um documento do escopo atual (id + nome para exibição no chip). */
export interface ScopeDocument {
  id: string;
  name: string;
}

export interface ScopeSelectorProps {
  /** Documentos disponíveis (fonte da busca por nome). */
  documents: DocumentListItem[];
  /** Documentos atualmente no escopo (chips removíveis). */
  selectedDocuments: ScopeDocument[];
  /** true enquanto a lista de documentos está sendo carregada. */
  isLoading: boolean;
  /** Mensagem de erro ao carregar os documentos, ou null. */
  error: string | null;
  /**
   * Adiciona um documento ao escopo (o ChatView também inclui os relacionados
   * diretos automaticamente).
   */
  onAdd: (documentId: string) => void;
  /** Remove um documento do escopo pelo seu id. */
  onRemove: (documentId: string) => void;
  /** Limpa todo o escopo (volta à base inteira). */
  onClear: () => void;
}

export function ScopeSelector({
  documents,
  selectedDocuments,
  isLoading,
  error,
  onAdd,
  onRemove,
  onClear,
}: ScopeSelectorProps) {
  const [query, setQuery] = useState("");
  const inputRef = useRef<HTMLInputElement | null>(null);

  const selectedIds = useMemo(
    () => new Set(selectedDocuments.map((d) => d.id)),
    [selectedDocuments],
  );
  const hasSelection = selectedDocuments.length > 0;

  // Filtra por substring (case-insensitive) no nome, ignorando os já
  // selecionados, e limita a MAX_RESULTS.
  const results = useMemo(() => {
    const term = query.trim().toLowerCase();
    if (term.length === 0) return [];
    return documents
      .filter(
        (doc) =>
          !selectedIds.has(doc.id) &&
          doc.name.toLowerCase().includes(term),
      )
      .slice(0, MAX_RESULTS);
  }, [query, documents, selectedIds]);

  const handleAdd = (documentId: string) => {
    onAdd(documentId);
    setQuery("");
    inputRef.current?.focus();
  };

  return (
    <div className="chat-scope" data-testid="chat-scope">
      <div className="chat-scope__header">
        <span className="chat-scope__label" id="chat-scope-label">
          Escopo de documentos
        </span>
        {hasSelection ? (
          <button
            type="button"
            className="chat-scope__clear"
            onClick={onClear}
            data-testid="chat-scope-clear"
          >
            Limpar escopo
          </button>
        ) : null}
      </div>

      {isLoading ? (
        <p className="muted" role="status" data-testid="chat-scope-loading">
          Carregando documentos…
        </p>
      ) : error ? (
        <p className="chat-scope__error" role="alert">
          {error}
        </p>
      ) : (
        <>
          <p className="muted chat-scope__hint">
            {hasSelection
              ? "A pergunta será respondida apenas com os documentos do escopo (e seus relacionados)."
              : "Busque um documento por nome para restringir a pergunta. Sem escopo, a pergunta usa a base inteira."}
          </p>

          {/* Busca por nome (filtro client-side). */}
          <div className="chat-scope__search">
            <label className="sr-only" htmlFor="chat-scope-search-input">
              Buscar documento por nome
            </label>
            <input
              id="chat-scope-search-input"
              ref={inputRef}
              type="text"
              className="chat-scope__search-input"
              placeholder="Buscar documento por nome…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              disabled={documents.length === 0}
              autoComplete="off"
              role="combobox"
              aria-expanded={results.length > 0}
              aria-controls="chat-scope-results"
              aria-labelledby="chat-scope-label"
              data-testid="chat-scope-search"
            />

            {query.trim().length > 0 ? (
              results.length > 0 ? (
                <ul
                  id="chat-scope-results"
                  className="chat-scope__results"
                  role="listbox"
                  aria-label="Resultados da busca"
                >
                  {results.map((doc) => (
                    <li key={doc.id} role="presentation">
                      <button
                        type="button"
                        role="option"
                        aria-selected="false"
                        className="chat-scope__result"
                        onClick={() => handleAdd(doc.id)}
                        data-testid="chat-scope-result"
                        data-doc-id={doc.id}
                        title={doc.name}
                      >
                        <span className="chat-scope__result-check" aria-hidden="true">
                          +
                        </span>
                        <span className="chat-scope__result-label">
                          {doc.name}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              ) : (
                <p
                  className="muted chat-scope__no-results"
                  role="status"
                  data-testid="chat-scope-no-results"
                >
                  Nenhum documento encontrado.
                </p>
              )
            ) : null}
          </div>

          {documents.length === 0 ? (
            <p className="muted chat-scope__empty" data-testid="chat-scope-empty">
              Nenhum documento disponível. A consulta usará a base inteira.
            </p>
          ) : null}

          {/* Escopo atual: chips removíveis. */}
          {hasSelection ? (
            <ul
              className="chat-scope__chips"
              aria-label="Documentos no escopo"
            >
              {selectedDocuments.map((doc) => (
                <li key={doc.id}>
                  <span
                    className="chat-scope__chip"
                    data-testid="chat-scope-chip"
                    data-doc-id={doc.id}
                    title={doc.name}
                  >
                    <span className="chat-scope__chip-label">{doc.name}</span>
                    <button
                      type="button"
                      className="chat-scope__chip-remove"
                      onClick={() => onRemove(doc.id)}
                      data-testid="chat-scope-chip-remove"
                      data-doc-id={doc.id}
                      aria-label={`Remover ${doc.name} do escopo`}
                    >
                      <span aria-hidden="true">×</span>
                    </button>
                  </span>
                </li>
              ))}
            </ul>
          ) : null}
        </>
      )}
    </div>
  );
}

export default ScopeSelector;
