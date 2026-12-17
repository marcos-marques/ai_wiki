/*
 * Barra lateral de conversas (task 22.1).
 *
 * Card lateral que lista as Sessoes_de_Chat persistidas mais recentes
 * (via GET /chat/sessions), exibindo, para cada uma, um título derivado da
 * primeira pergunta e a respectiva data (R5.6/R5.7). O item da sessão ativa
 * recebe destaque (R5.6). Clicar em uma conversa solicita a sua reabertura
 * (R5.8) e um botão de "Nova conversa" cria uma sessão nova sem remover nem
 * esconder as anteriores (R5.10).
 */

import type { SessionSummary } from "../../api/types";
import { formatSessionDate } from "./format";

export interface ConversationSidebarProps {
  sessions: SessionSummary[];
  /** session_id da conversa atualmente aberta (para destaque), ou null. */
  activeSessionId: string | null;
  /** true enquanto a lista está sendo carregada. */
  isLoading: boolean;
  /** Mensagem de erro ao carregar a lista, ou null. */
  error: string | null;
  /** Solicita a abertura de uma conversa pelo seu id. */
  onSelect: (sessionId: string) => void;
  /** Solicita a criação de uma nova conversa. */
  onNewConversation: () => void;
  /** Solicita a exclusão (irreversível) de uma conversa pelo seu id. */
  onDelete: (sessionId: string) => void;
}

export function ConversationSidebar({
  sessions,
  activeSessionId,
  isLoading,
  error,
  onSelect,
  onNewConversation,
  onDelete,
}: ConversationSidebarProps) {
  return (
    <aside className="chat-sidebar" aria-label="Conversas">
      <div className="chat-sidebar__header">
        <h3 className="chat-sidebar__title">Conversas</h3>
        <button
          type="button"
          className="btn btn--secondary chat-sidebar__new"
          onClick={onNewConversation}
        >
          Nova conversa
        </button>
      </div>

      {isLoading ? (
        <p className="muted" role="status" data-testid="chat-sidebar-loading">
          Carregando conversas…
        </p>
      ) : error ? (
        <p className="chat-sidebar__error" role="alert">
          {error}
        </p>
      ) : sessions.length === 0 ? (
        <p className="muted chat-sidebar__empty" data-testid="chat-sidebar-empty">
          Nenhuma conversa ainda. Faça uma pergunta para começar.
        </p>
      ) : (
        <ul className="chat-sidebar__list">
          {sessions.map((session) => {
            const isActive = session.session_id === activeSessionId;
            return (
              <li key={session.session_id}>
                {/*
                 * O item vira uma linha flex com DOIS botões irmãos: o botão
                 * selecionável da sessão e o botão de exclusão (lixeira). Um
                 * <button> não pode aninhar outro <button>, por isso eles são
                 * irmãos — clicar na lixeira não dispara onSelect.
                 */}
                <div
                  className={`chat-sidebar__row${
                    isActive ? " chat-sidebar__row--active" : ""
                  }`}
                >
                  <button
                    type="button"
                    className="chat-sidebar__item"
                    aria-current={isActive ? "true" : undefined}
                    onClick={() => onSelect(session.session_id)}
                    data-testid="chat-session-item"
                  >
                    <span className="chat-sidebar__item-title">
                      {session.title}
                    </span>
                    <span className="chat-sidebar__item-date">
                      {formatSessionDate(session.updated_at)}
                    </span>
                  </button>
                  <button
                    type="button"
                    className="chat-sidebar__delete"
                    aria-label={`Excluir conversa "${session.title}"`}
                    title="Excluir conversa"
                    onClick={() => onDelete(session.session_id)}
                    data-testid="chat-session-delete"
                    data-session-id={session.session_id}
                  >
                    {/* Ícone de lixeira (herda currentColor). */}
                    <svg
                      width="16"
                      height="16"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      aria-hidden="true"
                      focusable="false"
                    >
                      <path d="M3 6h18" />
                      <path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
                      <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6" />
                      <path d="M10 11v6" />
                      <path d="M14 11v6" />
                    </svg>
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </aside>
  );
}

export default ConversationSidebar;
