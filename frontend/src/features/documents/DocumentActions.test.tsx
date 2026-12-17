/*
 * Testes de UI para remoção com confirmação e reprocessamento (task 14.3).
 *
 * Cobrem o comportamento desta tarefa, injetando as dependências via props do
 * DocumentsArea (deleteDocument / reprocessDocument / listDocuments):
 *
 *   - "Remover" abre um diálogo de CONFIRMAÇÃO; nada é removido antes de
 *     confirmar (R4.2).
 *   - Confirmar chama deleteDocument(id) e a lista é ATUALIZADA — o documento
 *     some (R4.4).
 *   - Cancelar fecha o diálogo sem chamar deleteDocument (R4.2).
 *   - "Reprocessar" só aparece quando o status é "falha no processamento"; ao
 *     clicar, chama reprocessDocument(id) e a lista é atualizada (R4.5).
 *   - Erros das ações exibem a mensagem retornada sem quebrar a lista.
 */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { DocumentListItem } from "../../api/types";
import { DocumentsArea } from "./DocumentsArea";

function makeDoc(overrides: Partial<DocumentListItem> = {}): DocumentListItem {
  return {
    id: "doc-1",
    name: "relatorio.pdf",
    type: "pdf",
    size_bytes: 2048,
    uploaded_at: "2024-05-10T14:30:00Z",
    status: "indexado",
    error_reason: null,
    chunk_count: 3,
    ...overrides,
  };
}

/** Cria uma função listDocuments que devolve valores diferentes por chamada. */
function sequencedList(...batches: DocumentListItem[][]) {
  const fn = vi.fn<() => Promise<DocumentListItem[]>>();
  for (const batch of batches) {
    fn.mockResolvedValueOnce(batch);
  }
  // A última resposta se repete para chamadas extras (polling residual etc.).
  fn.mockResolvedValue(batches[batches.length - 1] ?? []);
  return fn;
}

afterEach(() => {
  vi.clearAllMocks();
});

describe("DocumentsArea — remoção com confirmação (R4.2, R4.4)", () => {
  it("o botão Remover abre o diálogo de confirmação", async () => {
    const user = userEvent.setup();
    render(
      <DocumentsArea
        listDocuments={vi.fn().mockResolvedValue([makeDoc()])}
        uploadDocuments={vi.fn()}
        deleteDocument={vi.fn()}
        reprocessDocument={vi.fn()}
        pollIntervalMs={9999}
      />,
    );

    await screen.findByText("relatorio.pdf");

    // Sem diálogo inicialmente.
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Remover" }));

    const dialog = screen.getByRole("dialog");
    expect(dialog).toBeInTheDocument();
    expect(
      within(dialog).getByText(/Tem certeza de que deseja remover/),
    ).toBeInTheDocument();
    expect(within(dialog).getByText(/relatorio\.pdf/)).toBeInTheDocument();
  });

  it("confirmar chama deleteDocument e atualiza a lista (o documento some)", async () => {
    const user = userEvent.setup();
    const deleteFn = vi.fn().mockResolvedValue(undefined);
    // 1ª carga: com o documento; 2ª (após remoção): lista vazia.
    const listFn = sequencedList([makeDoc()], []);

    render(
      <DocumentsArea
        listDocuments={listFn}
        uploadDocuments={vi.fn()}
        deleteDocument={deleteFn}
        reprocessDocument={vi.fn()}
        pollIntervalMs={9999}
      />,
    );

    await screen.findByText("relatorio.pdf");
    await user.click(screen.getByRole("button", { name: "Remover" }));

    const dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Remover" }));

    await waitFor(() => expect(deleteFn).toHaveBeenCalledTimes(1));
    expect(deleteFn).toHaveBeenCalledWith("doc-1");

    // A lista é atualizada: o documento some e o estado vazio aparece.
    expect(await screen.findByTestId("doc-list-empty")).toBeInTheDocument();
    expect(screen.queryByText("relatorio.pdf")).not.toBeInTheDocument();
    // O diálogo é fechado.
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("cancelar fecha o diálogo sem chamar deleteDocument", async () => {
    const user = userEvent.setup();
    const deleteFn = vi.fn();

    render(
      <DocumentsArea
        listDocuments={vi.fn().mockResolvedValue([makeDoc()])}
        uploadDocuments={vi.fn()}
        deleteDocument={deleteFn}
        reprocessDocument={vi.fn()}
        pollIntervalMs={9999}
      />,
    );

    await screen.findByText("relatorio.pdf");
    await user.click(screen.getByRole("button", { name: "Remover" }));

    const dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Cancelar" }));

    expect(deleteFn).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    // O documento continua na lista.
    expect(screen.getByText("relatorio.pdf")).toBeInTheDocument();
  });

  it("exibe a mensagem de erro quando deleteDocument falha, sem quebrar a lista", async () => {
    const user = userEvent.setup();
    const deleteFn = vi
      .fn()
      .mockRejectedValue(new Error("Falha ao remover no servidor."));

    render(
      <DocumentsArea
        listDocuments={vi.fn().mockResolvedValue([makeDoc()])}
        uploadDocuments={vi.fn()}
        deleteDocument={deleteFn}
        reprocessDocument={vi.fn()}
        pollIntervalMs={9999}
      />,
    );

    await screen.findByText("relatorio.pdf");
    await user.click(screen.getByRole("button", { name: "Remover" }));
    const dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Remover" }));

    expect(
      await screen.findByText("Falha ao remover no servidor."),
    ).toBeInTheDocument();
    // A lista permanece intacta.
    expect(screen.getByText("relatorio.pdf")).toBeInTheDocument();
  });
});

describe("DocumentsArea — reprocessamento (R4.5)", () => {
  it("o botão Reprocessar NÃO aparece para documentos indexados/em processamento", async () => {
    render(
      <DocumentsArea
        listDocuments={vi.fn().mockResolvedValue([
          makeDoc({ id: "a", name: "ok.pdf", status: "indexado" }),
          makeDoc({
            id: "b",
            name: "proc.pdf",
            status: "em processamento",
          }),
        ])}
        uploadDocuments={vi.fn()}
        deleteDocument={vi.fn()}
        reprocessDocument={vi.fn()}
        pollIntervalMs={9999}
      />,
    );

    await screen.findByText("ok.pdf");
    expect(
      screen.queryByRole("button", { name: /Reprocessar/ }),
    ).not.toBeInTheDocument();
  });

  it("o botão Reprocessar aparece em falha e, ao clicar, chama reprocessDocument e atualiza", async () => {
    const user = userEvent.setup();
    const reprocessFn = vi.fn().mockResolvedValue({
      id: "doc-1",
      status: "em processamento",
      error_reason: null,
      chunk_count: 0,
    });
    // 1ª carga: falha; 2ª (após reprocessar): em processamento.
    const listFn = sequencedList(
      [
        makeDoc({
          status: "falha no processamento",
          error_reason: "Tempo limite excedido",
        }),
      ],
      [makeDoc({ status: "em processamento" })],
    );

    render(
      <DocumentsArea
        listDocuments={listFn}
        uploadDocuments={vi.fn()}
        deleteDocument={vi.fn()}
        reprocessDocument={reprocessFn}
        pollIntervalMs={9999}
      />,
    );

    await screen.findByText("relatorio.pdf");
    const reprocessBtn = screen.getByRole("button", { name: /Reprocessar/ });
    expect(reprocessBtn).toBeInTheDocument();

    await user.click(reprocessBtn);

    await waitFor(() => expect(reprocessFn).toHaveBeenCalledTimes(1));
    expect(reprocessFn).toHaveBeenCalledWith("doc-1");

    // A lista reflete o novo status "em processamento".
    expect(await screen.findByText("em processamento")).toBeInTheDocument();
  });

  it("exibe a mensagem de erro quando reprocessDocument falha, sem quebrar a lista", async () => {
    const user = userEvent.setup();
    const reprocessFn = vi
      .fn()
      .mockRejectedValue(new Error("Não foi possível reprocessar."));

    render(
      <DocumentsArea
        listDocuments={vi.fn().mockResolvedValue([
          makeDoc({ status: "falha no processamento" }),
        ])}
        uploadDocuments={vi.fn()}
        deleteDocument={vi.fn()}
        reprocessDocument={reprocessFn}
        pollIntervalMs={9999}
      />,
    );

    await screen.findByText("relatorio.pdf");
    await user.click(screen.getByRole("button", { name: /Reprocessar/ }));

    expect(
      await screen.findByText("Não foi possível reprocessar."),
    ).toBeInTheDocument();
    expect(screen.getByText("relatorio.pdf")).toBeInTheDocument();
  });
});
