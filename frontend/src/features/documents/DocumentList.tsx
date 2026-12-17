/*
 * Lista de documentos (task 14.2, R4.1 / Property 16).
 *
 * Renderiza, para CADA documento, os campos exigidos pela completude da
 * listagem: nome, tipo, tamanho (formatado), data de envio (formatada) e o
 * status como chip colorido. Quando o status é "falha no processamento" e há
 * um motivo, ele é exibido junto ao nome para dar contexto ao usuário (R6.1).
 *
 * A remoção/reprocessamento (14.3) não é renderizada aqui; um slot opcional
 * (renderActions) fica reservado como gancho para essa tarefa futura, sem
 * introduzir comportamento agora.
 */

import type { ReactNode } from "react";
import type { DocumentListItem } from "../../api/types";
import { formatFileSize, formatUploadedAt } from "./format";
import { StatusChip } from "./StatusChip";

export interface DocumentListProps {
  documents: DocumentListItem[];
  /** Gancho opcional para ações por linha (remoção/reprocessar — task 14.3). */
  renderActions?: (doc: DocumentListItem) => ReactNode;
}

export function DocumentList({ documents, renderActions }: DocumentListProps) {
  if (documents.length === 0) {
    return (
      <p className="muted" data-testid="doc-list-empty">
        Nenhum documento enviado ainda.
      </p>
    );
  }

  return (
    <table className="doc-table" aria-label="Documentos">
      <thead>
        <tr>
          <th scope="col">Nome</th>
          <th scope="col">Tipo</th>
          <th scope="col">Tamanho</th>
          <th scope="col">Enviado em</th>
          <th scope="col">Status</th>
          {renderActions && <th scope="col">Ações</th>}
        </tr>
      </thead>
      <tbody>
        {documents.map((doc) => (
          <tr key={doc.id} data-testid="doc-row">
            <td className="doc-cell-name">
              <span className="doc-name">{doc.name}</span>
              {doc.status === "falha no processamento" && doc.error_reason && (
                <span className="doc-error-reason">{doc.error_reason}</span>
              )}
            </td>
            <td className="doc-cell-muted">{doc.type}</td>
            <td className="doc-cell-muted">{formatFileSize(doc.size_bytes)}</td>
            <td className="doc-cell-muted">
              {formatUploadedAt(doc.uploaded_at)}
            </td>
            <td>
              <StatusChip status={doc.status} />
            </td>
            {renderActions && <td>{renderActions(doc)}</td>}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export default DocumentList;
