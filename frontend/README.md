# IA Wiki — Interface_Web (SPA React)

SPA da IA Wiki construída com **Vite + React + TypeScript**. Esta tarefa (14.1)
estabelece o scaffold, o tema visual global (design system) e o cliente tipado
da API REST. As telas de gerenciamento de documentos e de chat são
implementadas nas tarefas 14.2/14.3/14.4 e 15.1/15.2/15.3.

## Requisitos

- Node.js 18+ (testado com Node 22)
- npm 10+

## Instalação e scripts

```bash
cd frontend
npm install

npm run dev     # servidor de desenvolvimento (Vite)
npm run build   # checagem de tipos (tsc) + build de produção
npm test        # testes (Vitest, uma passada)
```

## Configuração da API

O cliente da API usa uma base URL configurável pela variável de ambiente
`VITE_API_BASE_URL` (default `/`). Crie um arquivo `.env` a partir do exemplo:

```bash
# .env
VITE_API_BASE_URL=/
```

- Em **desenvolvimento**, o proxy do Vite (`vite.config.ts`) encaminha
  `/documents`, `/chat` e `/wiki` para o backend FastAPI em
  `http://localhost:8000`.
- Em **produção**, defina `VITE_API_BASE_URL` para a origem da API se ela for
  servida em outro host.

## Estrutura

```
frontend/
├── index.html
├── package.json
├── tsconfig.json
├── vite.config.ts            # Vite + config inline do Vitest (jsdom)
└── src/
    ├── main.tsx              # bootstrap React
    ├── App.tsx               # layout base: canvas + card + navegação em pills
    ├── App.css               # layout consumindo os tokens de tema
    ├── App.test.tsx          # smoke test da UI
    ├── styles/
    │   └── theme.css         # tokens NORMATIVOS do design system (:root)
    ├── api/
    │   ├── client.ts         # funções tipadas por endpoint (fetch)
    │   ├── types.ts          # tipos espelhando os response models do backend
    │   └── client.test.ts    # smoke test: URLs/métodos corretos (fetch mockado)
    └── test/
        └── setup.ts          # setup do Vitest (jest-dom + cleanup)
```

## Cliente da API REST

`src/api/client.ts` expõe uma função tipada por endpoint do backend:

| Função | Endpoint |
|---|---|
| `uploadDocuments(files)` | `POST /documents` (multipart, campo `files`) |
| `listDocuments()` | `GET /documents` |
| `getDocumentStatus(id)` | `GET /documents/{id}/status` |
| `deleteDocument(id)` | `DELETE /documents/{id}` |
| `reprocessDocument(id)` | `POST /documents/{id}/reprocess` |
| `createChatSession()` | `POST /chat/sessions` |
| `sendMessage(sessionId, question)` | `POST /chat/sessions/{id}/messages` |
| `getChatHistory(sessionId)` | `GET /chat/sessions/{id}/messages` |
| `listWikiPages()` | `GET /wiki/pages` |
| `getWikiPage(id)` | `GET /wiki/pages/{id}` |
| `lintWiki()` | `POST /wiki/lint` |

Os tipos em `src/api/types.ts` espelham os modelos de resposta do backend
(`app/api/*.py`). Erros HTTP viram `ApiError`, carregando o texto amigável do
campo `detail` para exibição direta ao usuário (R6.x).

## Design system

`src/styles/theme.css` define os tokens **normativos** (cores, formas, sombra,
espaçamento e tipografia) da seção "Padrão visual (design system)" do
`design.md`. As próximas tarefas de front-end DEVEM consumir essas CSS
variables em vez de valores fixos.
