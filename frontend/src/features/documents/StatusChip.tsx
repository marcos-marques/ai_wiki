/*
 * Chip de status de Documento (task 14.2, R4.1).
 *
 * Renderiza o status de processamento como uma pill colorida, mapeando cada
 * DocumentStatus a uma classe de cor do design system (theme.css):
 *   - indexado             → success (verde)
 *   - em processamento     → warning (âmbar)
 *   - falha no processamento → danger (vermelho)
 *
 * As cores concretas vêm dos tokens --color-success / --color-warning /
 * --color-danger via a folha documents.css; aqui apenas selecionamos o
 * modificador de classe pelo status.
 */

import type { DocumentStatus } from "../../api/types";

const STATUS_VARIANT: Record<DocumentStatus, "success" | "warning" | "danger"> =
  {
    indexado: "success",
    "em processamento": "warning",
    "falha no processamento": "danger",
  };

export interface StatusChipProps {
  status: DocumentStatus;
}

export function StatusChip({ status }: StatusChipProps) {
  const variant = STATUS_VARIANT[status];
  return (
    <span
      className={`status-chip status-chip--${variant}`}
      role="status"
      aria-label={`Status: ${status}`}
    >
      {status}
    </span>
  );
}

export default StatusChip;
