/*
 * Tipos TypeScript espelhando os modelos de resposta do backend FastAPI.
 *
 * Fontes (não alterar sem sincronizar com o backend):
 * - app/api/documents.py  (UploadBatchResponse, DocumentListItem, DocumentStatusResponse)
 * - app/api/chat.py       (CreateSessionResponse, AskResponse, ChatMessageResponse, SourceReferenceResponse, SessionSummaryResponse)
 * - app/api/wiki.py       (WikiPageSummaryResponse, WikiPageResponse, RelatedPageResponse, LintReportResponse)
 * - app/enums.py          (DocumentStatus, ChatRole, SourceKind)
 */

// --------------------------------------------------------------------------- //
// Enums do domínio (espelham app/enums.py)
// --------------------------------------------------------------------------- //

/** Status de processamento de um Documento (valores exatos do backend). */
export type DocumentStatus =
  | "em processamento"
  | "indexado"
  | "falha no processamento";

/** Papel de uma mensagem de chat. */
export type ChatRole = "user" | "assistant";

/** Origem de uma referência (citação): página de wiki vs. chunk do fallback. */
export type SourceKind = "wiki_page" | "chunk";

/** Camada da qual a resposta do chat foi derivada. */
export type AnsweredFrom = "wiki" | "fallback";

/** Status terminal de um pedido de chat (espelha ChatStatus do serviço). */
export type ChatStatus =
  | "ok"
  | "invalid_length"
  | "empty_kb"
  | "no_relevant_context"
  | "llm_failure"
  | "timeout";

// --------------------------------------------------------------------------- //
// Documentos
// --------------------------------------------------------------------------- //

/** Um resultado por arquivo dentro de UploadBatchResponse (R1.8). */
export interface UploadResultItem {
  filename: string;
  accepted: boolean;
  document_id: string | null;
  reason: string | null;
}

/** Resposta agregada de um upload em lote (POST /documents). */
export interface UploadBatchResponse {
  results: UploadResultItem[];
}

/** Uma linha de documento na listagem (GET /documents) (R4.1). */
export interface DocumentListItem {
  id: string;
  name: string;
  type: string;
  size_bytes: number;
  uploaded_at: string; // ISO-8601
  status: DocumentStatus;
  error_reason: string | null;
  chunk_count: number;
}

/** Status individual de um documento para polling (GET /documents/{id}/status). */
export interface DocumentStatusResponse {
  id: string;
  status: DocumentStatus;
  error_reason: string | null;
  chunk_count: number;
}

/**
 * Um documento diretamente relacionado a outro, via Cross_Links das páginas de
 * wiki (GET /documents/{id}/related). Somente relações DIRETAS são retornadas.
 */
export interface RelatedDocument {
  id: string;
  name: string;
}

// --------------------------------------------------------------------------- //
// Chat
// --------------------------------------------------------------------------- //

/** Resultado de criar uma nova sessão (POST /chat/sessions). */
export interface CreateSessionResponse {
  session_id: string;
}

/**
 * Corpo de POST /chat/sessions/{id}/messages.
 *
 * `document_ids` é opcional: quando omitido (ou null), a pergunta é respondida
 * sobre a base inteira; quando informado, restringe o contexto aos documentos
 * indicados.
 */
export interface AskRequest {
  question: string;
  document_ids?: string[] | null;
}

/** Uma entrada do histórico de sessões (GET /chat/sessions). */
export interface SessionSummary {
  session_id: string;
  title: string;
  created_at: string; // ISO-8601
  updated_at: string; // ISO-8601
}

/** Uma citação serializada para a UI (R3.5, R5.5). */
export interface SourceReference {
  kind: SourceKind;
  page_id: string | null;
  page_title: string | null;
  document_id: string | null;
  document_name: string | null;
}

/** Payload de uma resposta de chat (POST .../messages). */
export interface AskResponse {
  answer: string | null;
  sources: SourceReference[];
  answered_from: AnsweredFrom | null;
  status: ChatStatus;
  message: string | null;
}

/** Uma mensagem do histórico (GET /chat/sessions/{id}/messages). */
export interface ChatMessage {
  id: string;
  role: ChatRole;
  content: string;
  sources: SourceReference[];
  created_at: string; // ISO-8601
}

// --------------------------------------------------------------------------- //
// Wiki
// --------------------------------------------------------------------------- //

/** Uma entrada do sumário da wiki (GET /wiki/pages). */
export interface WikiPageSummary {
  page_id: string;
  title: string;
  topic: string;
  path: string;
}

/** Uma página relacionada, já resolvida (título/tópico) para navegação (R3). */
export interface RelatedPage {
  page_id: string;
  title: string;
  topic: string;
}

/** Uma página de wiki completa (GET /wiki/pages/{id}). */
export interface WikiPage {
  id: string;
  title: string;
  topic: string;
  content: string;
  related_page_ids: string[];
  related: RelatedPage[];
  source_document_ids: string[];
}

/** Um problema de integridade reportado pelo Lint (R7.4). */
export interface LintIssue {
  kind: string;
  page_id: string;
  detail: string;
  auto_fixed: boolean;
}

/** Resultado serializado de um Lint (POST /wiki/lint). */
export interface LintReport {
  issues: LintIssue[];
  fixed_count: number;
}
