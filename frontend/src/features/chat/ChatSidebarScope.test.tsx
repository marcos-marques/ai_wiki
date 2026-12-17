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
 * Testes de UI da barra lateral de conversas e do seletor de escopo
 * (task 22.3). As dependências da API são injetadas via props no ChatView
 * (padrão de WikiArea), evitando o mock de módulo e isolando a UI do backend.
 *
 * Cobre:
 *   - R5.6/R5.7: listagem das conversas com título e data.
 *   - R5.8:      reabrir uma conversa carrega e exibe o seu histórico.
 *   - R5.9:      título provisório de uma nova conversa; após a 1ª pergunta a
 *                lista é recarregada com o título derivado.
 *   - R5.10:     nova conversa preserva as anteriores na lista.
 *   - R5.11:     o seletor envia `document_ids` na pergunta; sem seleção, a
 *                pergunta é enviada sem escopo (base inteira).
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

function doc(id: string, name: string): DocumentListItem {
  return {
    id,
    name,
    type: "txt",
    size_bytes: 100,
    uploaded_at: "2024-01-01T10:00:00Z",
    status: "indexado",
    error_reason: null,
    chunk_count: 3,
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
    // Por padrão, nenhum documento tem relacionados (relação direta apenas).
    listRelatedDocuments: vi
      .fn()
      .mockResolvedValue([] as RelatedDocument[]),
  };
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("Barra lateral de conversas (task 22.1)", () => {
  it("R5.6/R5.7: lista as conversas com título e data", async () => {
    const deps = makeDeps();
    deps.listChatSessions.mockResolvedValue([
      session("s1", "Impérios antigos", "2024-05-02T14:30:00Z"),
      session("s2", "Química orgânica", "2024-05-01T09:00:00Z"),
    ]);

    render(<ChatView {...deps} />);

    const items = await screen.findAllByTestId("chat-session-item");
    expect(items).toHaveLength(2);
    expect(within(items[0]).getByText("Impérios antigos")).toBeInTheDocument();
    expect(within(items[1]).getByText("Química orgânica")).toBeInTheDocument();
    // A data formatada (pt-BR) aparece no item.
    expect(within(items[0]).getByText(/02\/05\/2024/)).toBeInTheDocument();
  });

  it("R5.8: ao selecionar uma conversa, carrega e exibe o histórico", async () => {
    const user = userEvent.setup();
    const deps = makeDeps();
    deps.listChatSessions.mockResolvedValue([
      session("s1", "Conversa antiga", "2024-05-02T14:30:00Z"),
    ]);
    const history: ChatMessage[] = [
      {
        id: "m1",
        role: "user",
        content: "O que é a Roma antiga?",
        sources: [],
        created_at: "2024-05-02T14:30:00Z",
      },
      {
        id: "m2",
        role: "assistant",
        content: "Roma foi uma civilização da Antiguidade.",
        sources: [
          {
            kind: "wiki_page",
            page_id: "p1",
            page_title: "Roma Antiga",
            document_id: null,
            document_name: null,
          },
        ],
        created_at: "2024-05-02T14:31:00Z",
      },
    ];
    deps.getChatHistory.mockResolvedValue(history);

    render(<ChatView {...deps} />);

    const item = await screen.findByTestId("chat-session-item");
    await user.click(item);

    expect(
      await screen.findByText("O que é a Roma antiga?"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Roma foi uma civilização da Antiguidade."),
    ).toBeInTheDocument();
    // As fontes do histórico persistido também são renderizadas.
    expect(screen.getByText("Roma Antiga")).toBeInTheDocument();
    expect(deps.getChatHistory).toHaveBeenCalledWith("s1");
  });

  it("R5.10: nova conversa preserva as conversas anteriores na lista", async () => {
    const user = userEvent.setup();
    const deps = makeDeps();
    deps.listChatSessions.mockResolvedValue([
      session("s1", "Conversa anterior", "2024-05-02T14:30:00Z"),
    ]);
    deps.createChatSession.mockResolvedValue({ session_id: "sess-new" });

    render(<ChatView {...deps} />);

    expect(await screen.findByText("Conversa anterior")).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: "Nova conversa" }),
    );

    // A nova conversa aparece com título provisório (R5.9) e a anterior segue
    // acessível na lista (R5.10).
    await waitFor(() => {
      expect(screen.getAllByTestId("chat-session-item")).toHaveLength(2);
    });
    const items = screen.getAllByTestId("chat-session-item");
    // O item recém-criado (topo) exibe o título provisório "Nova conversa".
    expect(
      within(items[0]).getByText("Nova conversa"),
    ).toBeInTheDocument();
    // A conversa anterior permanece acessível.
    expect(
      within(items[1]).getByText("Conversa anterior"),
    ).toBeInTheDocument();
  });

  it("R5.9: após a 1ª pergunta, a lista é recarregada com o título derivado", async () => {
    const user = userEvent.setup();
    const deps = makeDeps();
    // 1ª carga: vazio. Após responder, o backend já tem a sessão com título
    // derivado da pergunta.
    deps.listChatSessions
      .mockResolvedValueOnce([])
      .mockResolvedValue([
        session("sess-new", "Qual a capital da França?", "2024-05-03T10:00:00Z"),
      ]);
    deps.createChatSession.mockResolvedValue({ session_id: "sess-new" });
    deps.sendMessage.mockResolvedValue(okResponse("Paris."));

    render(<ChatView {...deps} />);

    await user.type(
      screen.getByLabelText("Pergunta"),
      "Qual a capital da França?",
    );
    await user.click(screen.getByRole("button", { name: "Enviar" }));

    expect(await screen.findByText("Paris.")).toBeInTheDocument();

    // A lista foi recarregada e agora mostra o título derivado.
    await waitFor(() => {
      expect(
        screen.getByTestId("chat-session-item"),
      ).toBeInTheDocument();
    });
    expect(
      within(screen.getByTestId("chat-session-item")).getByText(
        "Qual a capital da França?",
      ),
    ).toBeInTheDocument();
    // listChatSessions chamada na montagem + após a resposta.
    expect(deps.listChatSessions.mock.calls.length).toBeGreaterThanOrEqual(2);
  });
});

describe("Seletor de Escopo_de_Documentos (task 22.2)", () => {
  it("R5.11: buscar e selecionar um documento envia document_ids na pergunta", async () => {
    const user = userEvent.setup();
    const deps = makeDeps();
    deps.listDocuments.mockResolvedValue([
      doc("d1", "anotacoes.txt"),
      doc("d2", "relatorio.pdf"),
    ]);
    deps.createChatSession.mockResolvedValue({ session_id: "sess-1" });
    deps.sendMessage.mockResolvedValue(okResponse("Resposta com escopo."));

    render(<ChatView {...deps} />);

    // Busca por nome e seleciona o resultado.
    const search = await screen.findByTestId("chat-scope-search");
    await user.type(search, "anota");
    const result = await screen.findByTestId("chat-scope-result");
    await user.click(result);

    // O documento vira um chip removível no escopo.
    const chip = await screen.findByTestId("chat-scope-chip");
    expect(within(chip).getByText("anotacoes.txt")).toBeInTheDocument();
    // Sem relacionados, listRelatedDocuments foi consultado mesmo assim.
    expect(deps.listRelatedDocuments).toHaveBeenCalledWith("d1");

    await user.type(screen.getByLabelText("Pergunta"), "Resumo?");
    await user.click(screen.getByRole("button", { name: "Enviar" }));

    expect(await screen.findByText("Resposta com escopo.")).toBeInTheDocument();
    expect(deps.sendMessage).toHaveBeenCalledWith("sess-1", "Resumo?", ["d1"]);
  });

  it("R5.11: selecionar um documento inclui automaticamente os relacionados diretos", async () => {
    const user = userEvent.setup();
    const deps = makeDeps();
    deps.listDocuments.mockResolvedValue([
      doc("d1", "anotacoes.txt"),
      doc("d2", "relatorio.pdf"),
    ]);
    // d1 tem um relacionado direto (d9, que nem está na lista carregada).
    deps.listRelatedDocuments.mockResolvedValue([
      { id: "d9", name: "relacionado.md" } as RelatedDocument,
    ]);
    deps.createChatSession.mockResolvedValue({ session_id: "sess-1" });
    deps.sendMessage.mockResolvedValue(okResponse("Resposta com relacionados."));

    render(<ChatView {...deps} />);

    const search = await screen.findByTestId("chat-scope-search");
    await user.type(search, "anota");
    await user.click(await screen.findByTestId("chat-scope-result"));

    // O escopo agora tem dois chips: o escolhido e o relacionado.
    await waitFor(() => {
      expect(screen.getAllByTestId("chat-scope-chip")).toHaveLength(2);
    });
    expect(screen.getByText("anotacoes.txt")).toBeInTheDocument();
    expect(screen.getByText("relacionado.md")).toBeInTheDocument();

    await user.type(screen.getByLabelText("Pergunta"), "Resumo?");
    await user.click(screen.getByRole("button", { name: "Enviar" }));

    expect(
      await screen.findByText("Resposta com relacionados."),
    ).toBeInTheDocument();
    // O escopo enviado inclui o documento e o seu relacionado direto.
    expect(deps.sendMessage).toHaveBeenCalledWith("sess-1", "Resumo?", [
      "d1",
      "d9",
    ]);
  });

  it("R5.11: sem escopo, a pergunta é enviada sem document_ids (base inteira)", async () => {
    const user = userEvent.setup();
    const deps = makeDeps();
    deps.listDocuments.mockResolvedValue([doc("d1", "anotacoes.txt")]);
    deps.createChatSession.mockResolvedValue({ session_id: "sess-1" });
    deps.sendMessage.mockResolvedValue(okResponse("Resposta base inteira."));

    render(<ChatView {...deps} />);

    // Garante que os documentos carregaram (mas nada é adicionado ao escopo).
    await screen.findByTestId("chat-scope-search");

    await user.type(screen.getByLabelText("Pergunta"), "Pergunta geral?");
    await user.click(screen.getByRole("button", { name: "Enviar" }));

    expect(
      await screen.findByText("Resposta base inteira."),
    ).toBeInTheDocument();
    // Sem escopo: chamada com apenas 2 argumentos.
    expect(deps.sendMessage).toHaveBeenCalledWith("sess-1", "Pergunta geral?");
  });

  it("R5.11: remover um chip tira o documento do escopo", async () => {
    const user = userEvent.setup();
    const deps = makeDeps();
    deps.listDocuments.mockResolvedValue([
      doc("d1", "anotacoes.txt"),
      doc("d2", "relatorio.pdf"),
    ]);
    deps.createChatSession.mockResolvedValue({ session_id: "sess-1" });
    deps.sendMessage.mockResolvedValue(okResponse("ok"));

    render(<ChatView {...deps} />);

    const search = await screen.findByTestId("chat-scope-search");

    // Adiciona d1.
    await user.type(search, "anota");
    await user.click(await screen.findByTestId("chat-scope-result"));
    await screen.findByTestId("chat-scope-chip");

    // Adiciona d2.
    await user.type(search, "relat");
    await user.click(await screen.findByTestId("chat-scope-result"));
    await waitFor(() => {
      expect(screen.getAllByTestId("chat-scope-chip")).toHaveLength(2);
    });

    // Remove o primeiro chip (d1) pelo seu "×".
    const removes = screen.getAllByTestId("chat-scope-chip-remove");
    const removeD1 = removes.find((b) => b.getAttribute("data-doc-id") === "d1");
    await user.click(removeD1!);

    await waitFor(() => {
      expect(screen.getAllByTestId("chat-scope-chip")).toHaveLength(1);
    });

    await user.type(screen.getByLabelText("Pergunta"), "Só d2?");
    await user.click(screen.getByRole("button", { name: "Enviar" }));

    await screen.findByText("ok");
    // Apenas d2 permanece no escopo.
    expect(deps.sendMessage).toHaveBeenCalledWith("sess-1", "Só d2?", ["d2"]);
  });

  it("R5.11: limpar o escopo volta à base inteira", async () => {
    const user = userEvent.setup();
    const deps = makeDeps();
    deps.listDocuments.mockResolvedValue([doc("d1", "anotacoes.txt")]);
    deps.createChatSession.mockResolvedValue({ session_id: "sess-1" });
    deps.sendMessage.mockResolvedValue(okResponse("ok"));

    render(<ChatView {...deps} />);

    const search = await screen.findByTestId("chat-scope-search");
    await user.type(search, "anota");
    await user.click(await screen.findByTestId("chat-scope-result"));
    await screen.findByTestId("chat-scope-chip");

    // Limpa todo o escopo.
    await user.click(screen.getByTestId("chat-scope-clear"));
    await waitFor(() => {
      expect(screen.queryByTestId("chat-scope-chip")).not.toBeInTheDocument();
    });

    await user.type(screen.getByLabelText("Pergunta"), "Após limpar?");
    await user.click(screen.getByRole("button", { name: "Enviar" }));

    await screen.findByText("ok");
    expect(deps.sendMessage).toHaveBeenCalledWith("sess-1", "Após limpar?");
  });
});
