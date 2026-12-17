import { useState } from "react";
import "./App.css";
import { DocumentsArea } from "./features/documents";
import ChatView from "./features/chat/ChatView";
import { WikiArea } from "./features/wiki";

/**
 * Esqueleto da SPA (task 14.1).
 *
 * Estabelece o layout base da Interface_Web: um card branco arredondado sobre
 * o canvas cinza-claro, com navegação em pills entre as áreas do produto —
 * "Documentos", "Chat" e "Wiki". O conteúdo detalhado de cada área é
 * implementado nas tarefas seguintes:
 *   - 14.2 / 14.3 / 14.4 → gerenciamento de documentos
 *   - 15.1 / 15.2 / 15.3 → interface de chat
 *   - 21.1 / 21.2 / 21.3 → navegação da wiki
 *
 * A área de Documentos monta o DocumentsArea (14.2+), a de Chat monta o
 * ChatView (15.1) e a de Wiki monta o WikiArea (21.1). As pills, o card e os
 * botões consomem os tokens de tema (theme.css) para preservar a fundação
 * visual.
 */

type Area = "documents" | "chat" | "wiki";

const AREAS: ReadonlyArray<{ id: Area; label: string }> = [
  { id: "documents", label: "Documentos" },
  { id: "chat", label: "Chat" },
  { id: "wiki", label: "Wiki" },
];

export function App() {
  const [area, setArea] = useState<Area>("documents");

  return (
    <div className="app-canvas">
      <div className="app-card" role="application" aria-label="IA Wiki">
        <header className="app-header">
          <h1 className="app-title">IA Wiki</h1>
          <p className="app-subtitle">
            Base de conhecimento compilada por IA a partir dos seus documentos.
          </p>
        </header>

        <nav className="pill-nav" aria-label="Áreas">
          {AREAS.map(({ id, label }) => (
            <button
              key={id}
              type="button"
              className={`pill${area === id ? " pill--active" : ""}`}
              aria-pressed={area === id}
              onClick={() => setArea(id)}
            >
              {label}
            </button>
          ))}
        </nav>

        <main className="app-content">
          {area === "documents" ? (
            <DocumentsArea />
          ) : area === "chat" ? (
            <ChatView />
          ) : (
            <WikiArea />
          )}
        </main>
      </div>
    </div>
  );
}

export default App;
