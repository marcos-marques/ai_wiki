/*
 * Utilitários de formatação da área de Chat (task 22.1).
 *
 * Convertem a data ISO-8601 de uma Sessao_de_Chat (updated_at) em texto curto
 * apresentável na barra lateral de conversas (R5.6). Mantidos puros e sem
 * dependências de React para facilitar o teste.
 */

/**
 * Formata uma data ISO-8601 em data/hora local curta (pt-BR).
 * Retorna o valor original quando a data não é parseável, para nunca esconder
 * dado do usuário.
 */
export function formatSessionDate(iso: string): string {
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
