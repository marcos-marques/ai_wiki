/*
 * Componente de upload de documentos (task 14.2, R1, R6.1).
 *
 * Oferece duas formas de escolher arquivos:
 *   - Drag-and-drop sobre a zona de soltar.
 *   - Seleção múltipla via <input type="file" multiple>.
 *
 * Ao confirmar o envio, delega ao pai (onUpload) — que chama uploadDocuments —
 * e recebe de volta o resultado por arquivo (aceitos/rejeitados). O componente
 * exibe:
 *   - a lista de arquivos escolhidos antes do envio (com um aviso visual
 *     quando o lote sai da faixa 1..20; a validação dura é do backend);
 *   - o resultado por arquivo após o envio (R1.8), com o motivo de rejeição;
 *   - a mensagem de erro da API quando o lote inteiro é recusado (ex.: HTTP
 *     400 com lote inválido) (R6.1).
 *
 * A remoção/confirmação e o reprocessamento NÃO são desta tarefa (14.3); este
 * componente foca exclusivamente em enviar e mostrar o resultado do envio.
 */

import { useRef, useState } from "react";
import type { UploadResultItem } from "../../api/types";
import { MAX_FILES_PER_BATCH } from "./constants";

export interface DocumentUploadProps {
  /** Envia os arquivos e resolve com o resultado por arquivo (ou rejeita). */
  onUpload: (files: File[]) => Promise<UploadResultItem[]>;
  /** Chamado após um envio bem-sucedido, para o pai recarregar a lista. */
  onUploaded?: () => void;
  /** Desabilita a interação (ex.: enquanto outra operação corre). */
  disabled?: boolean;
}

export function DocumentUpload({
  onUpload,
  onUploaded,
  disabled = false,
}: DocumentUploadProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [selected, setSelected] = useState<File[]>([]);
  const [dragActive, setDragActive] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [results, setResults] = useState<UploadResultItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const busy = disabled || submitting;
  const outOfRange =
    selected.length > 0 &&
    (selected.length < 1 || selected.length > MAX_FILES_PER_BATCH);

  function addFiles(files: FileList | null) {
    if (!files || files.length === 0) {
      return;
    }
    setResults(null);
    setError(null);
    setSelected((prev) => [...prev, ...Array.from(files)]);
  }

  function handleDrop(event: React.DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragActive(false);
    if (busy) {
      return;
    }
    addFiles(event.dataTransfer.files);
  }

  function handleDragOver(event: React.DragEvent<HTMLDivElement>) {
    event.preventDefault();
    if (!busy) {
      setDragActive(true);
    }
  }

  function handleDragLeave(event: React.DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragActive(false);
  }

  function removeSelected(index: number) {
    setSelected((prev) => prev.filter((_, i) => i !== index));
  }

  function clearSelection() {
    setSelected([]);
    setResults(null);
    setError(null);
    if (inputRef.current) {
      inputRef.current.value = "";
    }
  }

  async function handleSubmit() {
    if (selected.length === 0 || busy) {
      return;
    }
    setSubmitting(true);
    setError(null);
    setResults(null);
    try {
      const items = await onUpload(selected);
      setResults(items);
      setSelected([]);
      if (inputRef.current) {
        inputRef.current.value = "";
      }
      onUploaded?.();
    } catch (err) {
      // R6.1: exibe a mensagem amigável retornada pela API (ex.: lote inválido).
      setError(err instanceof Error ? err.message : "Falha no upload.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <section className="doc-upload" aria-label="Upload de documentos">
      <div
        className={`doc-dropzone${dragActive ? " doc-dropzone--active" : ""}`}
        onDrop={handleDrop}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        data-testid="dropzone"
      >
        <p className="doc-dropzone__hint">
          Arraste e solte arquivos aqui, ou
        </p>
        <button
          type="button"
          className="btn btn--secondary"
          onClick={() => inputRef.current?.click()}
          disabled={busy}
        >
          Selecionar arquivos
        </button>
        <input
          ref={inputRef}
          type="file"
          multiple
          className="doc-file-input"
          aria-label="Selecionar arquivos"
          onChange={(event) => addFiles(event.target.files)}
          disabled={busy}
        />
      </div>

      {selected.length > 0 && (
        <div className="doc-selected">
          <ul className="doc-selected__list" aria-label="Arquivos selecionados">
            {selected.map((file, index) => (
              <li key={`${file.name}-${index}`} className="doc-selected__item">
                <span className="doc-selected__name">{file.name}</span>
                <button
                  type="button"
                  className="doc-selected__remove"
                  aria-label={`Remover ${file.name} da seleção`}
                  onClick={() => removeSelected(index)}
                  disabled={busy}
                >
                  ×
                </button>
              </li>
            ))}
          </ul>

          {outOfRange && (
            <p className="doc-upload__warning" role="alert">
              Selecione de 1 a {MAX_FILES_PER_BATCH} arquivos por envio.
            </p>
          )}

          <div className="doc-upload__actions">
            <button
              type="button"
              className="btn btn--primary"
              onClick={handleSubmit}
              disabled={busy}
            >
              {submitting
                ? "Enviando…"
                : `Enviar ${selected.length} arquivo(s)`}
            </button>
            <button
              type="button"
              className="btn btn--secondary"
              onClick={clearSelection}
              disabled={busy}
            >
              Limpar
            </button>
          </div>
        </div>
      )}

      {error && (
        <p className="doc-upload__error" role="alert">
          {error}
        </p>
      )}

      {results && results.length > 0 && (
        <div className="doc-upload__results" aria-label="Resultado do envio">
          <h3 className="doc-upload__results-title">Resultado do envio</h3>
          <ul className="doc-upload__results-list">
            {results.map((item, index) => (
              <li
                key={`${item.filename}-${index}`}
                className={`doc-result doc-result--${
                  item.accepted ? "ok" : "rejected"
                }`}
              >
                <span className="doc-result__name">{item.filename}</span>
                <span className="doc-result__status">
                  {item.accepted
                    ? "Aceito"
                    : `Rejeitado: ${item.reason ?? "motivo não informado"}`}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

export default DocumentUpload;
