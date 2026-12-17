/*
 * Área de gerenciamento de documentos (task 14.2 + 14.3).
 *
 * Orquestra o upload e a listagem de documentos, e mantém o status atualizado
 * por POLLING enquanto houver ao menos um documento "em processamento"
 * (R2.4, R2.5). Responsabilidades:
 *
 *   - Carregar a lista via listDocuments() na montagem e após cada upload.
 *   - Enviar arquivos via uploadDocuments() (delegado ao DocumentUpload).
 *   - Iniciar um setInterval (~POLL_INTERVAL_MS) que rebusca a lista sempre que
 *     algum documento estiver "em processamento"; parar o polling quando não
 *     houver mais nenhum, e limpar o intervalo no unmount.
 *
 * Task 14.3 (remoção e reprocessamento):
 *   - Injeta deleteDocument / reprocessDocument (com fallback ao client real,
 *     igual ao que já é feito com listDocuments / uploadDocuments).
 *   - Fornece um renderActions ao DocumentList que monta o DocumentActions por
 *     linha (botão "Remover" com confirmação e "Reprocessar" só em falha).
 *   - Ao concluir remoção/reprocessamento, chama refresh() para atualizar a
 *     lista (R4.4); o reprocessamento reativa o polling (o documento volta a
 *     "em processamento").
 *   - Erros dessas ações são exibidos como mensagem, sem quebrar a lista.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import "./documents.css";
import {
  deleteDocument as defaultDeleteDocument,
  listDocuments as defaultListDocuments,
  reprocessDocument as defaultReprocessDocument,
  uploadDocuments as defaultUploadDocuments,
} from "../../api/client";
import type {
  DocumentListItem,
  DocumentStatusResponse,
  UploadResultItem,
} from "../../api/types";
import { POLL_INTERVAL_MS } from "./constants";
import { DocumentActions } from "./DocumentActions";
import { DocumentList } from "./DocumentList";
import { DocumentUpload } from "./DocumentUpload";

export interface DocumentsAreaProps {
  /** Injetáveis para teste; por padrão usam o client real da API. */
  listDocuments?: () => Promise<DocumentListItem[]>;
  uploadDocuments?: (files: File[]) => Promise<{ results: UploadResultItem[] }>;
  /** Remove um documento (default: client.deleteDocument). */
  deleteDocument?: (documentId: string) => Promise<void>;
  /** Reprocessa um documento em falha (default: client.reprocessDocument). */
  reprocessDocument?: (
    documentId: string,
  ) => Promise<DocumentStatusResponse | void>;
  /** Intervalo do polling (ms); exposto para acelerar os testes. */
  pollIntervalMs?: number;
}

function hasProcessing(docs: DocumentListItem[]): boolean {
  return docs.some((doc) => doc.status === "em processamento");
}

export function DocumentsArea({
  listDocuments = defaultListDocuments,
  uploadDocuments = defaultUploadDocuments,
  deleteDocument = defaultDeleteDocument,
  reprocessDocument = defaultReprocessDocument,
  pollIntervalMs = POLL_INTERVAL_MS,
}: DocumentsAreaProps = {}) {
  const [documents, setDocuments] = useState<DocumentListItem[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  // Erro específico das ações de linha (remover/reprocessar), separado da carga.
  const [actionError, setActionError] = useState<string | null>(null);

  // Guarda o id do intervalo ativo para permitir limpeza no unmount / parada.
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  // Evita que atualizações de estado ocorram após o unmount.
  const mountedRef = useRef(true);

  const refresh = useCallback(async () => {
    try {
      const docs = await listDocuments();
      if (mountedRef.current) {
        setDocuments(docs);
        setLoadError(null);
      }
    } catch (err) {
      if (mountedRef.current) {
        setLoadError(
          err instanceof Error ? err.message : "Falha ao carregar documentos.",
        );
      }
    }
  }, [listDocuments]);

  // Carga inicial.
  useEffect(() => {
    mountedRef.current = true;
    void refresh();
    return () => {
      mountedRef.current = false;
    };
  }, [refresh]);

  // Polling: (re)inicia enquanto houver "em processamento"; para caso contrário.
  useEffect(() => {
    function clear() {
      if (timerRef.current !== null) {
        clearInterval(timerRef.current);
        timerRef.current = null;
      }
    }

    if (hasProcessing(documents)) {
      if (timerRef.current === null) {
        timerRef.current = setInterval(() => {
          void refresh();
        }, pollIntervalMs);
      }
    } else {
      clear();
    }

    return clear;
  }, [documents, pollIntervalMs, refresh]);

  const handleUpload = useCallback(
    async (files: File[]): Promise<UploadResultItem[]> => {
      const response = await uploadDocuments(files);
      return response.results;
    },
    [uploadDocuments],
  );

  // Remoção confirmada: chama deleteDocument e, em sucesso, atualiza a lista
  // (R4.4). Em falha, exibe a mensagem retornada sem quebrar a lista.
  const handleDelete = useCallback(
    async (doc: DocumentListItem) => {
      setActionError(null);
      try {
        await deleteDocument(doc.id);
        await refresh();
      } catch (err) {
        if (mountedRef.current) {
          setActionError(
            err instanceof Error ? err.message : "Falha ao remover o documento.",
          );
        }
      }
    },
    [deleteDocument, refresh],
  );

  // Reprocessamento (só para documentos em falha): reinicia a ingestão e
  // atualiza a lista. O documento volta a "em processamento", reativando o
  // polling da 14.2 (R4.5). Em falha, exibe a mensagem sem quebrar a lista.
  const handleReprocess = useCallback(
    async (doc: DocumentListItem) => {
      setActionError(null);
      try {
        await reprocessDocument(doc.id);
        await refresh();
      } catch (err) {
        if (mountedRef.current) {
          setActionError(
            err instanceof Error
              ? err.message
              : "Falha ao reprocessar o documento.",
          );
        }
      }
    },
    [reprocessDocument, refresh],
  );

  const renderActions = useCallback(
    (doc: DocumentListItem) => (
      <DocumentActions
        doc={doc}
        onDelete={handleDelete}
        onReprocess={handleReprocess}
      />
    ),
    [handleDelete, handleReprocess],
  );

  return (
    <section
      aria-label="Gerenciamento de documentos"
      className="documents-area"
    >
      <h2 className="card-title">Gerenciamento de documentos</h2>

      <DocumentUpload onUpload={handleUpload} onUploaded={() => void refresh()} />

      {loadError && (
        <p className="doc-upload__error" role="alert">
          {loadError}
        </p>
      )}

      {actionError && (
        <p className="doc-upload__error" role="alert">
          {actionError}
        </p>
      )}

      <DocumentList documents={documents} renderActions={renderActions} />
    </section>
  );
}

export default DocumentsArea;
