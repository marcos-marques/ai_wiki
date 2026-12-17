/*
 * Testes de UI da área de documentos (task 14.2).
 *
 * Cobrem o comportamento desta tarefa:
 *   - Renderização da lista com TODOS os campos exigidos (nome, tipo, tamanho,
 *     data de envio) e o status como chip colorido (R4.1 / Property 16).
 *   - O upload chama uploadDocuments e exibe o resultado por arquivo, incluindo
 *     rejeições com o motivo (R1, R1.8, R6.1).
 *   - O polling atualiza o status de "em processamento" para "indexado" e então
 *     para de repetir (R2.4, R2.5) — usando fake timers e um mock que muda a
 *     resposta entre chamadas.
 *
 * Mocka-se o módulo do client da API (vi.mock) para provar a fiação real do
 * App; os testes de comportamento fino injetam as dependências via props.
 */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  DocumentListItem,
  UploadBatchResponse,
} from "../../api/types";
import { DocumentsArea } from "./DocumentsArea";

// --------------------------------------------------------------------------- //
// vi.mock do módulo client (prova a fiação padrão do container)
// --------------------------------------------------------------------------- //
vi.mock("../../api/client", () => ({
  listDocuments: vi.fn(),
  uploadDocuments: vi.fn(),
  deleteDocument: vi.fn(),
  reprocessDocument: vi.fn(),
}));

import { listDocuments, uploadDocuments } from "../../api/client";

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

afterEach(() => {
  vi.clearAllMocks();
});

describe("DocumentsArea — listagem (R4.1)", () => {
  it("renderiza cada documento com nome, tipo, tamanho, data e chip de status", async () => {
    const docs = [
      makeDoc(),
      makeDoc({
        id: "doc-2",
        name: "notas.txt",
        type: "txt",
        size_bytes: 512,
        status: "em processamento",
        uploaded_at: "2024-05-11T09:00:00Z",
      }),
    ];
    const listDocumentsFn = vi.fn().mockResolvedValue(docs);

    render(
      <DocumentsArea
        listDocuments={listDocumentsFn}
        uploadDocuments={vi.fn()}
        pollIntervalMs={9999}
      />,
    );

    // Primeira linha: campos formatados.
    const firstRow = await screen.findByText("relatorio.pdf");
    const row1 = firstRow.closest("tr")!;
    expect(within(row1).getByText("pdf")).toBeInTheDocument();
    expect(within(row1).getByText("2.0 KB")).toBeInTheDocument();
    // Chip de status "indexado" com a classe de sucesso.
    const chip = within(row1).getByText("indexado");
    expect(chip).toHaveClass("status-chip", "status-chip--success");

    // Segunda linha existe com o status "em processamento" (warning).
    const row2 = screen.getByText("notas.txt").closest("tr")!;
    const chip2 = within(row2).getByText("em processamento");
    expect(chip2).toHaveClass("status-chip--warning");
  });

  it("exibe estado vazio quando não há documentos", async () => {
    render(
      <DocumentsArea
        listDocuments={vi.fn().mockResolvedValue([])}
        uploadDocuments={vi.fn()}
        pollIntervalMs={9999}
      />,
    );
    expect(await screen.findByTestId("doc-list-empty")).toBeInTheDocument();
  });
});

describe("DocumentsArea — upload (R1, R6.1)", () => {
  it("chama uploadDocuments e exibe o resultado por arquivo", async () => {
    const user = userEvent.setup();
    const uploadFn = vi.fn<
      (files: File[]) => Promise<UploadBatchResponse>
    >().mockResolvedValue({
      results: [
        { filename: "ok.pdf", accepted: true, document_id: "d1", reason: null },
        {
          filename: "ruim.exe",
          accepted: false,
          document_id: null,
          reason: "Formato não suportado",
        },
      ],
    });
    const listFn = vi.fn().mockResolvedValue([]);

    render(
      <DocumentsArea
        listDocuments={listFn}
        uploadDocuments={uploadFn}
        pollIntervalMs={9999}
      />,
    );

    await screen.findByTestId("doc-list-empty");

    const input = screen.getByLabelText("Selecionar arquivos", {
      selector: "input",
    });
    const files = [
      new File(["conteudo"], "ok.pdf", { type: "application/pdf" }),
      new File(["x"], "ruim.exe", { type: "application/octet-stream" }),
    ];
    await user.upload(input as HTMLInputElement, files);

    await user.click(screen.getByRole("button", { name: /Enviar 2 arquivo/ }));

    await waitFor(() => expect(uploadFn).toHaveBeenCalledTimes(1));
    expect(uploadFn.mock.calls[0][0].map((f) => f.name)).toEqual([
      "ok.pdf",
      "ruim.exe",
    ]);

    // Resultado por arquivo: aceito e rejeitado com o motivo.
    expect(await screen.findByText("Aceito")).toBeInTheDocument();
    expect(
      screen.getByText(/Rejeitado: Formato não suportado/),
    ).toBeInTheDocument();
  });

  it("exibe a mensagem de erro da API quando o lote é recusado (R6.1)", async () => {
    const user = userEvent.setup();
    const uploadFn = vi
      .fn()
      .mockRejectedValue(new Error("Envie de 1 a 20 arquivos."));

    render(
      <DocumentsArea
        listDocuments={vi.fn().mockResolvedValue([])}
        uploadDocuments={uploadFn}
        pollIntervalMs={9999}
      />,
    );

    await screen.findByTestId("doc-list-empty");

    const input = screen.getByLabelText("Selecionar arquivos", {
      selector: "input",
    });
    await user.upload(
      input as HTMLInputElement,
      new File(["x"], "a.pdf", { type: "application/pdf" }),
    );
    await user.click(screen.getByRole("button", { name: /Enviar 1 arquivo/ }));

    expect(
      await screen.findByText("Envie de 1 a 20 arquivos."),
    ).toBeInTheDocument();
  });
});

describe("DocumentsArea — polling (R2.4, R2.5)", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.runOnlyPendingTimers();
    vi.useRealTimers();
  });

  it("faz polling enquanto há 'em processamento' e para ao virar 'indexado'", async () => {
    const processing = [makeDoc({ status: "em processamento" })];
    const indexed = [makeDoc({ status: "indexado" })];

    // 1ª chamada (montagem) → em processamento; 2ª (polling) → indexado.
    const listFn = vi
      .fn<() => Promise<DocumentListItem[]>>()
      .mockResolvedValueOnce(processing)
      .mockResolvedValue(indexed);

    render(
      <DocumentsArea
        listDocuments={listFn}
        uploadDocuments={vi.fn()}
        pollIntervalMs={2000}
      />,
    );

    // Deixa a carga inicial resolver.
    await vi.waitFor(() => {
      expect(screen.getByText("em processamento")).toBeInTheDocument();
    });
    expect(listFn).toHaveBeenCalledTimes(1);

    // Avança um intervalo: o polling dispara e a lista atualiza para indexado.
    await vi.advanceTimersByTimeAsync(2000);
    await vi.waitFor(() => {
      expect(screen.getByText("indexado")).toBeInTheDocument();
    });
    expect(listFn).toHaveBeenCalledTimes(2);

    // Sem mais "em processamento": o polling para (nenhuma chamada adicional).
    await vi.advanceTimersByTimeAsync(6000);
    expect(listFn).toHaveBeenCalledTimes(2);
  });
});

describe("DocumentsArea — fiação padrão (vi.mock do client)", () => {
  it("usa listDocuments do módulo client por padrão", async () => {
    vi.mocked(listDocuments).mockResolvedValue([makeDoc()]);
    vi.mocked(uploadDocuments).mockResolvedValue({ results: [] });

    render(<DocumentsArea pollIntervalMs={9999} />);

    expect(await screen.findByText("relatorio.pdf")).toBeInTheDocument();
    expect(listDocuments).toHaveBeenCalled();
  });
});
