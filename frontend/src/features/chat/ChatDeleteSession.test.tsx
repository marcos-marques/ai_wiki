import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ChatView from "./ChatView";
import type {
  AskResponse,
  ChatMessage,
  DocumentListItem,
  RelatedDocument,
  SessionSummary,
} from "../../api/types";

/*
 * Testes de UI da exclusão de conversa.
 *
 * As dependências da API são injetadas via props no ChatView (padrão de
 * WikiArea/DocumentsArea), evitando o mock de módulo e isolando a UI do
 * backend. Cobre o comportamento confirmado:
 *   - a lixeira em cada item pede confirmação (ação irreversível);
 *   - confirmar chama deleteChatSession(id) e remove a conversa da lista;
 *   - cancelar não chama a API e mantém a conversa;
 *   - excluir a conversa ATIVA limpa o chat / inicia uma nova conversa.
 */

function okResponse(answer: string): AskResponse {
  return {
    answer,
    sources: [],
    answered_from: "wiki",
    status: "ok",
    message: null,
  };
}

function session(
  id: string,
  title: string,
  updatedAt: string,
): SessionSummary {
  return {
    session_id: id,
    title,
    created_at: updatedAt,
    updated_at: updatedAt,
  };
}

/** Conjunto de mocks default reutilizável entre os testes. */
function makeDeps() {
  return {
    createChatSession: vi.fn().mockResolvedValue({ session_id: "sess-new" }),
    sendMessage: vi.fn().mockResolvedValue(okResponse("Resposta")),
    listChatSessions: vi.fn().mockResolvedValue([] as SessionSummary[]),
    getChatHistory: vi.fn().mockResolvedValue([] as ChatMessage[]),
    deleteChatSession: vi.fn().mockResolvedValue(undefined),
    listDocuments: vi.fn().mockResolvedValue([] as DocumentListItem[]),
    listRelatedDocuments: vi.fn().mockResolvedValue([] as RelatedDocument[]),
  };
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("Excluir conversa", () => {
  it("clicar na lixeira pede confirmação; confirmar exclui e remove da lista", async () => {
    const user = userEvent.setup();
    const deps = makeDeps();
    deps.listChatSessions.mockResolvedValue([
      session("s1", "Impérios antigos", "2024-05-02T14:30:00Z"),
      session("s2", "Química orgânica", "2024-05-01T09:00:00Z"),
    ]);

    render(<ChatView {...deps} />);

    // Duas conversas na lista.
    const items = await screen.findAllByTestId("chat-session-item");
    expect(items).toHaveLength(2);

    // Clica na lixeira da primeira conversa.
    const deleteButtons = screen.getAllByTestId("chat-session-delete");
    const deleteS1 = deleteButtons.find(
      (b) => b.getAttribute("data-session-id") === "s1",
    );
    await user.click(deleteS1!);

    // O diálogo de confirmação aparece (nada foi excluído ainda).
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("Excluir conversa")).toBeInTheDocument();
    expect(deps.deleteChatSession).not.toHaveBeenCalled();

    // Confirma a exclusão.
    await user.click(within(dialog).getByRole("button", { name: "Excluir" }));

    // A API foi chamada com o id correto.
    await waitFor(() => {
      expect(deps.deleteChatSession).toHaveBeenCalledWith("s1");
    });

    // A conversa some da lista; a outra permanece.
    await waitFor(() => {
      expect(screen.getAllByTestId("chat-session-item")).toHaveLength(1);
    });
    expect(screen.queryByText("Impérios antigos")).not.toBeInTheDocument();
    expect(screen.getByText("Química orgânica")).toBeInTheDocument();
  });

  it("cancelar o diálogo não chama a API e mantém a conversa", async () => {
    const user = userEvent.setup();
    const deps = makeDeps();
    deps.listChatSessions.mockResolvedValue([
      session("s1", "Impérios antigos", "2024-05-02T14:30:00Z"),
    ]);

    render(<ChatView {...deps} />);

    await screen.findByTestId("chat-session-item");
    await user.click(screen.getByTestId("chat-session-delete"));

    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Cancelar" }));

    // Diálogo fecha, nada é excluído, conversa permanece.
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(deps.deleteChatSession).not.toHaveBeenCalled();
    expect(screen.getByText("Impérios antigos")).toBeInTheDocument();
  });

  it("excluir a conversa ATIVA limpa o chat e inicia uma nova", async () => {
    const user = userEvent.setup();
    const deps = makeDeps();
    deps.listChatSessions.mockResolvedValue([
      session("s1", "Conversa ativa", "2024-05-02T14:30:00Z"),
    ]);
    deps.getChatHistory.mockResolvedValue([
      {
        id: "m1",
        role: "user",
        content: "Pergunta anterior",
        sources: [],
        created_at: "2024-05-02T14:30:00Z",
      },
      {
        id: "m2",
        role: "assistant",
        content: "Resposta anterior",
        sources: [],
        created_at: "2024-05-02T14:31:00Z",
      },
    ] as ChatMessage[]);
    deps.createChatSession.mockResolvedValue({ session_id: "sess-fresh" });

    render(<ChatView {...deps} />);

    // Abre a conversa e carrega o histórico.
    await user.click(await screen.findByTestId("chat-session-item"));
    expect(await screen.findByText("Pergunta anterior")).toBeInTheDocument();
    expect(screen.getByText("Resposta anterior")).toBeInTheDocument();

    // Exclui a conversa ativa.
    await user.click(screen.getByTestId("chat-session-delete"));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Excluir" }));

    await waitFor(() => {
      expect(deps.deleteChatSession).toHaveBeenCalledWith("s1");
    });

    // O chat foi limpo: o histórico anterior não é mais exibido.
    await waitFor(() => {
      expect(screen.queryByText("Pergunta anterior")).not.toBeInTheDocument();
    });
    expect(screen.queryByText("Resposta anterior")).not.toBeInTheDocument();
    // Uma nova conversa foi iniciada.
    expect(deps.createChatSession).toHaveBeenCalled();
  });
});
