import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ApiError,
  apiClient,
  buildUrl,
} from "./client";

// Teste de fumaça do cliente da API: valida que cada função monta a URL, o
// método e o corpo corretos, e que os erros HTTP viram ApiError com a mensagem
// amigável da API. `fetch` é mockado — nenhuma rede é tocada.

function mockFetchOk(body: unknown, status = 200) {
  const response = {
    ok: status >= 200 && status < 300,
    status,
    statusText: "OK",
    json: async () => body,
  } as unknown as Response;
  return vi.fn(async () => response);
}

let fetchMock: ReturnType<typeof mockFetchOk>;

beforeEach(() => {
  fetchMock = mockFetchOk({});
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** Retorna os argumentos da última chamada ao fetch mockado. */
function lastCall(): unknown[] {
  const calls = fetchMock.mock.calls as unknown as unknown[][];
  return calls[calls.length - 1] ?? [];
}

/** Extrai a URL passada na última chamada ao fetch mockado. */
function calledUrl(): string {
  return String(lastCall()[0]);
}

/** Extrai o init (RequestInit) passado na última chamada ao fetch mockado. */
function calledInit(): RequestInit {
  return (lastCall()[1] ?? {}) as RequestInit;
}

describe("buildUrl", () => {
  it("junta base '/' e caminho sem barra duplicada", () => {
    expect(buildUrl("/documents")).toBe("/documents");
    expect(buildUrl("documents")).toBe("/documents");
  });
});

describe("apiClient — montagem de URLs e métodos", () => {
  it("uploadDocuments faz POST /documents com FormData (campo 'files')", async () => {
    fetchMock.mockResolvedValueOnce({
      ok: true,
      status: 201,
      statusText: "Created",
      json: async () => ({ results: [] }),
    } as unknown as Response);

    const file = new File(["conteudo"], "a.txt", { type: "text/plain" });
    await apiClient.uploadDocuments([file]);

    expect(calledUrl()).toBe("/documents");
    const init = calledInit();
    expect(init.method).toBe("POST");
    expect(init.body).toBeInstanceOf(FormData);
    const form = init.body as FormData;
    expect(form.getAll("files")).toHaveLength(1);
  });

  it("listDocuments faz GET /documents", async () => {
    await apiClient.listDocuments();
    expect(calledUrl()).toBe("/documents");
    expect(calledInit().method).toBe("GET");
  });

  it("getDocumentStatus faz GET /documents/{id}/status com id codificado", async () => {
    await apiClient.getDocumentStatus("doc 1");
    expect(calledUrl()).toBe("/documents/doc%201/status");
    expect(calledInit().method).toBe("GET");
  });

  it("deleteDocument faz DELETE /documents/{id}", async () => {
    fetchMock.mockResolvedValueOnce({
      ok: true,
      status: 204,
      statusText: "No Content",
      json: async () => {
        throw new Error("no body");
      },
    } as unknown as Response);

    await apiClient.deleteDocument("abc");
    expect(calledUrl()).toBe("/documents/abc");
    expect(calledInit().method).toBe("DELETE");
  });

  it("reprocessDocument faz POST /documents/{id}/reprocess", async () => {
    await apiClient.reprocessDocument("abc");
    expect(calledUrl()).toBe("/documents/abc/reprocess");
    expect(calledInit().method).toBe("POST");
  });

  it("createChatSession faz POST /chat/sessions", async () => {
    await apiClient.createChatSession();
    expect(calledUrl()).toBe("/chat/sessions");
    expect(calledInit().method).toBe("POST");
  });

  it("sendMessage faz POST /chat/sessions/{id}/messages com {question}", async () => {
    await apiClient.sendMessage("s1", "olá?");
    expect(calledUrl()).toBe("/chat/sessions/s1/messages");
    const init = calledInit();
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ question: "olá?" });
    expect((init.headers as Record<string, string>)["Content-Type"]).toBe(
      "application/json",
    );
  });

  it("getChatHistory faz GET /chat/sessions/{id}/messages", async () => {
    await apiClient.getChatHistory("s1");
    expect(calledUrl()).toBe("/chat/sessions/s1/messages");
    expect(calledInit().method).toBe("GET");
  });

  it("listWikiPages faz GET /wiki/pages", async () => {
    await apiClient.listWikiPages();
    expect(calledUrl()).toBe("/wiki/pages");
    expect(calledInit().method).toBe("GET");
  });

  it("getWikiPage faz GET /wiki/pages/{id}", async () => {
    await apiClient.getWikiPage("p1");
    expect(calledUrl()).toBe("/wiki/pages/p1");
    expect(calledInit().method).toBe("GET");
  });

  it("lintWiki faz POST /wiki/lint", async () => {
    await apiClient.lintWiki();
    expect(calledUrl()).toBe("/wiki/lint");
    expect(calledInit().method).toBe("POST");
  });
});

describe("apiClient — tratamento de erros", () => {
  it("converte erro HTTP em ApiError carregando o campo 'detail'", async () => {
    fetchMock.mockResolvedValueOnce({
      ok: false,
      status: 400,
      statusText: "Bad Request",
      json: async () => ({ detail: "ao menos um arquivo deve ser selecionado" }),
    } as unknown as Response);

    await expect(apiClient.listDocuments()).rejects.toThrowError(ApiError);
    fetchMock.mockResolvedValueOnce({
      ok: false,
      status: 400,
      statusText: "Bad Request",
      json: async () => ({ detail: "ao menos um arquivo deve ser selecionado" }),
    } as unknown as Response);
    await expect(apiClient.listDocuments()).rejects.toThrowError(
      "ao menos um arquivo deve ser selecionado",
    );
  });
});
