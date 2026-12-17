import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  createChatSession as defaultCreateChatSession,
  deleteChatSession as defaultDeleteChatSession,
  getChatHistory as defaultGetChatHistory,
  listChatSessions as defaultListChatSessions,
  listDocuments as defaultListDocuments,
  listRelatedDocuments as defaultListRelatedDocuments,
  sendMessage as defaultSendMessage,
} from "../../api/client";
import type {
  AskResponse,
  ChatMessage,
  CreateSessionResponse,
  DocumentListItem,
  RelatedDocument,
  SessionSummary,
  SourceReference,
} from "../../api/types";
import ConversationSidebar from "./ConversationSidebar";
import ScopeSelector from "./ScopeSelector";
import SourceReferences from "./SourceReferences";
// Reutiliza o componente genérico de confirmação (não duplicamos o componente).
// Seus estilos (.doc-modal*) vivem em documents.css; para renderizá-lo aqui sem
// duplicar CSS, importamos documents.css nesta feature. É o menor acoplamento
// possível mantendo o componente reutilizado e os estilos presentes.
import { ConfirmDialog } from "../documents/ConfirmDialog";
import "../documents/documents.css";
import "./ChatView.css";

/**
 * Área de Chat da Interface_Web (tasks 15.1/15.2 + 22.1/22.2).
 *
 * Além da conversa em si (entrada, histórico pergunta→resposta, indicador de
 * "processando" e referências de origem), integra:
 *
 *   - a barra lateral de conversas (task 22.1): lista as Sessoes_de_Chat
 *     persistidas (título + data) via listChatSessions(); realça a ativa;
 *     reabre uma conversa carregando seu histórico via getChatHistory(); o
 *     botão "Nova conversa" cria uma sessão nova (createChatSession) sem
 *     remover nem esconder as anteriores; após cada resposta a lista é
 *     recarregada, reordenando a sessão ativa ao topo e substituindo o título
 *     provisório pelo derivado (R5.6–R5.10).
 *   - o seletor de Escopo_de_Documentos (task 22.2): chips de seleção múltipla
 *     alimentados por listDocuments(); a seleção é enviada no campo
 *     `document_ids` de sendMessage(); sem seleção, a consulta usa a base
 *     inteira (R5.11).
 *
 * As dependências da API são injetáveis (default: client real) para permitir o
 * mock nos testes de UI, seguindo o padrão de WikiArea/DocumentsArea.
 */

export interface ChatViewProps {
  /** Injetáveis para teste; por padrão usam o client real da API. */
  createChatSession?: () => Promise<CreateSessionResponse>;
  sendMessage?: (
    sessionId: string,
    question: string,
    documentIds?: string[] | null,
  ) => Promise<AskResponse>;
  listChatSessions?: () => Promise<SessionSummary[]>;
  getChatHistory?: (sessionId: string) => Promise<ChatMessage[]>;
  deleteChatSession?: (sessionId: string) => Promise<void>;
  listDocuments?: () => Promise<DocumentListItem[]>;
  listRelatedDocuments?: (documentId: string) => Promise<RelatedDocument[]>;
}

/** Uma entrada do histórico exibido na UI. */
interface DisplayMessage {
  /** Identificador local estável para keys do React. */
  key: string;
  role: "user" | "assistant";
  /** Texto exibido: resposta da LLM ou a mensagem amigável de um status não-ok. */
  content: string;
  /** true quando o conteúdo é uma indicação de erro/estado (status != ok). */
  isNotice: boolean;
  /** Referências de origem (wiki_page vs chunk) para a task 15.2. */
  sources: SourceReference[];
}

let localIdCounter = 0;
function nextKey(prefix: string): string {
  localIdCounter += 1;
  return `${prefix}-${localIdCounter}`;
}

/**
 * Deriva o texto a exibir e se é uma notícia (erro/estado) a partir da resposta
 * do chat. Para status "ok" usa `answer`; para os demais usa `message` (R6.2).
 */
function resolveAssistantContent(res: AskResponse): {
  content: string;
  isNotice: boolean;
} {
  if (res.status === "ok" && res.answer !== null) {
    return { content: res.answer, isNotice: false };
  }
  const fallback = "Não foi possível gerar uma resposta. Tente novamente.";
  return { content: res.message ?? res.answer ?? fallback, isNotice: true };
}

/** Converte o histórico persistido (ChatMessage[]) em mensagens exibíveis. */
function toDisplayMessages(history: ChatMessage[]): DisplayMessage[] {
  return history.map((msg) => ({
    key: nextKey(msg.role === "user" ? "u" : "a"),
    role: msg.role,
    content: msg.content,
    isNotice: false,
    sources: msg.sources ?? [],
  }));
}

export function ChatView({
  createChatSession = defaultCreateChatSession,
  sendMessage = defaultSendMessage,
  listChatSessions = defaultListChatSessions,
  getChatHistory = defaultGetChatHistory,
  deleteChatSession = defaultDeleteChatSession,
  listDocuments = defaultListDocuments,
  listRelatedDocuments = defaultListRelatedDocuments,
}: ChatViewProps = {}) {
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<DisplayMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [isProcessing, setIsProcessing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Barra lateral de conversas (task 22.1).
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [sessionsLoading, setSessionsLoading] = useState(true);
  const [sessionsError, setSessionsError] = useState<string | null>(null);
  // Exclusão de conversa: a sessão pendente de confirmação e o flag de "ocupado".
  const [sessionPendingDelete, setSessionPendingDelete] =
    useState<SessionSummary | null>(null);
  const [deleting, setDeleting] = useState(false);

  // Seletor de Escopo_de_Documentos (task 22.2).
  const [documents, setDocuments] = useState<DocumentListItem[]>([]);
  const [documentsLoading, setDocumentsLoading] = useState(true);
  const [documentsError, setDocumentsError] = useState<string | null>(null);
  // Ids no escopo (ordem de inclusão) e um mapa id→nome para rotular os chips,
  // incluindo os relacionados adicionados automaticamente (cujos ids podem não
  // estar na lista de documentos carregada).
  const [selectedDocumentIds, setSelectedDocumentIds] = useState<string[]>([]);
  const [scopeNames, setScopeNames] = useState<Record<string, string>>({});

  const mountedRef = useRef(true);
  // Evita corridas de criação de sessão em envios concorrentes.
  const sessionPromiseRef = useRef<Promise<string> | null>(null);
  // Sequenciador para descartar históricos obsoletos ao trocar de conversa.
  const historySeqRef = useRef(0);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  /** Recarrega a lista de conversas (R5.6/R5.9/R5.10). */
  const refreshSessions = useCallback(async () => {
    try {
      const result = await listChatSessions();
      if (!mountedRef.current) return;
      setSessions(result);
      setSessionsError(null);
    } catch (err) {
      if (!mountedRef.current) return;
      setSessionsError(
        err instanceof Error ? err.message : "Falha ao carregar as conversas.",
      );
    } finally {
      if (mountedRef.current) setSessionsLoading(false);
    }
  }, [listChatSessions]);

  // Carga inicial das conversas (R5.6).
  useEffect(() => {
    void refreshSessions();
  }, [refreshSessions]);

  // Carga inicial dos documentos para o seletor de escopo (R5.11).
  useEffect(() => {
    void (async () => {
      try {
        const result = await listDocuments();
        if (!mountedRef.current) return;
        setDocuments(result);
        setDocumentsError(null);
      } catch (err) {
        if (!mountedRef.current) return;
        setDocumentsError(
          err instanceof Error
            ? err.message
            : "Falha ao carregar os documentos.",
        );
      } finally {
        if (mountedRef.current) setDocumentsLoading(false);
      }
    })();
  }, [listDocuments]);

  /** Garante uma sessão ativa, criando uma sob demanda (lazy) no primeiro envio. */
  const ensureSession = useCallback(async (): Promise<string> => {
    if (sessionId) return sessionId;
    if (!sessionPromiseRef.current) {
      sessionPromiseRef.current = createChatSession().then((res) => {
        if (mountedRef.current) setSessionId(res.session_id);
        return res.session_id;
      });
    }
    return sessionPromiseRef.current;
  }, [sessionId, createChatSession]);

  const handleSubmit = useCallback(
    async (event: React.FormEvent) => {
      event.preventDefault();
      const question = draft.trim();
      if (!question || isProcessing) return;

      setError(null);
      // R5.2: a pergunta aparece imediatamente no histórico.
      setMessages((prev) => [
        ...prev,
        {
          key: nextKey("u"),
          role: "user",
          content: question,
          isNotice: false,
          sources: [],
        },
      ]);
      setDraft("");
      // R5.3: mostra o indicador de "processando" enquanto aguarda a resposta.
      setIsProcessing(true);

      // R5.11: envia o escopo só quando há seleção; sem seleção, base inteira.
      const scope =
        selectedDocumentIds.length > 0 ? selectedDocumentIds : undefined;

      try {
        const id = await ensureSession();
        const res = scope
          ? await sendMessage(id, question, scope)
          : await sendMessage(id, question);
        const { content, isNotice } = resolveAssistantContent(res);
        setMessages((prev) => [
          ...prev,
          {
            key: nextKey("a"),
            role: "assistant",
            content,
            isNotice,
            sources: res.sources ?? [],
          },
        ]);
        // R5.9/R5.10: após responder, recarrega a lista para reordenar a
        // sessão ativa ao topo e substituir o título provisório pelo derivado.
        void refreshSessions();
      } catch (err) {
        // ApiError (400/409) carrega a mensagem amigável em .message (detail). (R6.2)
        const detail =
          err instanceof ApiError
            ? err.message
            : "Não foi possível enviar a pergunta. Tente novamente.";
        setMessages((prev) => [
          ...prev,
          {
            key: nextKey("a"),
            role: "assistant",
            content: detail,
            isNotice: true,
            sources: [],
          },
        ]);
        setError(detail);
      } finally {
        // R5.3: o indicador some ao concluir (sucesso ou falha).
        if (mountedRef.current) setIsProcessing(false);
      }
    },
    [draft, isProcessing, ensureSession, sendMessage, selectedDocumentIds, refreshSessions],
  );

  /**
   * R5.8: reabre uma conversa da barra lateral, carregando o seu histórico
   * (até 50 mensagens mais recentes) e o exibindo, incluindo as fontes.
   */
  const handleSelectSession = useCallback(
    async (id: string) => {
      if (id === sessionId || isProcessing) return;
      const seq = historySeqRef.current + 1;
      historySeqRef.current = seq;

      sessionPromiseRef.current = null;
      setSessionId(id);
      setMessages([]);
      setDraft("");
      setError(null);
      try {
        const history = await getChatHistory(id);
        // Ignora respostas de uma seleção anterior já substituída.
        if (!mountedRef.current || historySeqRef.current !== seq) return;
        setMessages(toDisplayMessages(history));
      } catch (err) {
        if (!mountedRef.current || historySeqRef.current !== seq) return;
        setError(
          err instanceof Error
            ? err.message
            : "Falha ao carregar o histórico da conversa.",
        );
      }
    },
    [sessionId, isProcessing, getChatHistory],
  );

  /**
   * R5.10: cria uma nova conversa sem remover nem esconder as anteriores.
   * Prepende a nova sessão (com título provisório) à lista, torna-a ativa e
   * limpa o histórico exibido. A lista definitiva é reconciliada com o backend
   * após a primeira resposta (refreshSessions).
   */
  const handleNewConversation = useCallback(async () => {
    historySeqRef.current += 1;
    sessionPromiseRef.current = null;
    setSessionId(null);
    setMessages([]);
    setDraft("");
    setError(null);
    setIsProcessing(false);
    try {
      const res = await createChatSession();
      if (!mountedRef.current) return;
      setSessionId(res.session_id);
      // Prepend provisório: preserva as conversas anteriores na lista (R5.10).
      const now = new Date().toISOString();
      setSessions((prev) => [
        {
          session_id: res.session_id,
          title: "Nova conversa",
          created_at: now,
          updated_at: now,
        },
        ...prev.filter((s) => s.session_id !== res.session_id),
      ]);
    } catch {
      // Sessão será recriada de forma lazy no próximo envio; sem sessão o
      // histórico já está limpo, que é o comportamento exigido pela R5.10.
      if (mountedRef.current) setSessionId(null);
    }
  }, [createChatSession]);

  /**
   * Abre o diálogo de confirmação para excluir uma conversa. Guarda o resumo
   * da sessão-alvo para exibir o título e, na confirmação, saber qual remover.
   */
  const handleRequestDelete = useCallback(
    (id: string) => {
      const target = sessions.find((s) => s.session_id === id);
      if (target) setSessionPendingDelete(target);
    },
    [sessions],
  );

  /**
   * Confirma a exclusão (irreversível): chama a API, remove a conversa da
   * lista e, se era a conversa ativa, limpa o chat e inicia uma nova conversa
   * (mesmo efeito de "Nova conversa"). Em erro, mantém o item e mostra a
   * mensagem. O diálogo é fechado no finally.
   */
  const handleConfirmDelete = useCallback(async () => {
    const target = sessionPendingDelete;
    if (!target) return;
    const id = target.session_id;
    const wasActive = id === sessionId;

    setDeleting(true);
    setError(null);
    try {
      await deleteChatSession(id);
      if (!mountedRef.current) return;
      // Remove da lista da barra lateral.
      setSessions((prev) => prev.filter((s) => s.session_id !== id));
      // Se era a conversa ativa, limpa o chat e começa uma nova (R: mesmo
      // efeito de "Nova conversa").
      if (wasActive) {
        void handleNewConversation();
      }
    } catch (err) {
      if (!mountedRef.current) return;
      // Não remove o item em caso de falha; apenas informa o erro.
      setError(
        err instanceof Error
          ? err.message
          : "Não foi possível excluir a conversa. Tente novamente.",
      );
    } finally {
      if (mountedRef.current) {
        setDeleting(false);
        setSessionPendingDelete(null);
      }
    }
  }, [sessionPendingDelete, sessionId, deleteChatSession, handleNewConversation]);

  /**
   * R5.11: adiciona um documento ao escopo e, automaticamente, os seus
   * relacionados DIRETOS (via listRelatedDocuments). O escopo resultante é a
   * união (deduplicada) do escopo anterior com [documentId, ...relacionados].
   */
  const addDocument = useCallback(
    async (documentId: string) => {
      // Nome do documento escolhido (a partir da lista carregada).
      const chosen = documents.find((d) => d.id === documentId);
      if (chosen) {
        setScopeNames((prev) => ({ ...prev, [documentId]: chosen.name }));
      }
      // Adiciona o documento imediatamente (união deduplicada).
      setSelectedDocumentIds((prev) =>
        prev.includes(documentId) ? prev : [...prev, documentId],
      );

      // Relação direta apenas: adiciona o que o backend retornar.
      try {
        const related = await listRelatedDocuments(documentId);
        if (!mountedRef.current || related.length === 0) return;
        setScopeNames((prev) => {
          const next = { ...prev };
          for (const doc of related) next[doc.id] = doc.name;
          return next;
        });
        setSelectedDocumentIds((prev) => {
          const seen = new Set(prev);
          const merged = [...prev];
          for (const doc of related) {
            if (!seen.has(doc.id)) {
              seen.add(doc.id);
              merged.push(doc.id);
            }
          }
          return merged;
        });
      } catch {
        // Falha ao buscar relacionados não impede o documento principal de
        // permanecer no escopo; simplesmente não incluímos relacionados.
      }
    },
    [documents, listRelatedDocuments],
  );

  /** Remove um documento do escopo individualmente. */
  const removeDocument = useCallback((documentId: string) => {
    setSelectedDocumentIds((prev) => prev.filter((id) => id !== documentId));
  }, []);

  const clearScope = useCallback(() => setSelectedDocumentIds([]), []);

  // Documentos do escopo (id + nome) para os chips removíveis. O nome vem do
  // mapa acumulado; se ausente, usa o próprio id como fallback.
  const selectedDocuments = selectedDocumentIds.map((id) => ({
    id,
    name: scopeNames[id] ?? id,
  }));

  const hasMessages = messages.length > 0;

  return (
    <section aria-label="Chat" className="chat-area">
      <ConversationSidebar
        sessions={sessions}
        activeSessionId={sessionId}
        isLoading={sessionsLoading}
        error={sessionsError}
        onSelect={handleSelectSession}
        onNewConversation={handleNewConversation}
        onDelete={handleRequestDelete}
      />

      {sessionPendingDelete ? (
        <ConfirmDialog
          title="Excluir conversa"
          message={`A conversa "${sessionPendingDelete.title}" e todas as suas mensagens serão excluídas permanentemente. Esta ação é irreversível.`}
          confirmLabel="Excluir"
          destructive
          busy={deleting}
          onCancel={() => {
            if (!deleting) setSessionPendingDelete(null);
          }}
          onConfirm={handleConfirmDelete}
        />
      ) : null}

      <div className="chat">
        <div className="chat__toolbar">
          <h2 className="card-title">Chat</h2>
          <button
            type="button"
            className="btn btn--secondary"
            onClick={handleNewConversation}
          >
            Nova sessão
          </button>
        </div>

        <ScopeSelector
          documents={documents}
          selectedDocuments={selectedDocuments}
          isLoading={documentsLoading}
          error={documentsError}
          onAdd={addDocument}
          onRemove={removeDocument}
          onClear={clearScope}
        />

        <div
          className="chat__history"
          role="log"
          aria-live="polite"
          aria-label="Histórico da conversa"
        >
          {!hasMessages && !isProcessing ? (
            <p className="muted chat__empty">
              Faça uma pergunta sobre os seus documentos para começar.
            </p>
          ) : null}

          {messages.map((msg) => (
            <div
              key={msg.key}
              className={`chat__bubble chat__bubble--${msg.role}${
                msg.isNotice ? " chat__bubble--notice" : ""
              }`}
              data-role={msg.role}
            >
              <p className="chat__bubble-text">{msg.content}</p>
              {/* R5.5: referências de origem (wiki_page vs chunk). */}
              {msg.sources.length > 0 ? (
                <div className="chat__sources" data-testid="chat-sources">
                  <SourceReferences sources={msg.sources} />
                </div>
              ) : null}
            </div>
          ))}

          {isProcessing ? (
            <div
              className="chat__bubble chat__bubble--assistant chat__typing"
              role="status"
              aria-label="Processando resposta"
              data-testid="chat-typing"
            >
              <span className="chat__dot" />
              <span className="chat__dot" />
              <span className="chat__dot" />
            </div>
          ) : null}
        </div>

        {error ? (
          <p className="chat__error" role="alert">
            {error}
          </p>
        ) : null}

        <form className="chat__composer" onSubmit={handleSubmit}>
          <label className="sr-only" htmlFor="chat-input">
            Pergunta
          </label>
          <input
            id="chat-input"
            type="text"
            className="chat__input"
            placeholder="Digite sua pergunta"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            disabled={isProcessing}
            autoComplete="off"
          />
          <button
            type="submit"
            className="btn btn--primary"
            disabled={isProcessing || draft.trim().length === 0}
          >
            Enviar
          </button>
        </form>
      </div>
    </section>
  );
}

export default ChatView;
