/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Base URL da API REST do backend (default "/"). */
  readonly VITE_API_BASE_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
