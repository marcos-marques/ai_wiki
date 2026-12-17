/*
 * Testes do chip de status (task 14.2, R4.1).
 * Verifica o mapeamento de cada DocumentStatus à sua classe de cor.
 */

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { StatusChip } from "./StatusChip";

describe("StatusChip", () => {
  it("mapeia 'indexado' para a variante de sucesso", () => {
    render(<StatusChip status="indexado" />);
    expect(screen.getByText("indexado")).toHaveClass("status-chip--success");
  });

  it("mapeia 'em processamento' para a variante de aviso", () => {
    render(<StatusChip status="em processamento" />);
    expect(screen.getByText("em processamento")).toHaveClass(
      "status-chip--warning",
    );
  });

  it("mapeia 'falha no processamento' para a variante de perigo", () => {
    render(<StatusChip status="falha no processamento" />);
    expect(screen.getByText("falha no processamento")).toHaveClass(
      "status-chip--danger",
    );
  });
});
