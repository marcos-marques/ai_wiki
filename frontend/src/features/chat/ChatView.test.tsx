import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ChatView from "./ChatView";
import { ApiError } from "../../api/client";
import type { AskResponse } from "../../api/types";

// Mock do cliente da API: isolamos a UI (task 15.1) do backend real.
vi.mock("../../api/client", async () => {
  const actual = await vi.importActual<typeof import("../../api/client")>(
    "../../api/client",
  );
  return {
    ...actual, // preserva ApiError e demais utilitários
    createChatSession: vi.fn(),
    sendMessage: vi.fn(),
    listChatSessions: vi.fn(),
    getChatHistory: vi.fn(),
    deleteChatSession: vi.fn(),
    listDocuments: vi.fn(),
    listRelatedDocuments: vi.fn(),
  };
});

// Importa após o mock para obter as versões mockadas.
import {
  createChatSession,
  getChatHistory,
  deleteChatSession,
  listChatSessions,
  listDocuments,
  listRelatedDocuments,
  sendMessage,
} from "../../api/client";

const mockCreateSession = vi.mocked(createChatSession);
const mockSendMessage = vi.mocked(sendMessage);
const mockListSessions = vi.mocked(listChatSessions);
const mockGetHistory = vi.mocked(getChatHistory);
const mockDeleteSession = vi.mocked(deleteChatSession);
const mockListDocuments = vi.mocked(listDocuments);
const mockListRelatedDocuments = vi.mocked(listRelatedDocuments);

/** Resposta "ok" padrão do assistente. */
function okResponse(answer: string): AskResponse {
  return {
    answer,
    sources: [],
    answered_from: "wiki",
    status: "ok",
    message: null,
  };
}

/** Um "deferred": promise cuja resolução controlamos manualmente no teste. */
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

beforeEach(() => {
  vi.clearAllMocks();
  mockCreateSession.mockResolvedValue({ session_id: "sess-1" });
  // Defaults inertes para as novas dependências (task 22): lista e documentos
  // vazios, histórico vazio — as suítes específicas as sobrescrevem.
  mockListSessions.mockResolvedValue([]);
  mockGetHistory.mockResolvedValue([]);
  mockDeleteSession.mockResolvedValue(undefined);
  mockListDocuments.mockResolvedValue([]);
  mockListRelatedDocuments.mockResolvedValue([]);
});

describe("ChatView (task 15.1)", () => {
  it("R5.2: ao enviar, renderiza a pergunta e depois a resposta no histórico", async () => {
    const user = userEvent.setup();
    mockSendMessage.mockResolvedValue(okResponse("Paris é a capital."));

    render(<ChatView />);

    await user.type(screen.getByLabelText("Pergunta"), "Qual a capital?");
    await user.click(screen.getByRole("button", { name: "Enviar" }));

    // A pergunta do usuário aparece imediatamente.
    expect(await screen.findByText("Qual a capital?")).toBeInTheDocument();
    // A resposta do assistente aparece ao resolver.
    expect(await screen.findByText("Paris é a capital.")).toBeInTheDocument();

    expect(mockSendMessage).toHaveBeenCalledWith("sess-1", "Qual a capital?");
  });

  it("R5.3: exibe o indicador enquanto sendMessage está pendente e o remove ao resolver", async () => {
    const user = userEvent.setup();
    const pending = deferred<AskResponse>();
    mockSendMessage.mockReturnValue(pending.promise);

    render(<ChatView />);

    await user.type(screen.getByLabelText("Pergunta"), "Pergunta lenta");
    await user.click(screen.getByRole("button", { name: "Enviar" }));

    // Indicador de "processando" visível enquanto pendente.
    expect(await screen.findByTestId("chat-typing")).toBeInTheDocument();

    // Resolve a resposta manualmente.
    pending.resolve(okResponse("Resposta final"));

    // Indicador some e a resposta aparece.
    await waitFor(() => {
      expect(screen.queryByTestId("chat-typing")).not.toBeInTheDocument();
    });
    expect(screen.getByText("Resposta final")).toBeInTheDocument();
  });

  it("R5.4: nova sessão limpa o histórico exibido", async () => {
    const user = userEvent.setup();
    mockSendMessage.mockResolvedValue(okResponse("Uma resposta"));

    render(<ChatView />);

    await user.type(screen.getByLabelText("Pergunta"), "Olá");
    await user.click(screen.getByRole("button", { name: "Enviar" }));

    expect(await screen.findByText("Uma resposta")).toBeInTheDocument();
    expect(screen.getByText("Olá")).toBeInTheDocument();

    // Clica em Nova sessão: o histórico exibido é limpo.
    await user.click(screen.getByRole("button", { name: "Nova sessão" }));

    await waitFor(() => {
      expect(screen.queryByText("Olá")).not.toBeInTheDocument();
    });
    expect(screen.queryByText("Uma resposta")).not.toBeInTheDocument();
    // Cria uma nova sessão (a inicial lazy + a nova = 2 chamadas).
    expect(mockCreateSession).toHaveBeenCalled();
  });

  it("R6.2: status não-ok (ex.: empty_kb) exibe a mensagem da API", async () => {
    const user = userEvent.setup();
    // empty_kb chega como ApiError (409) carregando a mensagem em .detail.
    mockSendMessage.mockRejectedValue(
      new ApiError(409, "Envie arquivos antes de iniciar o chat."),
    );

    render(<ChatView />);

    await user.type(screen.getByLabelText("Pergunta"), "Tem algo aqui?");
    await user.click(screen.getByRole("button", { name: "Enviar" }));

    // A mensagem aparece na bolha do assistente e também no banner de erro.
    const matches = await screen.findAllByText(
      "Envie arquivos antes de iniciar o chat.",
    );
    expect(matches.length).toBeGreaterThanOrEqual(1);
    // Uma delas é a bolha (notice) do assistente no histórico.
    expect(
      matches.some((el) => el.className.includes("chat__bubble-text")),
    ).toBe(true);
  });

  it("R6.2: status não-ok via HTTP 200 (ex.: llm_failure) exibe a message do payload", async () => {
    const user = userEvent.setup();
    mockSendMessage.mockResolvedValue({
      answer: null,
      sources: [],
      answered_from: null,
      status: "llm_failure",
      message: "Não foi possível gerar a resposta. Tente novamente.",
    });

    render(<ChatView />);

    await user.type(screen.getByLabelText("Pergunta"), "Explique X");
    await user.click(screen.getByRole("button", { name: "Enviar" }));

    const notice = await screen.findByText(
      "Não foi possível gerar a resposta. Tente novamente.",
    );
    expect(notice).toBeInTheDocument();
  });

  it("R5.5: resposta com fontes wiki_page e chunk renderiza os chips distintos", async () => {
    const user = userEvent.setup();
    mockSendMessage.mockResolvedValue({
      answer: "Resposta com fontes.",
      sources: [
        {
          kind: "wiki_page",
          page_id: "p1",
          page_title: "Impérios Antigos",
          document_id: null,
          document_name: null,
        },
        {
          kind: "chunk",
          page_id: null,
          page_title: null,
          document_id: "d1",
          document_name: "anotacoes.txt",
        },
      ],
      answered_from: "wiki",
      status: "ok",
      message: null,
    });

    render(<ChatView />);

    await user.type(screen.getByLabelText("Pergunta"), "Fale sobre impérios");
    await user.click(screen.getByRole("button", { name: "Enviar" }));

    // O container das fontes é preenchido (não fica mais vazio).
    const container = await screen.findByTestId("chat-sources");
    const chips = within(container).getAllByTestId("source-chip");
    expect(chips).toHaveLength(2);

    expect(within(container).getByText("Impérios Antigos")).toBeInTheDocument();
    expect(within(container).getByText("anotacoes.txt")).toBeInTheDocument();
    expect(chips[0]).toHaveAttribute("data-kind", "wiki_page");
    expect(chips[1]).toHaveAttribute("data-kind", "chunk");
  });

  it("R5.5: resposta sem fontes não renderiza o container de fontes", async () => {
    const user = userEvent.setup();
    mockSendMessage.mockResolvedValue(okResponse("Sem citações."));

    render(<ChatView />);

    await user.type(screen.getByLabelText("Pergunta"), "Algo simples");
    await user.click(screen.getByRole("button", { name: "Enviar" }));

    expect(await screen.findByText("Sem citações.")).toBeInTheDocument();
    expect(screen.queryByTestId("chat-sources")).not.toBeInTheDocument();
  });

  it("R6.2: invalid_length chega como ApiError (400) e exibe a mensagem da API", async () => {
    const user = userEvent.setup();
    // invalid_length é rejeitado pelo backend como HTTP 400 (ApiError com detail).
    mockSendMessage.mockRejectedValue(
      new ApiError(400, "A pergunta deve ter entre 1 e 2000 caracteres."),
    );

    render(<ChatView />);

    await user.type(screen.getByLabelText("Pergunta"), "?".repeat(5));
    await user.click(screen.getByRole("button", { name: "Enviar" }));

    const matches = await screen.findAllByText(
      "A pergunta deve ter entre 1 e 2000 caracteres.",
    );
    // Aparece na bolha (notice) do assistente e no banner de erro.
    expect(
      matches.some((el) => el.className.includes("chat__bubble-text")),
    ).toBe(true);
  });

  it("R6.2: no_relevant_context via HTTP 200 exibe a message do payload", async () => {
    const user = userEvent.setup();
    mockSendMessage.mockResolvedValue({
      answer: null,
      sources: [],
      answered_from: null,
      status: "no_relevant_context",
      message:
        "Não encontrei informações suficientes nos seus documentos para responder.",
    });

    render(<ChatView />);

    await user.type(screen.getByLabelText("Pergunta"), "Qual o sentido da vida?");
    await user.click(screen.getByRole("button", { name: "Enviar" }));

    const notice = await screen.findByText(
      "Não encontrei informações suficientes nos seus documentos para responder.",
    );
    expect(notice).toBeInTheDocument();
    // Sem answer: nenhuma bolha de resposta "normal" e nenhum container de fontes.
    expect(screen.queryByTestId("chat-sources")).not.toBeInTheDocument();
  });

  it("R6.2: timeout via HTTP 200 exibe a message do payload", async () => {
    const user = userEvent.setup();
    mockSendMessage.mockResolvedValue({
      answer: null,
      sources: [],
      answered_from: null,
      status: "timeout",
      message: "O tempo de resposta foi excedido. Tente novamente.",
    });

    render(<ChatView />);

    await user.type(screen.getByLabelText("Pergunta"), "Pergunta demorada");
    await user.click(screen.getByRole("button", { name: "Enviar" }));

    expect(
      await screen.findByText(
        "O tempo de resposta foi excedido. Tente novamente.",
      ),
    ).toBeInTheDocument();
  });

  it("R5.2: múltiplas trocas aparecem em ordem cronológica no histórico", async () => {
    const user = userEvent.setup();
    mockSendMessage
      .mockResolvedValueOnce(okResponse("Resposta A"))
      .mockResolvedValueOnce(okResponse("Resposta B"));

    render(<ChatView />);

    const input = screen.getByLabelText("Pergunta");
    const send = () => screen.getByRole("button", { name: "Enviar" });

    await user.type(input, "Pergunta A");
    await user.click(send());
    expect(await screen.findByText("Resposta A")).toBeInTheDocument();

    await user.type(input, "Pergunta B");
    await user.click(send());
    expect(await screen.findByText("Resposta B")).toBeInTheDocument();

    // A ordem no DOM reflete a cronologia: PerguntaA → RespostaA → PerguntaB → RespostaB.
    const log = screen.getByRole("log", { name: "Histórico da conversa" });
    const texts = within(log)
      .getAllByText(/Pergunta A|Resposta A|Pergunta B|Resposta B/)
      .map((el) => el.textContent);
    expect(texts).toEqual([
      "Pergunta A",
      "Resposta A",
      "Pergunta B",
      "Resposta B",
    ]);
  });

  it("R5.4: após nova sessão, um novo envio funciona e usa a nova sessão", async () => {
    const user = userEvent.setup();
    // Primeira sessão (lazy) → sess-1; nova sessão → sess-2.
    mockCreateSession
      .mockResolvedValueOnce({ session_id: "sess-1" })
      .mockResolvedValueOnce({ session_id: "sess-2" });
    mockSendMessage
      .mockResolvedValueOnce(okResponse("Primeira resposta"))
      .mockResolvedValueOnce(okResponse("Segunda resposta"));

    render(<ChatView />);

    // Primeiro envio: cria a sessão lazy sess-1.
    await user.type(screen.getByLabelText("Pergunta"), "Primeira");
    await user.click(screen.getByRole("button", { name: "Enviar" }));
    expect(await screen.findByText("Primeira resposta")).toBeInTheDocument();

    // Nova sessão limpa o histórico e cria sess-2.
    await user.click(screen.getByRole("button", { name: "Nova sessão" }));
    await waitFor(() => {
      expect(screen.queryByText("Primeira")).not.toBeInTheDocument();
    });

    // Novo envio funciona e usa a nova sessão.
    await user.type(screen.getByLabelText("Pergunta"), "Segunda");
    await user.click(screen.getByRole("button", { name: "Enviar" }));
    expect(await screen.findByText("Segunda resposta")).toBeInTheDocument();

    expect(mockSendMessage).toHaveBeenLastCalledWith("sess-2", "Segunda");
  });

  it("R5.1: o campo de entrada é limpo após o envio e desabilita o botão quando vazio", async () => {
    const user = userEvent.setup();
    mockSendMessage.mockResolvedValue(okResponse("ok"));

    render(<ChatView />);

    const input = screen.getByLabelText("Pergunta") as HTMLInputElement;
    const send = screen.getByRole("button", { name: "Enviar" });

    // Vazio: botão desabilitado.
    expect(send).toBeDisabled();

    await user.type(input, "Pergunta");
    expect(send).toBeEnabled();

    await user.click(send);

    await waitFor(() => expect(input.value).toBe(""));
    // Bolha do usuário renderizada com a pergunta.
    const bubbles = await screen.findAllByText("Pergunta");
    expect(within(bubbles[0]).getByText("Pergunta")).toBeInTheDocument();
  });
});
