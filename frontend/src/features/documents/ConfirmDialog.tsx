/*
 * Diálogo de confirmação (task 14.3, R4.2).
 *
 * Modal simples e acessível usado para confirmar ações destrutivas (ex.: a
 * remoção de um documento). Segue o padrão de card do design system
 * (--radius-card, --shadow-card) e destaca a ação de confirmação com a cor
 * de perigo (--color-danger) quando `destructive` é verdadeiro.
 *
 * Acessibilidade:
 *   - role="dialog" + aria-modal, com aria-labelledby/aria-describedby.
 *   - Foco inicial no botão de confirmação.
 *   - Tecla Esc cancela; clique no backdrop cancela.
 *
 * O componente é controlado: quem renderiza decide quando montá-lo e trata
 * onConfirm / onCancel. Ele não fala com a API diretamente.
 */

import { useEffect, useId, useRef } from "react";

export interface ConfirmDialogProps {
  /** Título curto do diálogo. */
  title: string;
  /** Mensagem descritiva (o que será feito / consequência). */
  message: string;
  /** Rótulo do botão de confirmação (default: "Confirmar"). */
  confirmLabel?: string;
  /** Rótulo do botão de cancelamento (default: "Cancelar"). */
  cancelLabel?: string;
  /** Marca a ação de confirmação como destrutiva (usa --color-danger). */
  destructive?: boolean;
  /** Desabilita os botões enquanto a ação está em andamento. */
  busy?: boolean;
  /** Chamado ao confirmar. */
  onConfirm: () => void;
  /** Chamado ao cancelar (Esc, backdrop ou botão). */
  onCancel: () => void;
}

export function ConfirmDialog({
  title,
  message,
  confirmLabel = "Confirmar",
  cancelLabel = "Cancelar",
  destructive = false,
  busy = false,
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  const titleId = useId();
  const messageId = useId();
  const confirmRef = useRef<HTMLButtonElement>(null);

  // Foco inicial no botão de confirmação para navegação por teclado.
  useEffect(() => {
    confirmRef.current?.focus();
  }, []);

  // Esc cancela o diálogo.
  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        onCancel();
      }
    }
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [onCancel]);

  return (
    <div
      className="doc-modal__backdrop"
      data-testid="confirm-backdrop"
      onClick={onCancel}
    >
      <div
        className="doc-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={messageId}
        // Evita que um clique dentro do card feche o modal (só o backdrop fecha).
        onClick={(event) => event.stopPropagation()}
      >
        <h3 id={titleId} className="doc-modal__title">
          {title}
        </h3>
        <p id={messageId} className="doc-modal__message">
          {message}
        </p>
        <div className="doc-modal__actions">
          <button
            type="button"
            className="btn btn--secondary"
            onClick={onCancel}
            disabled={busy}
          >
            {cancelLabel}
          </button>
          <button
            ref={confirmRef}
            type="button"
            className={`btn ${destructive ? "btn--danger" : "btn--primary"}`}
            onClick={onConfirm}
            disabled={busy}
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}

export default ConfirmDialog;
