/*
 * Testes de UI CONSOLIDADOS do gerenciamento de documentos (task 14.4).
 *
 * Esta suíte não reimplementa os fluxos já cobertos em detalhe por:
 *   - DocumentsArea.test.tsx  → listagem (R4.1), upload + resultado por arquivo
 *     e erro de lote (R6.1), polling em processamento → indexado (R2.4, R2.5),
 *     fiação padrão via vi.mock do client (listDocuments/uploadDocuments/
 *     deleteDocument/reprocessDocument).
 *   - DocumentActions.test.tsx → diálogo de confirmação de remoção (R4.2),
 *     atualização da lista após remoção (R4.4), botão de reprocessar só em
 *     falha e sua invocação (R4.5), mensagens de erro das ações.
 *   - StatusChip.test.tsx → mapeamento de cada status à classe de cor (R4.1).
 *   - format.test.ts → formatação de tamanho e data (R4.1).
 *
 * O objetivo aqui é FECHAR as lacunas remanescentes da Testing Strategy de UI
 * de documentos, garantindo cobertura explícita e rastreável dos requisitos
 * R4.1, R4.2, R4.4, R4.5, R2.4, R2.5 e R6.1, sem duplicar os cenários acima:
 *
 *   1. R2.4/R2.5 — o chip de status expõe semântica acessível (role="status"
 *      + aria-label) para "em processamento" e "indexado", além da cor.
 *   2. R6.1 — quando um arquivo é rejeitado SEM motivo informado, a UI exibe um
 *      texto de fallback em vez de deixar o motivo em branco.
 *   3. R4.5 — em uma lista com status MISTOS, o botão "Reprocessar" aparece
 *      exatamente na linha em falha e em nenhuma outra (verificação por linha).
 *   4. R4.1 — completude da listagem: cada linha contém nome, tipo, tamanho,
 *      data e status (reforço consolidado sobre múltiplos documentos).
 */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type {
  DocumentListItem,
  UploadBatchResponse,
} from "../../api/types";
import { DocumentsArea } from "./DocumentsArea";
import { StatusChip } from "./StatusChip";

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

// --------------------------------------------------------------------------- //
// R2.4 / R2.5 — semântica acessível do status de processamento
// --------------------------------------------------------------------------- //
describe("StatusChip — acessibilidade do status (R2.4, R2.5)", () => {
  it("'em processamento' é anunciado como status via role e aria-label", () => {
    render(<StatusChip status="em processamento" />);
    const chip = screen.getByRole("status");
    expect(chip).toHaveAttribute("aria-label", "Status: em processamento");
    expect(chip).toHaveTextContent("em processamento");
  });

  it("'indexado' é anunciado como status via role e aria-label", () => {
    render(<StatusChip status="indexado" />);
    const chip = screen.getByRole("status");
    expect(chip).toHaveAttribute("aria-label", "Status: indexado");
    expect(chip).toHaveTextContent("indexado");
  });
});

// --------------------------------------------------------------------------- //
// R6.1 — mensagem de falha de upload por arquivo, inclusive sem motivo
// --------------------------------------------------------------------------- //
describe("DocumentsArea — rejeição de arquivo sem motivo (R6.1)", () => {
  it("exibe um texto de fallback quando o arquivo é rejeitado sem motivo", async () => {
    const user = userEvent.setup();
    const uploadFn = vi
      .fn<(files: File[]) => Promise<UploadBatchResponse>>()
      .mockResolvedValue({
        results: [
          // Rejeitado, mas o backend não enviou `reason`.
          { filename: "sem-motivo.bin", accepted: false, document_id: null, reason: null },
        ],
      });

    render(
      <DocumentsArea
        listDocuments={vi.fn().mockResolvedValue([])}
        uploadDocuments={uploadFn}
        deleteDocument={vi.fn()}
        reprocessDocument={vi.fn()}
        pollIntervalMs={9999}
      />,
    );

    await screen.findByTestId("doc-list-empty");

    const input = screen.getByLabelText("Selecionar arquivos", {
      selector: "input",
    });
    await user.upload(
      input as HTMLInputElement,
      new File(["x"], "sem-motivo.bin", { type: "application/octet-stream" }),
    );
    await user.click(screen.getByRole("button", { name: /Enviar 1 arquivo/ }));

    await waitFor(() => expect(uploadFn).toHaveBeenCalledTimes(1));

    // A UI não deixa o motivo em branco: usa o texto de fallback.
    expect(
      await screen.findByText(/Rejeitado: motivo não informado/),
    ).toBeInTheDocument();
  });
});

// --------------------------------------------------------------------------- //
// R4.5 — "Reprocessar" só na linha em falha, em uma lista com status mistos
// --------------------------------------------------------------------------- //
describe("DocumentsArea — reprocessar apenas em falha, lista mista (R4.5)", () => {
  it("mostra 'Reprocessar' exatamente na linha em falha e em nenhuma outra", async () => {
    render(
      <DocumentsArea
        listDocuments={vi.fn().mockResolvedValue([
          makeDoc({ id: "ok", name: "indexado.pdf", status: "indexado" }),
          makeDoc({
            id: "proc",
            name: "processando.pdf",
            status: "em processamento",
          }),
          makeDoc({
            id: "err",
            name: "falhou.pdf",
            status: "falha no processamento",
            error_reason: "Tempo limite excedido",
          }),
        ])}
        uploadDocuments={vi.fn()}
        deleteDocument={vi.fn()}
        reprocessDocument={vi.fn()}
        pollIntervalMs={9999}
      />,
    );

    await screen.findByText("falhou.pdf");

    // Apenas um botão "Reprocessar" na tabela inteira.
    const reprocessButtons = screen.getAllByRole("button", {
      name: /Reprocessar/,
    });
    expect(reprocessButtons).toHaveLength(1);

    // Ele está na linha do documento em falha.
    const failedRow = screen.getByText("falhou.pdf").closest("tr")!;
    expect(
      within(failedRow).getByRole("button", { name: /Reprocessar/ }),
    ).toBeInTheDocument();

    // As demais linhas não têm o botão.
    const okRow = screen.getByText("indexado.pdf").closest("tr")!;
    const procRow = screen.getByText("processando.pdf").closest("tr")!;
    expect(
      within(okRow).queryByRole("button", { name: /Reprocessar/ }),
    ).not.toBeInTheDocument();
    expect(
      within(procRow).queryByRole("button", { name: /Reprocessar/ }),
    ).not.toBeInTheDocument();

    // Toda linha continua oferecendo "Remover" (R4.2/R4.3 disponíveis sempre).
    expect(
      within(okRow).getByRole("button", { name: "Remover" }),
    ).toBeInTheDocument();
  });
});

// --------------------------------------------------------------------------- //
// R4.1 — completude da listagem consolidada sobre múltiplos documentos
// --------------------------------------------------------------------------- //
describe("DocumentsArea — completude da listagem (R4.1)", () => {
  it("cada linha exibe nome, tipo, tamanho, data e status para todos os docs", async () => {
    const docs = [
      makeDoc({
        id: "a",
        name: "manual.pdf",
        type: "pdf",
        size_bytes: 1024 * 1024,
        uploaded_at: "2024-01-02T10:00:00Z",
        status: "indexado",
      }),
      makeDoc({
        id: "b",
        name: "planilha.csv",
        type: "csv",
        size_bytes: 512,
        uploaded_at: "2024-03-04T12:00:00Z",
        status: "em processamento",
      }),
    ];

    render(
      <DocumentsArea
        listDocuments={vi.fn().mockResolvedValue(docs)}
        uploadDocuments={vi.fn()}
        deleteDocument={vi.fn()}
        reprocessDocument={vi.fn()}
        pollIntervalMs={9999}
      />,
    );

    await screen.findByText("manual.pdf");

    const row1 = screen.getByText("manual.pdf").closest("tr")!;
    expect(within(row1).getByText("pdf")).toBeInTheDocument();
    expect(within(row1).getByText("1.0 MB")).toBeInTheDocument();
    expect(within(row1).getByText("indexado")).toBeInTheDocument();
    // A data é formatada (não o ISO cru) e traz o ano.
    expect(within(row1).getByText(/2024/)).toBeInTheDocument();

    const row2 = screen.getByText("planilha.csv").closest("tr")!;
    expect(within(row2).getByText("csv")).toBeInTheDocument();
    expect(within(row2).getByText("512 B")).toBeInTheDocument();
    expect(within(row2).getByText("em processamento")).toBeInTheDocument();
    expect(within(row2).getByText(/2024/)).toBeInTheDocument();
  });
});
