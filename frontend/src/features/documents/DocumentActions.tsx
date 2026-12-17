/*
 * Ações por linha de documento (task 14.3, R4.2, R4.4, R4.5).
 *
 * Renderiza, para cada documento na lista, os controles de gerenciamento:
 *   - "Remover": abre um diálogo de CONFIRMAÇÃO (ConfirmDialog). Só ao confirmar
 *     a ação é executada; ao concluir, o pai atualiza a lista (R4.2, R4.4).
 *   - "Reprocessar": visível APENAS quando o status é "falha no processamento".
 *     Ao clicar, dispara o reprocessamento (R4.5).
 *
 * Este componente é "burro" em relação à API: recebe os callbacks já ligados
 * (onDelete / onReprocess) pelo DocumentsArea, que injeta deleteDocument /
 * reprocessDocument e cuida do refresh da lista. Aqui só controlamos o estado
 * local do diálogo de confirmação e o estado "ocupado" enquanto a promise corre.
 */

import { useState } from "react";
import type { DocumentListItem } from "../../api/types";
import { ConfirmDialog } from "./ConfirmDialog";

export interface DocumentActionsProps {
  doc: DocumentListItem;
  /** Executa a remoção do documento e resolve quando concluída. */
  onDelete: (doc: DocumentListItem) => Promise<void>;
  /** Executa o reprocessamento de um documento em falha. */
  onReprocess: (doc: DocumentListItem) => Promise<void>;
}

export function DocumentActions({
  doc,
  onDelete,
  onReprocess,
}: DocumentActionsProps) {
  const [confirming, setConfirming] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [reprocessing, setReprocessing] = useState(false);

  const failed = doc.status === "falha no processamento";
  const busy = deleting || reprocessing;

  async function handleConfirmDelete() {
    setDeleting(true);
    try {
      // O pai (DocumentsArea) chama deleteDocument e, em sucesso, o refresh().
      // Erros são tratados/exibidos pelo pai; aqui apenas fechamos o diálogo.
      await onDelete(doc);
    } finally {
      setDeleting(false);
      setConfirming(false);
    }
  }

  async function handleReprocess() {
    setReprocessing(true);
    try {
      await onReprocess(doc);
    } finally {
      setReprocessing(false);
    }
  }

  return (
    <div className="doc-actions">
      {failed && (
        <button
          type="button"
          className="btn btn--secondary doc-actions__btn"
          onClick={() => void handleReprocess()}
          disabled={busy}
        >
          {reprocessing ? "Reprocessando…" : "Reprocessar"}
        </button>
      )}

      <button
        type="button"
        className="btn btn--danger doc-actions__btn"
        onClick={() => setConfirming(true)}
        disabled={busy}
      >
        Remover
      </button>

      {confirming && (
        <ConfirmDialog
          title="Remover documento"
          message={`Tem certeza de que deseja remover "${doc.name}"? Esta ação remove o arquivo e o conhecimento derivado dele, e não pode ser desfeita.`}
          confirmLabel="Remover"
          cancelLabel="Cancelar"
          destructive
          busy={deleting}
          onConfirm={() => void handleConfirmDelete()}
          onCancel={() => setConfirming(false)}
        />
      )}
    </div>
  );
}

export default DocumentActions;
