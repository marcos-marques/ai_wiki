/// <reference types="vitest" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Vite + React + TypeScript config for the IA Wiki SPA.
// Vitest is configured inline (jsdom + Testing Library setup) so tasks
// 14.4 / 15.3 can write UI tests without extra wiring.
export default defineConfig({
  plugins: [react()],
  server: {
    // Durante o desenvolvimento, encaminha as chamadas da API para o backend
    // FastAPI (default local). Em produção, VITE_API_BASE_URL controla a base.
    proxy: {
      "/documents": "http://localhost:8000",
      "/chat": "http://localhost:8000",
      "/wiki": "http://localhost:8000",
    },
  },
  test: {
    globals: true,
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    css: true,
  },
});
