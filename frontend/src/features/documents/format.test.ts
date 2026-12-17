/*
 * Testes unitários dos utilitários de formatação da listagem (task 14.2).
 */

import { describe, expect, it } from "vitest";
import { formatFileSize, formatUploadedAt } from "./format";

describe("formatFileSize", () => {
  it("formata bytes abaixo de 1 KB sem decimal", () => {
    expect(formatFileSize(0)).toBe("0 B");
    expect(formatFileSize(512)).toBe("512 B");
  });

  it("formata KB e MB com uma casa decimal", () => {
    expect(formatFileSize(2048)).toBe("2.0 KB");
    expect(formatFileSize(1024 * 1024)).toBe("1.0 MB");
    expect(formatFileSize(1536 * 1024)).toBe("1.5 MB");
  });

  it("retorna marcador para valores inválidos", () => {
    expect(formatFileSize(-1)).toBe("—");
    expect(formatFileSize(Number.NaN)).toBe("—");
  });
});

describe("formatUploadedAt", () => {
  it("formata uma data ISO válida", () => {
    // Não fixamos a string exata (depende do fuso da máquina); apenas garante
    // que produziu algo diferente do ISO cru e contém o ano.
    const out = formatUploadedAt("2024-05-10T14:30:00Z");
    expect(out).not.toBe("2024-05-10T14:30:00Z");
    expect(out).toContain("2024");
  });

  it("retorna o valor original quando a data é inválida", () => {
    expect(formatUploadedAt("not-a-date")).toBe("not-a-date");
  });
});
