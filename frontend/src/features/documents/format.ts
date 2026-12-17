/*
 * Utilitários de formatação para a área de documentos (task 14.2).
 *
 * Convertem os campos brutos de DocumentListItem em texto apresentável na
 * listagem (R4.1): tamanho legível por humanos e data de envio localizada.
 * Mantidos puros e sem dependências de React para facilitar o teste.
 */

/**
 * Formata um tamanho em bytes em uma string legível (B, KB, MB, GB).
 * Usa base 1024 e uma casa decimal para KB+; bytes ficam sem decimal.
 */
export function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) {
    return "—";
  }
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  const units = ["KB", "MB", "GB", "TB"];
  let value = bytes / 1024;
  let unitIndex = 0;
  while (value >= 1024 && unitIndex < units.length - 1) {
    value /= 1024;
    unitIndex += 1;
  }
  return `${value.toFixed(1)} ${units[unitIndex]}`;
}

/**
 * Formata uma data ISO-8601 (uploaded_at) em data/hora local curta.
 * Retorna o valor original se a data não for parseável, para nunca esconder
 * dado do usuário.
 */
export function formatUploadedAt(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return date.toLocaleString("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}
