/*
 * Constantes da área de documentos (task 14.2).
 *
 * Estes valores são apenas para orientação VISUAL na UI (ex.: aviso de faixa
 * de lote). A validação dura (formato, nome, tamanho e limite 1..20) é
 * autoritativa no backend (Servico_Upload); a UI exibe a mensagem retornada
 * pela API quando o lote é recusado (R1.2, R1.3, R6.1).
 */

/** Limite visual de arquivos por envio (espelha MAX_FILES_PER_BATCH do backend). */
export const MAX_FILES_PER_BATCH = 20;

/** Intervalo do polling de status, em milissegundos (R2.4, R2.5). */
export const POLL_INTERVAL_MS = 2000;
