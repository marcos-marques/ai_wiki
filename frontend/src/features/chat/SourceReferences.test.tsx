import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import SourceReferences from "./SourceReferences";
import type { SourceReference } from "../../api/types";

/**
 * Testes de UI das referências de origem (task 15.2 — R5.5, R3.5).
 *
 * Verifica a distinção visual entre citações de Pagina_Wiki (kind wiki_page)
 * e citações de Chunk/Documento do Fallback_Vetorial (kind chunk), a
 * renderização de múltiplos chips e o caso vazio (nada renderizado).
 */

function wikiSource(title: string, pageId = "page-1"): SourceReference {
  return {
    kind: "wiki_page",
    page_id: pageId,
    page_title: title,
    document_id: null,
    document_name: null,
  };
}

function chunkSource(name: string, docId = "doc-1"): SourceReference {
  return {
    kind: "chunk",
    page_id: null,
    page_title: null,
    document_id: docId,
    document_name: name,
  };
}

describe("SourceReferences (task 15.2)", () => {
  it("R5.5: kind wiki_page renderiza o page_title com o estilo de página de wiki", () => {
    render(<SourceReferences sources={[wikiSource("História de Roma")]} />);

    const chip = screen.getByTestId("source-chip");
    expect(within(chip).getByText("História de Roma")).toBeInTheDocument();
    // Distinção de origem: classe e data-kind próprios da wiki.
    expect(chip).toHaveAttribute("data-kind", "wiki_page");
    expect(chip.className).toContain("sources__chip--wiki");
    // Acessibilidade: o tipo de origem fica disponível a leitores de tela.
    expect(within(chip).getByText("Página da wiki")).toBeInTheDocument();
  });

  it("R5.5: kind chunk renderiza o document_name com o estilo de documento", () => {
    render(<SourceReferences sources={[chunkSource("relatorio.pdf")]} />);

    const chip = screen.getByTestId("source-chip");
    expect(within(chip).getByText("relatorio.pdf")).toBeInTheDocument();
    expect(chip).toHaveAttribute("data-kind", "chunk");
    expect(chip.className).toContain("sources__chip--chunk");
    expect(within(chip).getByText("Documento")).toBeInTheDocument();
  });

  it("R5.5: múltiplas fontes renderizam múltiplos chips e distinguem os tipos", () => {
    render(
      <SourceReferences
        sources={[
          wikiSource("Página A", "page-a"),
          wikiSource("Página B", "page-b"),
          chunkSource("dados.csv", "doc-x"),
        ]}
      />,
    );

    const chips = screen.getAllByTestId("source-chip");
    expect(chips).toHaveLength(3);

    const kinds = chips.map((c) => c.getAttribute("data-kind"));
    expect(kinds).toEqual(["wiki_page", "wiki_page", "chunk"]);

    // O cabeçalho "Fontes:" acompanha o grupo.
    expect(screen.getByText("Fontes:")).toBeInTheDocument();
    // O grupo é anunciado como fontes da resposta (acessibilidade).
    expect(
      screen.getByRole("group", { name: "Fontes da resposta" }) ??
        screen.getByLabelText("Fontes da resposta"),
    ).toBeInTheDocument();
  });

  it("sem fontes: nada é renderizado", () => {
    const { container } = render(<SourceReferences sources={[]} />);
    expect(container).toBeEmptyDOMElement();
    expect(screen.queryByText("Fontes:")).not.toBeInTheDocument();
  });

  it("usa rótulos de fallback quando título/nome estão ausentes", () => {
    render(
      <SourceReferences
        sources={[
          {
            kind: "wiki_page",
            page_id: "p1",
            page_title: null,
            document_id: null,
            document_name: null,
          },
          {
            kind: "chunk",
            page_id: null,
            page_title: null,
            document_id: "d1",
            document_name: null,
          },
        ]}
      />,
    );

    expect(screen.getByText("Página da wiki", { selector: ".sources__chip-label" }))
      .toBeInTheDocument();
    expect(screen.getByText("Documento", { selector: ".sources__chip-label" }))
      .toBeInTheDocument();
  });
});
