// Setup global do Vitest para testes de UI (14.4 / 15.3).
// Adiciona os matchers do jest-dom (ex.: toBeInTheDocument) e limpa o DOM
// entre os testes.
import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

afterEach(() => {
  cleanup();
});
