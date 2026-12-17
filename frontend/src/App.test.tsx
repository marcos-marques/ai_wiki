import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { App } from "./App";

// Teste de fumaça do scaffold: o App renderiza o layout base e alterna entre
// as duas áreas via a navegação em pills.
describe("App (scaffold)", () => {
  it("renderiza o título e as duas áreas na navegação", () => {
    render(<App />);
    expect(screen.getByRole("heading", { name: "IA Wiki" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Documentos" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Chat" })).toBeInTheDocument();
  });

  it("inicia na área de documentos", () => {
    render(<App />);
    expect(
      screen.getByRole("heading", { name: "Gerenciamento de documentos" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Documentos" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("alterna para a área de chat ao clicar na pill", async () => {
    const user = userEvent.setup();
    render(<App />);

    await user.click(screen.getByRole("button", { name: "Chat" }));

    expect(screen.getByRole("heading", { name: "Chat" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Chat" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });
});
