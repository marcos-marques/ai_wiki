/*
 * Cliente da API REST da IA Wiki.
 *
 * Funções tipadas, uma por endpoint do backend FastAPI (ver design.md
 * "Endpoints da API REST" e app/api/*.py). Usa `fetch` nativo e uma base URL
 * configurável por ambiente:
 *
 *   VITE_API_BASE_URL  (default: "/")
 *
 * Em desenvolvimento, o proxy do Vite (vite.config.ts) encaminha /documents,
 * /chat e /wiki para o backend local. Em produção, defina VITE_API_BASE_URL
 * para a origem da API se ela for servida em outro host.
 *
 * Erros HTTP (status >= 400) são normalizados em ApiError, que carrega o texto
 * amigável retornado pela API (campo `detail`), para que a UI possa exibi-lo
 * diretamente ao usuário (R6.1, R6.2, R6.3). Note que vários status de chat
 * (no_relevant_context, llm_failure, timeout) chegam como HTTP 200 com o
 * payload completo — a UI os trata pelo campo `status`, não como erro.
 */

import type {
  AskResponse,
  ChatMessage,
  CreateSessionResponse,
  DocumentListItem,
  DocumentStatusResponse,
  LintReport,
  RelatedDocument,
  SessionSummary,
  UploadBatchResponse,
  WikiPage,
  WikiPageSummary,
} from "./types";

// --------------------------------------------------------------------------- //
// Base URL + utilitários
// --------------------------------------------------------------------------- //

/** Base URL da API, configurável via VITE_API_BASE_URL (default "/"). */
export const API_BASE_URL: string =
  (import.meta.env?.VITE_API_BASE_URL as string | undefined) ?? "/";

/**
 * Junta a base URL a um caminho de endpoint, produzindo uma URL sem barras
 * duplicadas. Aceita base "/", "http://host", "http://host/" e "/api".
 */
export function buildUrl(path: string): string {
  const base = API_BASE_URL.endsWith("/")
    ? API_BASE_URL.slice(0, -1)
    : API_BASE_URL;
  const suffix = path.startsWith("/") ? path : `/${path}`;
  return `${base}${suffix}`;
}

/** Erro normalizado de uma resposta HTTP com falha. */
export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/**
 * Extrai a mensagem amigável de uma resposta de erro. O backend FastAPI usa o
 * campo `detail` (string) para os erros tratáveis; caímos para o statusText
 * quando o corpo não é o esperado.
 */
async function extractErrorMessage(response: Response): Promise<string> {
  try {
    const data = await response.json();
    if (data && typeof data.detail === "string") {
      return data.detail;
    }
    if (typeof data === "string") {
      return data;
    }
  } catch {
    // corpo não-JSON — usa o statusText abaixo
  }
  return response.statusText || `Erro HTTP ${response.status}`;
}

/** Executa um fetch tipado, tratando o parsing e os erros HTTP. */
async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(buildUrl(path), init);

  if (!response.ok) {
    throw new ApiError(response.status, await extractErrorMessage(response));
  }

  // 204 No Content (ex.: DELETE) não tem corpo.
  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

/** Igual a `request`, mas envia um corpo JSON. */
function jsonRequest<T>(
  path: string,
  method: string,
  body?: unknown,
): Promise<T> {
  return request<T>(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

// --------------------------------------------------------------------------- //
// Documentos
// --------------------------------------------------------------------------- //

/**
 * POST /documents — upload em lote (multipart, campo "files") (R1).
 * Retorna um resultado por arquivo (aceito com document_id, ou rejeitado com
 * motivo). Aceita 1..20 arquivos; lote inválido resulta em ApiError (400).
 */
export function uploadDocuments(files: File[]): Promise<UploadBatchResponse> {
  const form = new FormData();
  for (const file of files) {
    form.append("files", file, file.name);
  }
  // Sem Content-Type manual: o browser define o boundary do multipart.
  return request<UploadBatchResponse>("/documents", {
    method: "POST",
    body: form,
  });
}

/** GET /documents — lista todos os documentos com metadados e status (R4.1). */
export function listDocuments(): Promise<DocumentListItem[]> {
  return request<DocumentListItem[]>("/documents", { method: "GET" });
}

/** GET /documents/{id}/status — status individual para polling (R2.4, R2.5). */
export function getDocumentStatus(
  documentId: string,
): Promise<DocumentStatusResponse> {
  return request<DocumentStatusResponse>(
    `/documents/${encodeURIComponent(documentId)}/status`,
    { method: "GET" },
  );
}

/**
 * GET /documents/{id}/related — documentos diretamente relacionados ao dado
 * (via Cross_Links das páginas de wiki). Retorna somente relações DIRETAS;
 * pode vir vazio. Usado pelo seletor de escopo do chat para incluir
 * automaticamente os relacionados de um documento escolhido.
 */
export function listRelatedDocuments(
  documentId: string,
): Promise<RelatedDocument[]> {
  return request<RelatedDocument[]>(
    `/documents/${encodeURIComponent(documentId)}/related`,
    { method: "GET" },
  );
}

/** DELETE /documents/{id} — remove o documento e seu conteúdo derivado (R2.7, R4.3). */
export function deleteDocument(documentId: string): Promise<void> {
  return request<void>(`/documents/${encodeURIComponent(documentId)}`, {
    method: "DELETE",
  });
}

/** POST /documents/{id}/reprocess — reprocessa um documento em falha (R4.5). */
export function reprocessDocument(
  documentId: string,
): Promise<DocumentStatusResponse> {
  return jsonRequest<DocumentStatusResponse>(
    `/documents/${encodeURIComponent(documentId)}/reprocess`,
    "POST",
  );
}

// --------------------------------------------------------------------------- //
// Chat
// --------------------------------------------------------------------------- //

/** POST /chat/sessions — cria uma nova sessão com histórico vazio (R5.4). */
export function createChatSession(): Promise<CreateSessionResponse> {
  return jsonRequest<CreateSessionResponse>("/chat/sessions", "POST");
}

/**
 * POST /chat/sessions/{id}/messages — envia uma pergunta e obtém a resposta
 * híbrida (wiki + fallback) (R3, R5). O payload sempre traz `status`; a UI
 * decide o que renderizar a partir dele (answer, message, sources).
 *
 * `documentIds` é opcional: quando omitido (ou null), a pergunta é respondida
 * sobre a base inteira; quando informado, restringe o contexto aos documentos
 * indicados. A chave `document_ids` só é incluída no corpo quando presente, de
 * modo a permanecer compatível com chamadas antigas `sendMessage(id, pergunta)`.
 */
export function sendMessage(
  sessionId: string,
  question: string,
  documentIds?: string[] | null,
): Promise<AskResponse> {
  return jsonRequest<AskResponse>(
    `/chat/sessions/${encodeURIComponent(sessionId)}/messages`,
    "POST",
    // JSON.stringify descarta chaves com valor undefined, então a ausência de
    // document_ids mantém o corpo idêntico ao formato antigo ({ question }).
    { question, document_ids: documentIds ?? undefined },
  );
}

/**
 * GET /chat/sessions — lista o histórico de sessões de chat (mais recentes
 * primeiro, máx. 50), para exibir/retomar conversas anteriores (R5).
 */
export function listChatSessions(): Promise<SessionSummary[]> {
  return request<SessionSummary[]>("/chat/sessions", { method: "GET" });
}

/** GET /chat/sessions/{id}/messages — recupera o histórico da sessão (R3.8, R5.2). */
export function getChatHistory(sessionId: string): Promise<ChatMessage[]> {
  return request<ChatMessage[]>(
    `/chat/sessions/${encodeURIComponent(sessionId)}/messages`,
    { method: "GET" },
  );
}

/**
 * DELETE /chat/sessions/{id} — remove a conversa e todas as suas mensagens.
 * Retorna 204 em caso de sucesso; 404 se a sessão não existir. A remoção é
 * irreversível (espelha deleteDocument).
 */
export function deleteChatSession(sessionId: string): Promise<void> {
  return request<void>(`/chat/sessions/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
  });
}

// --------------------------------------------------------------------------- //
// Wiki
// --------------------------------------------------------------------------- //

/** GET /wiki/pages — lista as páginas de wiki compiladas (sumário) (R2, R3). */
export function listWikiPages(): Promise<WikiPageSummary[]> {
  return request<WikiPageSummary[]>("/wiki/pages", { method: "GET" });
}

/** GET /wiki/pages/{id} — recupera uma página de wiki completa (R3.5, R5.5). */
export function getWikiPage(pageId: string): Promise<WikiPage> {
  return request<WikiPage>(`/wiki/pages/${encodeURIComponent(pageId)}`, {
    method: "GET",
  });
}

/** POST /wiki/lint — executa o Lint e retorna o relatório de integridade (R2, R7.4). */
export function lintWiki(): Promise<LintReport> {
  return jsonRequest<LintReport>("/wiki/lint", "POST");
}

// --------------------------------------------------------------------------- //
// Agregado conveniente (importável como objeto único)
// --------------------------------------------------------------------------- //
export const apiClient = {
  uploadDocuments,
  listDocuments,
  getDocumentStatus,
  listRelatedDocuments,
  deleteDocument,
  reprocessDocument,
  createChatSession,
  sendMessage,
  listChatSessions,
  getChatHistory,
  deleteChatSession,
  listWikiPages,
  getWikiPage,
  lintWiki,
};

export type ApiClient = typeof apiClient;
