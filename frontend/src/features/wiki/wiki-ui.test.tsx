/*
 * Testes de UI da navegação da Wiki (task 21.3).
 *
 * Cobre os requisitos da área de Wiki (R8) através do WikiArea, injetando as
 * funções da API (listWikiPages / getWikiPage) como props — o mesmo padrão de
 * injeção usado pelo DocumentsArea nos testes de 14.4:
 *
 *   - R8.1: o índice lista as páginas por título e tópico.
 *   - R8.2: selecionar uma página abre o detalhe e exibe o conteúdo curado.
 *   - R8.3/R8.4: os relacionados aparecem como chips navegáveis; clicar em um
 *     deles abre a página-alvo e mostra os relacionados próprios dela.
 *   - R8.5: índice vazio exibe o estado de "wiki vazia".
 *   - R8.6: a área é somente leitura (sem affordances de edição de relações).
 */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { WikiPage, WikiPageSummary } from "../../api/types";
import { WikiArea } from "./WikiArea";

afterEach(() => {
  vi.clearAllMocks();
});

function summary(overrides: Partial<WikiPageSummary> = {}): WikiPageSummary {
  return {
    page_id: "p1",
    title: "Impérios Antigos",
    topic: "História",
    path: "wiki/pages/p1.md",
    ...overrides,
  };
}

function page(overrides: Partial<WikiPage> = {}): WikiPage {
  return {
    id: "p1",
    title: "Impérios Antigos",
    topic: "História",
    content: "# Impérios Antigos\n\nConteúdo curado sobre impérios.",
    related_page_ids: [],
    related: [],
    source_document_ids: ["d1"],
    ...overrides,
  };
}

// --------------------------------------------------------------------------- //
// R8.1 — o índice lista as páginas por título e tópico
// --------------------------------------------------------------------------- //
describe("WikiArea — índice (R8.1)", () => {
  it("lista cada página exibindo título e tópico", async () => {
    render(
      <WikiArea
        listWikiPages={vi.fn().mockResolvedValue([
          summary({ page_id: "p1", title: "Impérios Antigos", topic: "História" }),
          summary({ page_id: "p2", title: "Rotas de Comércio", topic: "Economia" }),
        ])}
        getWikiPage={vi.fn()}
      />,
    );

    const items = await screen.findAllByTestId("wiki-index-item");
    expect(items).toHaveLength(2);

    expect(screen.getByText("Impérios Antigos")).toBeInTheDocument();
    expect(screen.getByText("História")).toBeInTheDocument();
    expect(screen.getByText("Rotas de Comércio")).toBeInTheDocument();
    expect(screen.getByText("Economia")).toBeInTheDocument();
  });
});

// --------------------------------------------------------------------------- //
// R8.2 — selecionar uma página abre o detalhe e exibe o conteúdo curado
// --------------------------------------------------------------------------- //
describe("WikiArea — abertura de página (R8.2)", () => {
  it("ao selecionar uma página, carrega e exibe o seu conteúdo", async () => {
    const user = userEvent.setup();
    const getPage = vi.fn().mockResolvedValue(
      page({
        id: "p1",
        title: "Impérios Antigos",
        content: "Roma dominou o Mediterrâneo por séculos.",
      }),
    );

    render(
      <WikiArea
        listWikiPages={vi.fn().mockResolvedValue([summary({ page_id: "p1" })])}
        getWikiPage={getPage}
      />,
    );

    await user.click(await screen.findByTestId("wiki-index-item"));

    const content = await screen.findByTestId("wiki-page-content");
    expect(content).toHaveTextContent("Roma dominou o Mediterrâneo por séculos.");
    expect(getPage).toHaveBeenCalledWith("p1");
  });
});

// --------------------------------------------------------------------------- //
// R8.3 / R8.4 — relacionados navegáveis abrem a página-alvo e seus próprios
// --------------------------------------------------------------------------- //
describe("WikiArea — relacionados navegáveis (R8.3, R8.4)", () => {
  it("exibe relacionados como chips e navega para a página-alvo ao clicar", async () => {
    const user = userEvent.setup();

    const pageP1 = page({
      id: "p1",
      title: "Impérios Antigos",
      content: "Conteúdo de Impérios.",
      related_page_ids: ["p2"],
      related: [{ page_id: "p2", title: "Rotas de Comércio", topic: "Economia" }],
    });
    const pageP2 = page({
      id: "p2",
      title: "Rotas de Comércio",
      topic: "Economia",
      content: "Conteúdo de Rotas de Comércio.",
      related_page_ids: ["p3"],
      related: [{ page_id: "p3", title: "Moedas Antigas", topic: "Economia" }],
    });

    const getPage = vi
      .fn()
      .mockImplementation((id: string) =>
        Promise.resolve(id === "p2" ? pageP2 : pageP1),
      );

    render(
      <WikiArea
        listWikiPages={vi.fn().mockResolvedValue([
          summary({ page_id: "p1", title: "Impérios Antigos" }),
          summary({ page_id: "p2", title: "Rotas de Comércio", topic: "Economia" }),
        ])}
        getWikiPage={getPage}
      />,
    );

    // Abre p1 pelo índice (primeiro item).
    const indexItems = await screen.findAllByTestId("wiki-index-item");
    await user.click(indexItems[0]);

    // O conteúdo de p1 e seu relacionado (p2) aparecem.
    expect(
      await screen.findByText("Conteúdo de Impérios."),
    ).toBeInTheDocument();
    const related = await screen.findByTestId("wiki-related");
    const chip = within(related).getByTestId("wiki-related-chip");
    expect(chip).toHaveTextContent("Rotas de Comércio");

    // Clica no relacionado: abre p2 e mostra seu próprio conteúdo + relacionados.
    await user.click(chip);

    expect(
      await screen.findByText("Conteúdo de Rotas de Comércio."),
    ).toBeInTheDocument();
    // Os relacionados agora são os de p2 (Moedas Antigas).
    const relatedP2 = await screen.findByTestId("wiki-related");
    expect(within(relatedP2).getByText("Moedas Antigas")).toBeInTheDocument();

    expect(getPage).toHaveBeenCalledWith("p1");
    expect(getPage).toHaveBeenCalledWith("p2");
  });

  it("não exibe a seção de relacionados quando a página não tem cross-links", async () => {
    const user = userEvent.setup();
    render(
      <WikiArea
        listWikiPages={vi.fn().mockResolvedValue([summary({ page_id: "p1" })])}
        getWikiPage={vi.fn().mockResolvedValue(page({ related: [] }))}
      />,
    );

    await user.click(await screen.findByTestId("wiki-index-item"));
    await screen.findByTestId("wiki-page-content");
    expect(screen.queryByTestId("wiki-related")).not.toBeInTheDocument();
  });
});

// --------------------------------------------------------------------------- //
// R8.5 — estado de wiki vazia
// --------------------------------------------------------------------------- //
describe("WikiArea — wiki vazia (R8.5)", () => {
  it("exibe o estado de wiki vazia quando não há páginas", async () => {
    render(
      <WikiArea
        listWikiPages={vi.fn().mockResolvedValue([])}
        getWikiPage={vi.fn()}
      />,
    );

    expect(await screen.findByTestId("wiki-empty")).toBeInTheDocument();
    // Nenhum item de índice é renderizado.
    expect(screen.queryByTestId("wiki-index-item")).not.toBeInTheDocument();
  });
});

// --------------------------------------------------------------------------- //
// R8.6 — área somente leitura (sem edição de relações)
// --------------------------------------------------------------------------- //
describe("WikiArea — somente leitura (R8.6)", () => {
  it("não oferece nenhum controle de edição/adição/remoção de relações", async () => {
    const user = userEvent.setup();
    render(
      <WikiArea
        listWikiPages={vi.fn().mockResolvedValue([summary({ page_id: "p1" })])}
        getWikiPage={vi.fn().mockResolvedValue(
          page({
            related: [{ page_id: "p2", title: "Rotas de Comércio", topic: "Economia" }],
          }),
        )}
      />,
    );

    await user.click(await screen.findByTestId("wiki-index-item"));
    await screen.findByTestId("wiki-related");

    // Nenhum botão de edição/remoção de relacionamento é exposto.
    expect(
      screen.queryByRole("button", { name: /editar|adicionar|remover/i }),
    ).not.toBeInTheDocument();
  });
});
