# IA Wiki — documentação técnica e manual de uso

> Este é o documento técnico do projeto. Para a visão geral (problema, valor e decisões), veja o [README principal](../README.md).

Aplicação web híbrida de base de conhecimento: um núcleo **"LLM Wiki"** (páginas Markdown curadas por IA, com índice e cross-links) apoiado por um **fallback RAG vetorial** (busca por similaridade sobre os trechos das fontes brutas). Você envia documentos (PDF, DOCX, TXT, Markdown, CSV), a IA compila o conhecimento em páginas de wiki e você conversa com essa base por um chat fundamentado, que cita as fontes efetivamente usadas.

- **Backend:** Python 3.11+ / FastAPI (API REST, ingestão em background).
- **Frontend:** SPA React + TypeScript (Vite).
- **Armazenamento:** arquivos brutos + wiki em Markdown no disco, metadados em SQLite, vetores no ChromaDB.

## Arquitetura em resumo

- **Núcleo (LLM Wiki):** na ingestão, a LLM compila/atualiza páginas curadas em `storage/wiki/` (com `index.md` e `log.md`). É a via primária de resposta.
- **Fallback (RAG):** os trechos das fontes brutas são vetorizados (ChromaDB) e consultados apenas quando as páginas de wiki não bastam para responder.
- **Rastreabilidade:** toda resposta do chat cita a origem — página de wiki (`wiki_page`) quando vem do núcleo, ou documento (`chunk`) quando vem do fallback.

## Estrutura do repositório

```
app/                 # backend FastAPI
├── main.py          # entrypoint (create_app + lifespan)
├── config.py        # layout de armazenamento local e caminhos
├── models/          # modelos de domínio e persistência (SQLAlchemy/SQLite)
├── providers/       # LlmProvider / EmbeddingProvider plugáveis
├── stores/          # FileStore, WikiStore, VectorStore (ChromaDB)
├── services/        # Servico_Upload, Servico_Ingestao, Servico_Chat
├── api/             # rotas REST (documents, chat, wiki)
└── logging.py       # logger central de erros tratáveis
frontend/            # SPA React + TypeScript (Vite) — ver frontend/README.md
tests/               # pytest + Hypothesis (testes do backend)
storage/             # criado em tempo de execução
├── raw/             # fontes brutas imutáveis
├── vector/          # índice vetorial (ChromaDB) do fallback
└── wiki/
    ├── index.md     # índice global das páginas
    ├── log.md       # log de operações append-only
    └── pages/       # páginas de conhecimento curadas
```

## Pré-requisitos

- **Python 3.11+**
- **Node.js 18+** (testado com Node 22) e **npm 10+** — para o frontend

## Como executar

A aplicação tem duas partes que rodam juntas: o **backend** (API, porta `8000`) e o **frontend** (SPA, porta `5173` em desenvolvimento). Abra **dois terminais** — um para cada parte.

### 1. Backend (API) — terminal 1

```bash
# na raiz do projeto
python -m venv .venv

# ative o ambiente virtual
# Windows (PowerShell/CMD):
.venv\Scripts\activate
# Linux/macOS:
source .venv/bin/activate

# instale as dependências (runtime + dev)
pip install -r requirements-dev.txt

# (opcional, recomendado) crie seu arquivo de configuração local
# Linux/macOS:
cp .env.example .env
# Windows (CMD):
copy .env.example .env

# suba o servidor de desenvolvimento (recarrega ao salvar)
uvicorn app.main:app --reload
```

O backend **carrega o arquivo `.env` da raiz automaticamente no startup** — você **não precisa exportar variáveis de ambiente** na linha de comando. Basta copiar `.env.example` para `.env` e editar. Sem `.env` (e sem variáveis no ambiente), o app sobe normalmente usando os **provedores fake** (funciona out-of-the-box). Detalhes na seção [Provedores de IA](#provedores-de-ia-llm-e-embeddings).

O backend fica disponível em **http://localhost:8000**. Verifique com `http://localhost:8000/health` (deve responder `{"status": "ok"}`). A documentação interativa da API fica em **http://localhost:8000/docs** (Swagger).

O diretório `storage/` é criado automaticamente na primeira execução.

### 2. Frontend (SPA) — terminal 2

```bash
cd frontend
npm install
npm run dev
```

O Vite imprime a URL local no terminal — por padrão **http://localhost:5173**. **Acesse essa URL no navegador para usar a plataforma.** Em desenvolvimento, o Vite faz proxy das chamadas `/documents`, `/chat` e `/wiki` para o backend em `http://localhost:8000` (configurado em `frontend/vite.config.ts`), então não é preciso configurar CORS nem a URL da API para o fluxo local.

> **A ordem importa:** inicie o backend antes de usar a interface, senão as chamadas da API falharão. Se o backend estiver em outra origem, defina `VITE_API_BASE_URL` (veja [frontend/README.md](../frontend/README.md)).

## Passo a passo de uso

1. **Abra a interface** em http://localhost:5173 (com o backend rodando).
2. **Envie documentos** — na aba **Documentos**, arraste e solte arquivos na área de upload ou clique em *Selecionar arquivos* (seleção múltipla). São aceitos **PDF, DOCX, TXT, Markdown e CSV**, de 1 a 20 arquivos por envio, até 50 MB cada. Ao confirmar, cada arquivo aparece com o resultado do envio (aceito ou rejeitado, com o motivo).
3. **Acompanhe a indexação** — na lista de documentos, cada item mostra nome, tipo, tamanho, data e um **status**: *em processamento* → *indexado* (ou *falha no processamento*). A lista se atualiza sozinha (polling) enquanto houver algo em processamento. A ingestão de cada documento tem um limite de 60s; em caso de falha, o documento fica com status de falha e pode ser reprocessado.
4. **Gerencie documentos** — documentos em *falha* exibem o botão **Reprocessar**. Qualquer documento pode ser **Removido** (com diálogo de confirmação); a remoção apaga a fonte bruta e o conhecimento derivado dela (páginas de fonte única e trechos no fallback), preservando o conteúdo de outros documentos.
5. **Converse com a base** — vá para a aba **Chat**, digite uma pergunta e envie. Enquanto a resposta é gerada, aparece um indicador de "processando". A resposta é exibida no histórico com as **referências de origem** (chips que distinguem *página de wiki* de *documento*). Se a base ainda estiver vazia, o chat orienta a enviar arquivos primeiro; se não houver informação suficiente, ele avisa em vez de inventar uma resposta.
6. **Nova sessão** — o botão **Nova sessão** limpa o histórico exibido e começa uma conversa nova. O histórico considerado em cada resposta é a janela das 50 mensagens mais recentes.

## Endpoints da API REST

| Método | Rota | Descrição |
| --- | --- | --- |
| POST | /documents | Upload em lote (multipart, campo `files`, 1..20 arquivos) |
| GET | /documents | Lista documentos com metadados e status |
| GET | /documents/{id}/status | Status individual (usado no polling) |
| DELETE | /documents/{id} | Remove o documento e o conteúdo derivado |
| POST | /documents/{id}/reprocess | Reprocessa um documento em falha |
| POST | /chat/sessions | Cria uma nova sessão de chat |
| POST | /chat/sessions/{id}/messages | Envia pergunta e obtém a resposta híbrida |
| GET | /chat/sessions/{id}/messages | Recupera o histórico da sessão |
| GET | /wiki/pages | Lista as páginas de wiki compiladas |
| GET | /wiki/pages/{id} | Recupera uma página de wiki |
| POST | /wiki/lint | Verifica/repara a integridade da wiki |

Explore todos com exemplos em **http://localhost:8000/docs**.

## Provedores de IA (LLM e embeddings)

A LLM e o modelo de embeddings são acessados por provedores plugáveis (`app/providers/`). A seleção é feita por **variáveis de ambiente**, de forma independente para o LLM e para os embeddings.

O jeito **recomendado e mais prático** de definir essas variáveis é o arquivo **`.env` na raiz do projeto**, que o backend carrega automaticamente no startup (veja abaixo). Você também pode exportá-las manualmente no shell — as duas formas coexistem.

Por padrão (sem nenhuma variável definida), o projeto usa provedores **fake determinísticos**: são ótimos para testes e uso local porque a mesma entrada sempre produz a mesma saída, mas geram respostas **sintéticas** — **não é IA real**. Para usar modelos de verdade, configure OpenAI e/ou Anthropic (Claude) como abaixo.

> A Anthropic (Claude) **não oferece API de embeddings**. Por isso não existe provedor de embeddings `anthropic`: ao usar Claude para o LLM, os embeddings continuam vindo do provedor de embeddings configurado (`openai`) ou do fake.

### Instalar os SDKs opcionais

Os SDKs `openai` e `anthropic` são **dependências opcionais** (não são instaladas por padrão). Instale-os com:

```bash
pip install -e ".[llm]"
# ou, diretamente:
pip install openai anthropic
```

### Variáveis de ambiente

| Variável | Valores | Default | Descrição |
| --- | --- | --- | --- |
| `AI_WIKI_LLM_PROVIDER` | `fake`, `openai`, `anthropic` | `fake` | Seleciona o provedor do LLM (compilação de conhecimento e chat). |
| `AI_WIKI_LLM_MODEL` | string | por provedor | Modelo do LLM. Default: OpenAI `gpt-4o-mini`, Anthropic `claude-3-5-sonnet-latest`. |
| `AI_WIKI_LLM_MAX_TOKENS` | inteiro | (SDK) | Limite de tokens da resposta (opcional). |
| `AI_WIKI_LLM_TEMPERATURE` | número | `0.2` | Temperatura de amostragem (opcional). |
| `AI_WIKI_EMBEDDING_PROVIDER` | `fake`, `openai` | `fake` | Seleciona o provedor de embeddings. |
| `AI_WIKI_EMBEDDING_MODEL` | string | `text-embedding-3-small` | Modelo de embeddings (OpenAI). |
| `OPENAI_API_KEY` | string | — | Chave da OpenAI (LLM e/ou embeddings). |
| `OPENAI_BASE_URL` | URL | — | Endpoint compatível com OpenAI (opcional). |
| `ANTHROPIC_API_KEY` | string | — | Chave da Anthropic (Claude). |

Comportamento de erro: se `AI_WIKI_LLM_PROVIDER`/`AI_WIKI_EMBEDDING_PROVIDER` pedir um provedor real (`openai`/`anthropic`) mas o **SDK não estiver instalado** ou a **chave estiver ausente**, o startup falha com uma mensagem clara em português (dizendo o que instalar/definir). Isso é intencional: se você pediu explicitamente um provedor real, é melhor falhar de forma clara do que responder com o fake. Se a variável **não** estiver definida, o default `fake` é o caminho normal e o startup não quebra.

### Exemplos

**(a) OpenAI para LLM + embeddings**

Linux/macOS:

```bash
export AI_WIKI_LLM_PROVIDER=openai
export AI_WIKI_EMBEDDING_PROVIDER=openai
export OPENAI_API_KEY="sk-..."
# opcionais:
export AI_WIKI_LLM_MODEL=gpt-4o-mini
export AI_WIKI_EMBEDDING_MODEL=text-embedding-3-small
```

Windows (PowerShell):

```powershell
$env:AI_WIKI_LLM_PROVIDER = "openai"
$env:AI_WIKI_EMBEDDING_PROVIDER = "openai"
$env:OPENAI_API_KEY = "sk-..."
```

Windows (cmd):

```bat
set AI_WIKI_LLM_PROVIDER=openai
set AI_WIKI_EMBEDDING_PROVIDER=openai
set OPENAI_API_KEY=sk-...
```

**(b) Claude para LLM + OpenAI para embeddings**

Como o Claude não tem embeddings, o LLM usa Anthropic e os embeddings usam OpenAI:

```bash
export AI_WIKI_LLM_PROVIDER=anthropic
export ANTHROPIC_API_KEY="sk-ant-..."
export AI_WIKI_EMBEDDING_PROVIDER=openai
export OPENAI_API_KEY="sk-..."
# opcional:
export AI_WIKI_LLM_MODEL=claude-3-5-sonnet-latest
```

### Arquivo `.env` (recomendado)

O backend agora **carrega o `.env` da raiz automaticamente no startup** (via `python-dotenv`, em `app/env.py`, chamado no entrypoint `app/main.py`). Não é preciso exportar nada na linha de comando nem carregar o arquivo você mesmo.

Fluxo recomendado:

```bash
# na raiz do projeto
cp .env.example .env        # Linux/macOS
# copy .env.example .env    # Windows (CMD)
# edite o .env com sua seleção de provedor e chaves
```

Pontos importantes:

- **Precedência (`override=False`):** variáveis **já definidas no ambiente do processo têm precedência** e **não são sobrescritas** pelo `.env`. Assim, em produção/CI você define as variáveis pelo orquestrador/secrets e o `.env` fica só para o desenvolvimento local.
- **Ausência não quebra:** se o `.env` não existir, o startup **não falha** — o app segue com os defaults. Sem `.env` e sem variáveis, ele usa os provedores **fake** (funciona out-of-the-box).
- **Segredos fora do Git:** o `.env` **não é versionado** (está no `.gitignore`). O template versionado é o **`.env.example`** — copie-o para `.env` e preencha suas chaves.

Exportar variáveis manualmente no shell (seção "Exemplos" acima) continua funcionando como **alternativa**, mas o `.env` é o caminho recomendado e mais prático.

### Onde trocar/editar programaticamente

- `app/providers/factory.py` — funções puras `build_llm_provider(env=...)` e `build_embedding_provider(env=...)` que leem as variáveis, validam SDK/chave e constroem o provedor. É o ponto para ajustar nomes de variáveis, defaults e mensagens.
- `app/composition.py` — o **SWAP POINT**: chama a factory ao compor as dependências de produção.
- Provedores reais: `app/providers/openai_provider.py` e `app/providers/anthropic_provider.py`.

## Testes

Backend (na raiz, com o `.venv` ativo):

```bash
pytest
```

Os testes baseados em propriedades usam [Hypothesis](https://hypothesis.readthedocs.io/) com no mínimo 100 iterações por propriedade (perfil `ai-wiki` registrado em `tests/conftest.py`).

Frontend (na pasta `frontend/`):

```bash
npm test          # testes de UI (Vitest)
npm run build     # checagem de tipos (tsc) + build de produção
```

## Build de produção do frontend

```bash
cd frontend
npm run build     # gera os artefatos estáticos em frontend/dist/
npm run preview   # serve o build localmente para conferência
```

Ao servir o build em produção, aponte `VITE_API_BASE_URL` para a origem onde a API estará disponível (detalhes em [frontend/README.md](../frontend/README.md)).

## Documentação adicional

- [README principal](../README.md) — visão geral do projeto, problema e valor.
- [frontend/README.md](../frontend/README.md) — detalhes da SPA (scripts, cliente da API, tema visual).
- [docs/spec.md](spec.md) — escopo da etapa atual.
- [.kiro/specs/ai-wiki/](../.kiro/specs/ai-wiki/) — requisitos, design (incluindo o design system) e o plano de tarefas do projeto.
