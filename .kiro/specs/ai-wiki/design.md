# Documento de Design — IA Wiki

## Overview

O **IA Wiki** é uma aplicação web que permite ao usuário construir uma base de conhecimento própria a partir do upload de arquivos (PDF, DOCX, TXT, Markdown, CSV) e, em seguida, conversar com esse conhecimento por meio de um chat fundamentado. O sistema adota uma arquitetura **híbrida de conhecimento**, seguindo a abordagem de "LLM Wiki" descrita nas referências do documento de requisitos ([Build your own AI-powered wiki](https://blog.devgenius.io/build-your-own-ai-powered-wiki-with-obsidian-karpathy-llm-wiki-ollama-beba1cbbd2bc), [Data Science Dojo — LLM Wiki Tutorial](https://datasciencedojo.com/blog/llm-wiki-tutorial/), [Nous Research — Research LLM Wiki](https://hermes-agent.nousresearch.com/docs/user-guide/skills/bundled/research/research-llm-wiki)) e inspirado na implementação de referência [Karpathy LLM Wiki](https://github.com/Astro-Han/karpathy-llm-wiki):

- **Núcleo (core) — LLM Wiki**: durante a ingestão, a LLM **compila e atualiza** páginas de conhecimento curadas em Markdown (diretório `wiki/`), em vez de apenas fragmentar e vetorizar texto bruto. O conhecimento é organizado como um conjunto de páginas por tópico, com um **índice global** (`index.md`), **cross-links** entre páginas e um **log de operações append-only** (`log.md`). Uma nova fonte pode criar uma página nova, atualizar uma ou mais páginas existentes, fortalecer cross-links ou registrar uma contradição em relação ao conhecimento já compilado. As fontes brutas ficam preservadas e imutáveis em `raw/`.
- **Apoio (fallback) — RAG**: a busca vetorial por similaridade (`Base_de_Conhecimento` / ChromaDB) permanece disponível como **camada de apoio**. Ela é acionada apenas quando a recuperação a partir das páginas de wiki não encontra conteúdo suficiente para responder. A base vetorial deixa de ser a via primária de recuperação e passa a ser um mecanismo de fallback sobre os chunks das fontes brutas.

### LLM Wiki vs. RAG puro

A diferença central entre a abordagem de LLM Wiki e o RAG puro está em **onde o conhecimento reside** e **quando a síntese acontece**:

| Aspecto | LLM Wiki (núcleo) | RAG puro (apoio) |
|---|---|---|
| Onde o conhecimento reside | Páginas Markdown curadas por tópico, com índice e cross-links | Fragmentos (chunks) brutos indexados por embedding |
| Quando a síntese ocorre | Na ingestão/manutenção: a LLM compila e reconcilia o conteúdo | No momento da consulta: os chunks são recuperados e sintetizados on-the-fly |
| Evolução do conhecimento | Cumulativa: cada nova fonte enriquece páginas, cross-links e o índice | Estática: cada chunk é independente e não se relaciona aos demais |
| Rastreabilidade | Citação da página de wiki (e das fontes que a originaram) | Citação do chunk/documento bruto |

Na prática, o núcleo de wiki concentra o esforço de raciocínio no momento da ingestão, deixando o conhecimento pré-digerido e interligado; o RAG de apoio garante cobertura quando um tópico ainda não foi compilado em página. *Conteúdo reformulado para conformidade com restrições de licenciamento.*

O sistema é organizado em torno das seguintes capacidades centrais, mapeadas diretamente aos requisitos:

| Capacidade | Componente principal | Requisitos atendidos |
|---|---|---|
| Upload de arquivos multiformato | `Servico_Upload` | R1, R4, R6 |
| Ingestão e compilação de conhecimento | `Servico_Ingestao` | R2 |
| Armazenamento de páginas de wiki | `Base_de_Conhecimento_Wiki` (WikiStore) | R2, R3 |
| Recuperação vetorial (fallback) | `Base_de_Conhecimento` | R2, R3 |
| Chat híbrido (wiki + fallback RAG) | `Servico_Chat` | R3, R5, R6 |
| Front-end | `Interface_Web` | R1, R2, R3, R4, R5, R6 |

### Objetivos de design

- **Isolamento de falhas por documento**: cada arquivo de uma operação de upload em lote é processado de forma independente; a falha de um não afeta os demais (R1.8, R1.9, R2.6, R2.8, R2.10).
- **Atomicidade da compilação de conhecimento**: nenhum documento fica parcialmente ingerido. Ou o documento chega ao status `indexado` com sua página(s) de wiki compilada(s), seu índice atualizado e todos os seus chunks de fallback, ou nenhuma edição de página de wiki e nenhum chunk seu permanece na base (R2.8, R2.10).
- **Respostas fundamentadas e rastreáveis**: toda resposta do chat cita suas fontes reais — páginas de wiki quando respondida pelo núcleo, ou chunks/documentos quando respondida pelo fallback — indicando a origem (R3.5, R5.5).
- **Fallback determinístico**: o RAG vetorial é acionado se e somente se a recuperação por páginas de wiki não produzir conteúdo suficiente para uma pergunta válida sobre uma base não vazia.
- **Integridade da wiki**: o índice (`index.md`) reflete todas as páginas e não há cross-links internos quebrados, garantido por uma operação de Lint com auto-correção.
- **Prazos rígidos**: ingestão com limite de 60s por documento (R2.1, R2.9) e chat com limite de 30s para a resposta e 60s para a requisição total (R3.4, R3.6, R6.3).

### Premissas técnicas

- Aplicação single-tenant/local (uma base de conhecimento por instância), consistente com o cenário "wiki pessoal" das referências. A modelagem permite extensão multi-usuário futura via chave `owner_id`, mas isso está fora do escopo dos requisitos atuais.
- A LLM e o modelo de embeddings são acessados por um provedor plugável (interface `LlmProvider` / `EmbeddingProvider`), permitindo tanto um provedor local (ex.: Ollama, como nas referências) quanto um provedor remoto.

## Architecture

### Stack proposta

A escolha da stack privilegia maturidade do ecossistema RAG, simplicidade operacional e afinidade com a abordagem "arquivos Markdown como base" da LLM Wiki:

- **Backend**: Python 3.11+ com **FastAPI** (endpoints REST, execução assíncrona, upload multipart nativo, tarefas em background).
- **Armazenamento de arquivos brutos**: sistema de arquivos local em diretório dedicado (`storage/raw/`), com caminho referenciado nos metadados. Fontes brutas são **imutáveis** após o armazenamento. Abstraído por uma interface `FileStore` para permitir troca por object storage (ex.: S3).
- **Armazenamento da wiki (núcleo)**: páginas Markdown curadas em `storage/wiki/`, contendo as páginas por tópico, o índice global `index.md` e o log de operações `log.md`. Abstraído por `WikiStore`. Por serem arquivos Markdown legíveis, o conhecimento compilado é auditável e portável (compatível com editores como Obsidian, como nas referências).
- **Base vetorial (fallback)**: **ChromaDB** embarcado (persistente em disco), que oferece busca por similaridade por cosseno, filtro por metadados (necessário para remoção por documento) e API simples. Abstraído por `VectorStore`. Indexa os chunks das fontes brutas e é consultada apenas no caminho de fallback.
- **Metadados e histórico de sessão**: **SQLite** (via SQLAlchemy) para tabelas de `documents`, `chat_messages` e metadados das páginas de wiki (`wiki_pages`).
- **Embeddings e LLM**: provedores plugáveis (`EmbeddingProvider` / `LlmProvider`). A LLM cumpre dois papéis: **compilação de conhecimento** na ingestão (criar/atualizar páginas de wiki) e **geração de respostas** no chat. Referência de implementação com provedor local (ex.: Ollama, como nas referências) ou remoto.
- **Front-end**: SPA (React) consumindo a API REST, com atualização de status por polling.

Justificativa: Python + FastAPI + ChromaDB é o caminho de menor atrito para o fallback RAG documentado nas referências, com bibliotecas prontas para extração de texto (`pypdf`, `python-docx`, parsers de CSV/Markdown). A escolha de Markdown em disco para o núcleo de wiki reproduz a mecânica da LLM Wiki de referência (páginas curadas, índice e cross-links), mantendo o conhecimento inspecionável fora do banco vetorial.

### Operações do sistema (Ingest / Query / Lint)

Seguindo a mecânica da LLM Wiki de referência, o sistema expõe três operações fundamentais sobre o conhecimento:

- **Ingest**: incorpora uma nova fonte. Extrai texto, invoca a LLM para compilar/atualizar páginas de wiki, atualiza o índice e os cross-links, registra a operação no log e — em paralelo — produz chunks + embeddings para o fallback. Preserva a fonte bruta em `raw/`.
- **Query**: responde a uma pergunta. Recupera primeiro as páginas de wiki relevantes; se o conteúdo for insuficiente, recorre ao fallback vetorial sobre os chunks. Cita as fontes efetivamente usadas.
- **Lint**: verifica e repara a integridade da wiki — links internos quebrados, entradas ausentes no índice e cross-refs desatualizados — com auto-correção e relatório dos problemas encontrados.

### Diagrama de componentes

```mermaid
graph TB
    subgraph Frontend
        UI[Interface_Web<br/>SPA React]
    end

    subgraph Backend[Backend FastAPI]
        API[Camada de API REST]
        UP[Servico_Upload]
        ING[Servico_Ingestao<br/>compilação de conhecimento]
        CHAT[Servico_Chat<br/>query híbrida]
    end

    subgraph Providers[Provedores plugáveis]
        EMB[EmbeddingProvider]
        LLM[LlmProvider<br/>compila + responde]
    end

    subgraph Storage[Persistência]
        FS[(FileStore<br/>raw/ — fontes imutáveis)]
        WIKI[(Base_de_Conhecimento_Wiki<br/>wiki/ — páginas + index.md + log.md)]
        DB[(SQLite<br/>metadados + histórico)]
        VDB[(Base_de_Conhecimento<br/>ChromaDB — fallback)]
    end

    UI -->|multipart upload| API
    UI -->|perguntas / listagem / remoção| API
    API --> UP
    API --> CHAT
    UP --> FS
    UP --> DB
    UP -->|dispara em background| ING
    ING --> FS
    ING --> LLM
    ING --> WIKI
    ING --> EMB
    ING --> VDB
    ING --> DB
    CHAT -->|1. recupera páginas| WIKI
    CHAT -->|2. fallback se insuficiente| EMB
    CHAT -->|2. fallback se insuficiente| VDB
    CHAT --> LLM
    CHAT --> DB
```

### Fluxo de ingestão (upload → compilação de conhecimento → indexação de fallback)

```mermaid
sequenceDiagram
    actor U as Usuário
    participant UI as Interface_Web
    participant UP as Servico_Upload
    participant FS as FileStore (raw/)
    participant DB as SQLite
    participant ING as Servico_Ingestao
    participant LLM as LlmProvider
    participant WIKI as Base_de_Conhecimento_Wiki
    participant EMB as EmbeddingProvider
    participant VDB as Base_de_Conhecimento

    U->>UI: Seleciona 1..20 arquivos e confirma
    UI->>UP: POST /documents (multipart)
    loop para cada arquivo (independente)
        UP->>UP: Valida formato, nome (<=255), tamanho (<=50MB)
        alt válido
            UP->>FS: Persiste fonte bruta (imutável)
            alt armazenamento OK
                UP->>DB: Registra metadados (status=em processamento)
                UP-->>ING: Enfileira ingestão (background)
            else falha de armazenamento
                UP-->>UI: aceito=false, motivo=falha de armazenamento
            end
        else inválido
            UP-->>UI: aceito=false, motivo=validação
        end
    end
    UP-->>UI: Resultado por arquivo (aceito/rejeitado + motivo)

    Note over ING: Tarefa com timeout de 60s / atomicidade
    ING->>FS: Lê fonte bruta
    ING->>ING: Extrai texto
    alt texto vazio ou extração falha
        ING->>DB: status=falha no processamento (+motivo)
    else texto OK
        Note over ING,WIKI: Núcleo — compilação de conhecimento
        ING->>WIKI: Snapshot do estado atual (para rollback)
        ING->>LLM: Compila/atualiza páginas a partir do texto
        Note over LLM: cria página / atualiza páginas /<br/>fortalece cross-links / registra contradição /<br/>ou apenas registra no log se nada novo
        alt falha na compilação ou timeout
            ING->>WIKI: Rollback das edições de página + log
            ING->>DB: status=falha no processamento (+motivo)
        else compilação OK
            ING->>WIKI: Grava páginas + atualiza index.md + append log.md
            Note over ING,VDB: Apoio — indexação de fallback
            ING->>ING: Divide texto em chunks (<=1000 chars)
            ING->>EMB: Gera embedding por chunk
            alt embedding/gravação falha ou timeout
                ING->>VDB: Remove chunks parciais do documento
                ING->>WIKI: Rollback das edições de página + log
                ING->>DB: status=falha no processamento (+motivo)
            else tudo OK
                ING->>VDB: Grava chunks + embeddings (metadata: document_id)
                ING->>DB: status=indexado
            end
        end
    end
    UI->>UP: GET /documents (polling de status)
```

Após a ingestão, o `Servico_Ingestao` pode disparar (ou o usuário/manutenção pode acionar) uma operação de **Lint** que verifica a integridade da wiki e repara automaticamente inconsistências residuais (ver `Base_de_Conhecimento_Wiki`).

### Fluxo do chat (query híbrida: wiki → fallback RAG)

```mermaid
sequenceDiagram
    actor U as Usuário
    participant UI as Interface_Web
    participant CHAT as Servico_Chat
    participant DB as SQLite
    participant WIKI as Base_de_Conhecimento_Wiki
    participant EMB as EmbeddingProvider
    participant VDB as Base_de_Conhecimento
    participant LLM as LlmProvider

    U->>UI: Digita pergunta e envia
    UI->>CHAT: POST /chat/{session}/messages {pergunta}
    CHAT->>CHAT: Valida comprimento (1..2000)
    alt inválida
        CHAT-->>UI: erro de comprimento (histórico preservado)
    else válida
        CHAT->>CHAT: base de conhecimento vazia? (sem páginas de wiki e sem chunks)
        alt base vazia
            CHAT-->>UI: "envie arquivos antes de iniciar o chat"
        else base populada
            Note over CHAT,WIKI: 1. Recuperação primária — páginas de wiki
            CHAT->>WIKI: recupera páginas relevantes (via index + similaridade)
            alt conteúdo de wiki suficiente
                CHAT->>DB: carrega até 50 mensagens recentes
                CHAT->>LLM: prompt = histórico + páginas de wiki + pergunta
                Note over CHAT: fonte da resposta = WIKI
            else conteúdo de wiki insuficiente
                Note over CHAT,VDB: 2. Fallback — busca vetorial sobre chunks
                CHAT->>EMB: embedding da pergunta
                CHAT->>VDB: top-5 chunks com score >= 0.7
                alt nenhum chunk >= 0.7
                    CHAT-->>UI: "sem informação suficiente na base"
                else chunks recuperados
                    CHAT->>DB: carrega até 50 mensagens recentes
                    CHAT->>LLM: prompt = histórico + contexto (chunks) + pergunta
                    Note over CHAT: fonte da resposta = FALLBACK (chunks)
                end
            end
            alt resposta gerada em <=30s
                CHAT->>DB: persiste pergunta+resposta (poda p/ 50)
                CHAT-->>UI: resposta + referências (indicando origem wiki ou fallback)
            else timeout/falha
                CHAT-->>UI: "resposta não pôde ser gerada, tente novamente"
            end
        end
    end
```

### Endpoints da API REST

| Método | Rota | Descrição | Requisitos |
|---|---|---|---|
| `POST` | `/documents` | Upload em lote (1..20 arquivos) | R1 |
| `GET` | `/documents` | Lista documentos com metadados e status | R2.4, R2.5, R4.1 |
| `DELETE` | `/documents/{id}` | Remove documento + chunks/embeddings | R2.7, R4.3 |
| `POST` | `/documents/{id}/reprocess` | Reprocessa documento com status de falha | R4.5 |
| `GET` | `/documents/{id}/status` | Consulta status individual (polling) | R2.4, R2.5 |
| `POST` | `/chat/sessions` | Cria nova sessão persistida (retorna id + título provisório) | R5.4, R5.10 |
| `GET` | `/chat/sessions` | Lista as Sessoes_de_Chat persistidas mais recentes (até 50, título + data) | R5.6, R5.7 |
| `POST` | `/chat/sessions/{id}/messages` | Envia pergunta (com `document_ids` opcional de escopo) e obtém resposta híbrida (wiki + fallback) | R3, R5 |
| `GET` | `/chat/sessions/{id}/messages` | Recupera histórico da sessão (reabrir conversa) | R3.8, R5.2, R5.8 |
| `GET` | `/wiki/pages` | Lista páginas de wiki compiladas (a partir de `index.md`) | R2, R3, R8.1 |
| `GET` | `/wiki/pages/{id}` | Recupera uma página de wiki compilada (com os relacionados resolvidos: `{page_id, title, topic}`) | R3.5, R5.5, R8.3 |
| `POST` | `/wiki/lint` | Executa Lint (verifica/repara integridade da wiki) | R2 |

Notas sobre os contratos afetados pelas novas funcionalidades:

- **Escopo de documentos no chat (R3.12–R3.15)**: o corpo de `POST /chat/sessions/{id}/messages` passa a aceitar, além de `question`, um campo **opcional** `document_ids: list[str]`. Quando presente e não vazio, define o `Escopo_de_Documentos` da pergunta; quando ausente/vazio, a recuperação considera a base inteira (comportamento atual preservado). O campo é opcional para não quebrar clientes existentes.
- **Sidebar de conversas (R5.6–R5.10)**: `POST /chat/sessions` passa a **persistir** a sessão e a retornar `session_id` e um `title` (provisório até a primeira pergunta). `GET /chat/sessions` retorna as até 50 sessões mais recentes como `{session_id, title, created_at, updated_at}`, ordenadas por `updated_at` decrescente. O já existente `GET /chat/sessions/{id}/messages` é o ponto de reabertura de uma conversa (histórico das até 50 mensagens).
- **Navegação da wiki (R8)**: `GET /wiki/pages` já provê a lista (título/tópico) para a área de Wiki; `GET /wiki/pages/{id}` passa a resolver os relacionados, retornando `related` como uma lista de `{page_id, title, topic}` (em vez de apenas `related_page_ids`), para que a UI exiba nomes navegáveis sem uma segunda chamada por relacionado.

## Components and Interfaces

### Servico_Upload

Responsável por receber, validar, persistir e catalogar arquivos. Processa cada arquivo do lote de forma independente e agrega os resultados.

```python
SUPPORTED_TYPES = {"pdf", "docx", "txt", "md", "csv"}
MAX_FILES_PER_BATCH = 20
MAX_FILENAME_LENGTH = 255
MAX_FILE_SIZE_BYTES = 50 * 1024 * 1024  # 50 MB

class UploadResultItem:
    filename: str
    accepted: bool
    document_id: str | None      # preenchido quando aceito
    reason: str | None           # motivo quando rejeitado

class Servico_Upload:
    def upload_batch(self, files: list[IncomingFile]) -> list[UploadResultItem]:
        """Valida lote (1..20), processa cada arquivo isoladamente,
        persiste os válidos, registra metadados e dispara a ingestão.
        Retorna um resultado por arquivo. (R1.1-R1.10)"""

    def validate_file(self, file: IncomingFile) -> ValidationOutcome:
        """Verifica formato suportado, nome <=255, tamanho <=50MB. (R1.4-R1.7)"""

    def delete_document(self, document_id: str) -> None:
        """Remove a fonte bruta do FileStore (raw/) e delega ao Servico_Ingestao
        a remoção do conteúdo derivado: chunks do fallback e conteúdo de wiki
        derivado exclusivamente do documento. (R4.3, R2.7)"""
```

Regras principais:
- Lote vazio → rejeição da operação com mensagem "ao menos um arquivo deve ser selecionado" (R1.2).
- Lote com mais de 20 arquivos → rejeição da operação com mensagem de limite (R1.3). A validação de tamanho de lote precede o processamento individual.
- Validação por arquivo na ordem: formato → nome → tamanho, cada uma com sua mensagem específica (R1.4–R1.7).
- Persistência antes do registro de metadados; se a persistência falha, o arquivo é rejeitado, os metadados **não** são gravados e os demais continuam (R1.9).
- Ao aceitar, registra metadados com status inicial `em processamento` e enfileira a ingestão (R2.4).

### Servico_Ingestao

Executa como tarefa em background por documento (operação **Ingest**), com orçamento de tempo de 60s. É o serviço de **compilação de conhecimento**: após extrair o texto, invoca a LLM para compilar/atualizar as páginas de wiki curadas (núcleo) e, adicionalmente, produz chunks + embeddings para a camada de fallback. Garante atomicidade: sucesso total (`indexado`, com página(s) de wiki e chunks) ou nenhum resíduo — nenhuma edição de página de wiki persistente **e** nenhum chunk do documento (`falha no processamento`).

```python
MAX_CHUNK_CHARS = 1000
INGESTION_TIMEOUT_SECONDS = 60

class CompileAction(str, Enum):
    CREATE_PAGE = "create_page"          # cria nova página de wiki
    UPDATE_PAGE = "update_page"          # atualiza página(s) existente(s)
    STRENGTHEN_LINKS = "strengthen_links"  # fortalece cross-links
    RECORD_CONTRADICTION = "record_contradiction"  # registra contradição
    LOG_ONLY = "log_only"                # nada novo: apenas registra no log

class CompileResult:
    actions: list[CompileAction]
    affected_page_ids: list[str]     # páginas criadas/atualizadas
    contradictions: list[str]        # descrições de contradições detectadas

class Servico_Ingestao:
    def ingest(self, document_id: str) -> None:
        """Operação Ingest. Orquestra: extração → compilação de conhecimento
        (páginas de wiki + índice + log) → chunking + embeddings (fallback) →
        gravação, sob timeout de 60s, com rollback atômico em qualquer falha
        (edições de página E chunks). (R2.1-R2.3, R2.6, R2.8-R2.10)"""

    def extract_text(self, document: Document) -> str:
        """Extrai texto conforme o tipo (pypdf, python-docx, leitura direta,
        parser de markdown/csv). (R2.1)"""

    def compile_knowledge(self, document: Document, text: str) -> CompileResult:
        """Núcleo. Invoca a LLM para compilar o texto no conhecimento existente:
        cria página nova, atualiza páginas, fortalece cross-links, registra
        contradição, ou apenas registra no log quando nada novo é aprendido.
        Delega a gravação/índice/log ao WikiStore. (R2.1-R2.3)"""

    def chunk_text(self, text: str) -> list[str]:
        """Divide em fragmentos de no máximo 1000 caracteres (para o fallback). (R2.2)"""

    def reprocess(self, document_id: str) -> None:
        """Reinicia a ingestão de um documento em falha, limpando
        qualquer resíduo anterior (páginas de wiki e chunks). (R4.5)"""

    def remove_document(self, document_id: str) -> None:
        """Remove do fallback todos os chunks/embeddings do documento e
        remove/atualiza no WikiStore o conteúdo derivado exclusivamente dele,
        preservando o conteúdo dos demais documentos. (R2.7)"""
```

Máquina de estados de status do documento:

```mermaid
stateDiagram-v2
    [*] --> em_processamento: upload OK
    em_processamento --> indexado: extração + compilação wiki + chunks/embeddings OK
    em_processamento --> falha: texto vazio / extração falha (R2.6)
    em_processamento --> falha: falha na compilação de conhecimento
    em_processamento --> falha: embedding falha (R2.8)
    em_processamento --> falha: timeout 60s (R2.9)
    em_processamento --> falha: gravação (wiki ou vetorial) falha (R2.10)
    falha --> em_processamento: reprocessar (R4.5)
    indexado --> [*]: remoção (R2.7)
    falha --> [*]: remoção
```

O rollback (R2.8, R2.10) é atômico e abrange **as duas camadas**: um snapshot do estado da wiki é tomado antes da compilação; em qualquer falha (compilação, embedding, gravação ou timeout), as edições de página e as entradas de log associadas ao documento são revertidas ao snapshot **e** todos os vetores marcados com `document_id` são removidos, antes de definir o status como `falha`. Assim, a base nunca retém páginas de wiki parcialmente editadas nem chunks de um documento não indexado.

### Base_de_Conhecimento_Wiki (WikiStore)

Núcleo do sistema. Gerencia o diretório `wiki/`: as páginas de conhecimento por tópico, o índice global `index.md` e o log de operações append-only `log.md`. Suporta criação/atualização de páginas, manutenção de cross-links e a operação de **Lint**.

```python
class LintIssue:
    kind: Literal["broken_link", "missing_index_entry", "stale_cross_ref"]
    page_id: str
    detail: str
    auto_fixed: bool

class LintReport:
    issues: list[LintIssue]          # todos os problemas encontrados
    fixed_count: int                 # quantos foram auto-corrigidos

class Base_de_Conhecimento_Wiki:
    def create_page(self, page: WikiPage) -> None:
        """Cria uma nova página de wiki e adiciona sua entrada ao index.md."""

    def update_page(self, page_id: str, content: str,
                    related_page_ids: list[str]) -> None:
        """Atualiza o conteúdo e os cross-links de uma página existente."""

    def get_page(self, page_id: str) -> WikiPage: ...

    def search_pages(self, query: str, query_embedding: list[float]) -> list[WikiPage]:
        """Recuperação primária: seleciona páginas relevantes via índice +
        similaridade sobre títulos/tópicos. Pode retornar vazio/insuficiente,
        sinalizando ao Servico_Chat a necessidade de fallback. (R3.1)"""

    def append_log(self, entry: OperationLogEntry) -> None:
        """Registra uma operação (ingest/update/lint) no log append-only."""

    def snapshot(self) -> WikiSnapshot: ...
    def restore(self, snapshot: WikiSnapshot) -> None:
        """Reverte a wiki ao estado do snapshot (usado no rollback da ingestão)."""

    def remove_document_content(self, document_id: str) -> None:
        """Remove/atualiza o conteúdo de páginas derivado exclusivamente do
        documento, preservando o conteúdo dos demais. Atualiza index e log. (R2.7)"""

    def is_empty(self) -> bool: ...                                # R3.10

    def lint(self) -> LintReport:
        """Verifica links internos quebrados, entradas ausentes no índice e
        cross-refs desatualizados; aplica auto-correção e retorna o relatório.
        Garante: toda página tem entrada em index.md e não há links quebrados."""
```

O Lint é idempotente: executá-lo repetidamente sobre uma wiki já íntegra não produz novas correções. Após um Lint bem-sucedido, o `index.md` contém uma entrada para cada página e não há cross-links internos apontando para páginas inexistentes.

### Base_de_Conhecimento (fallback vetorial)

Camada de **apoio**. Abstração sobre o armazenamento vetorial dos chunks das fontes brutas. Consultada apenas quando a recuperação por páginas de wiki é insuficiente. Toda inserção carrega o `document_id` como metadado para permitir remoção seletiva e rastreamento de origem.

```python
SIMILARITY_THRESHOLD = 0.7
TOP_K = 5

class ChunkRecord:
    chunk_id: str
    document_id: str
    document_name: str
    text: str
    embedding: list[float]

class RetrievedChunk:
    chunk: ChunkRecord
    score: float   # similaridade normalizada em [0.0, 1.0]

class Base_de_Conhecimento:
    def add_chunks(self, chunks: list[ChunkRecord]) -> None: ...
    def delete_by_document(self, document_id: str) -> None: ...   # R2.7
    def is_empty(self) -> bool: ...                               # R3.10
    def search(self, query_embedding: list[float]) -> list[RetrievedChunk]:
        """Retorna no máximo TOP_K chunks, apenas com score >= 0.7,
        ordenados por score decrescente. (R3.1)"""
```

A busca aplica o filtro de threshold e o corte top-5 dentro da própria abstração, retornando lista possivelmente vazia. No caminho de fallback, uma lista vazia é interpretada pelo `Servico_Chat` como "sem informação suficiente" (R3.7).

### Servico_Chat

Orquestra a operação **Query** híbrida (recuperação primária por páginas de wiki, com fallback vetorial) e a gestão de sessão/histórico.

```python
MIN_QUESTION_LENGTH = 1
MAX_QUESTION_LENGTH = 2000
MAX_HISTORY_MESSAGES = 50
MAX_LISTED_SESSIONS = 50          # nº de conversas exibidas na sidebar (R5.7)
MAX_SESSION_TITLE_CHARS = 60      # título derivado da 1ª pergunta, truncado (R5.9)
ANSWER_TIMEOUT_SECONDS = 30
REQUEST_TIMEOUT_SECONDS = 60

class SourceKind(str, Enum):
    WIKI_PAGE = "wiki_page"   # resposta veio de página(s) de wiki curada(s)
    CHUNK = "chunk"           # resposta veio do fallback vetorial

class SourceReference:
    kind: SourceKind
    # para WIKI_PAGE: page_id/page_title identificam a página citada;
    # para CHUNK: document_id/document_name identificam o documento bruto.
    page_id: str | None
    page_title: str | None
    document_id: str | None
    document_name: str | None

class ChatResponse:
    answer: str | None
    sources: list[SourceReference]
    answered_from: Literal["wiki", "fallback"] | None
    status: Literal["ok", "invalid_length", "empty_kb",
                    "no_relevant_context", "llm_failure", "timeout"]
    message: str | None   # texto explicativo em caso de não-ok

class SessionSummary:
    session_id: str
    title: str
    created_at: datetime
    updated_at: datetime

class Servico_Chat:
    def ask(
        self,
        session_id: str,
        question: str,
        document_ids: list[str] | None = None,
    ) -> ChatResponse:
        """Fluxo completo: validação → verifica base → recuperação por wiki →
        fallback vetorial se insuficiente → gera resposta com histórico →
        cita fontes (wiki ou chunks). Quando ``document_ids`` é fornecido e não
        vazio, define o Escopo_de_Documentos e a recuperação fica restrita a
        eles; quando ausente/vazio, considera a base inteira. Na primeira
        pergunta da sessão, define o título da Sessao_de_Chat (derivado da
        pergunta) e atualiza ``updated_at``. (R3.1-R3.10, R3.12-R3.15, R5.9)"""

    def retrieve_context(
        self, question: str, document_ids: list[str] | None = None
    ) -> RetrievalResult:
        """Recupera contexto: wiki primária, fallback vetorial se insuficiente.
        Com ``document_ids``, restringe as Paginas_Wiki às cujo
        ``source_document_ids`` intersecta o escopo e passa o mesmo filtro ao
        ``VectorStore.search`` (filtro de metadado ``document_id``).
        (R3.1, R3.7, R3.12-R3.14)"""

    def new_session(self) -> str:
        """Cria e **persiste** uma Sessao_de_Chat vazia (título provisório) e
        retorna seu id. As sessões anteriores permanecem acessíveis. (R5.4, R5.10)"""

    def list_sessions(self, limit: int = MAX_LISTED_SESSIONS) -> list[SessionSummary]:
        """Lista as Sessoes_de_Chat persistidas mais recentes (até ``limit``,
        padrão 50), ordenadas por ``updated_at`` decrescente, com título e data
        para a sidebar de conversas. (R5.6, R5.7)"""

    def get_session(self, session_id: str) -> ChatSession:
        """Recupera os metadados de uma Sessao_de_Chat persistida (título/datas)."""

    def get_history(self, session_id: str) -> list[ChatMessage]:
        """Até 50 mensagens mais recentes (reabrir conversa). (R3.8, R5.8)"""
```

Regras principais:
- Validação de comprimento (1..2000) antes de qualquer chamada cara; pergunta inválida preserva o histórico e não gera resposta (R3.2).
- Verificação de base vazia (R3.10) precede a recuperação: a base é considerada vazia quando não há páginas de wiki **nem** chunks de fallback.
- **Recuperação primária (wiki)**: `Servico_Chat` consulta o `WikiStore` por páginas relevantes. Se o conteúdo recuperado for suficiente, a resposta é gerada a partir das páginas de wiki e `answered_from = "wiki"`.
- **Fallback (RAG vetorial)**: acionado **se e somente se** a recuperação por wiki for insuficiente para uma pergunta válida sobre uma base não vazia. Recupera os top-5 chunks com score ≥ 0,7; se nenhum atinge o threshold, o serviço indica "sem informação suficiente" e não invoca a LLM (R3.7). Quando há chunks, a resposta é gerada a partir deles e `answered_from = "fallback"`.
- **Escopo de documentos (R3.12–R3.15)**: quando `ask`/`retrieve_context` recebe `document_ids` não vazio, os dois caminhos ficam restritos ao `Escopo_de_Documentos`:
  - **Wiki**: dentre as páginas retornadas por `search_pages`, considera apenas as cujo `source_document_ids` intersecta o escopo (uma página com múltiplas fontes é elegível se ao menos uma pertence ao escopo).
  - **Fallback**: o mesmo conjunto de ids é repassado à busca vetorial como filtro de metadado `document_id`. Hoje `VectorStore.search(query_embedding)` **não** filtra por documento; a extensão necessária é um parâmetro opcional `document_ids: list[str] | None` em `search` (e, correspondentemente, o `Servico_Chat` o repassa em `retrieve_context`). No ChromaDB isso se traduz em uma cláusula `where={"document_id": {"$in": document_ids}}`, análoga ao filtro já usado por `delete_by_document`; na implementação em memória, um filtro equivalente sobre o metadado.
  - Se, sob o escopo, nem a wiki intersectada nem o fallback restrito produzem contexto suficiente, aplica-se a mesma sinalização de "sem informação suficiente", sem invocar a LLM (R3.14, reutiliza o caminho da Property 12). As citações continuam refletindo apenas as fontes efetivamente usadas dentro do escopo (R3.15).
- **Persistência e listagem de sessões (R5.4, R5.6–R5.10)**: `new_session` grava uma linha na tabela `chat_sessions` com um título provisório; `ask`, na **primeira** pergunta da sessão, define o título derivado dessa pergunta (truncado a 60 caracteres) e, a cada resposta bem-sucedida, atualiza `updated_at`. `list_sessions` retorna as até 50 sessões mais recentes (por `updated_at` decrescente) para a sidebar; iniciar uma nova conversa não remove nem torna inacessíveis as anteriores.
- Contexto = páginas de wiki (caminho primário) **ou** chunks (caminho de fallback); o prompt inclui as até 50 mensagens recentes (R3.9) mais o contexto recuperado (R3.3).
- Após resposta bem-sucedida, pergunta e resposta são anexadas ao histórico e o histórico é podado para 50 mensagens (R3.8).
- **Citações**: as referências de origem correspondem exatamente às fontes efetivamente usadas — páginas de wiki (`page_id`/`page_title`) quando `answered_from = "wiki"`, ou documentos dos chunks (`document_id`/`document_name`) quando `answered_from = "fallback"` — e indicam a origem por meio de `SourceKind` (R3.5, R5.5).

### Interface_Web

SPA com três áreas principais, expostas como abas de navegação (pills): **Documentos**, **Chat** e **Wiki**.

- **Gerenciamento de documentos**: componente de upload (drag-and-drop, seleção múltipla), lista de documentos com nome, tipo, tamanho, data de envio e status (R4.1); ação de remoção com diálogo de confirmação (R4.2); botão de reprocessamento visível apenas em status de falha (R4.5); atualização da lista após remoção (R4.4). Status atualizado por polling em `GET /documents` enquanto houver documentos `em processamento` (R2.4, R2.5).
- **Chat**: campo de entrada de texto (R5.1); renderização de pergunta e resposta no histórico (R5.2); indicador de "processando" enquanto aguarda a resposta (R5.3); exibição das referências de origem junto à resposta (R5.5).
  - **Sidebar de conversas (R5.6–R5.10)**: uma barra lateral lista as Sessoes_de_Chat persistidas mais recentes (até 50, via `GET /chat/sessions`), cada uma com o título derivado da primeira pergunta e a data. Clicar em uma conversa a reabre, carregando seu histórico via `GET /chat/sessions/{id}/messages` (até 50 mensagens, R3.9/R5.8). Um botão de **nova conversa** cria uma nova sessão (`POST /chat/sessions`) sem apagar nem esconder as anteriores; a lista é reordenada quando uma conversa recebe novas mensagens. O título provisório é substituído pelo título real após a primeira pergunta.
  - **Seletor de escopo de documentos (R5.11)**: um controle de seleção múltipla permite escolher um ou mais Documentos como `Escopo_de_Documentos`; a seleção é enviada no campo `document_ids` de `POST /chat/sessions/{id}/messages`. Sem seleção, a pergunta consulta a base inteira (comportamento padrão).
- **Wiki (R8)**: área de navegação da wiki compilada. Um painel de índice lista as Paginas_Wiki (título/tópico) obtidas de `GET /wiki/pages` (R8.1); ao selecionar uma página, a área de detalhe carrega `GET /wiki/pages/{id}` e renderiza o conteúdo Markdown curado (R8.2) e uma seção de **relacionados** com os Cross_Links navegáveis (R8.3). Como `GET /wiki/pages/{id}` passa a resolver os relacionados em `{page_id, title, topic}`, cada relacionado é exibido por nome e, ao ser clicado, abre a página correspondente e seus próprios relacionados (R8.4). Quando o índice está vazio, a área exibe um estado de wiki vazia (R8.5). A área é apenas de leitura: expõe os Cross_Links automáticos gerados na ingestão, sem edição manual de relações (R8.6).

Todas as mensagens de erro dos serviços (upload, ingestão, chat) são exibidas ao usuário com o texto retornado pela API (R6.1, R6.2, R6.3).

### Padrão visual (design system)

A linguagem visual da `Interface_Web` segue o padrão de referência anexado ao spec: uma estética de SaaS moderna e "clean", com cards arredondados sobre um fundo cinza-claro, verde como cor de destaque e teal escuro como cor secundária, sombras suaves e muito espaço em branco. O padrão define **tokens de estilo** (não um layout de dashboard); ele é aplicado às três áreas do produto (gerenciamento de documentos, chat e navegação da wiki), não replica o conteúdo do dashboard de referência.

#### Tokens de cor

| Token | Valor | Uso |
|---|---|---|
| `--color-canvas` | `#E9ECEE` | Fundo geral da aplicação (área atrás dos cards) |
| `--color-surface` | `#FFFFFF` | Superfície dos cards, listas, campos e modais |
| `--color-surface-muted` | `#F4F6F7` | Superfícies sutis (linhas alternadas, chips neutros, hover) |
| `--color-primary` | `#5B9A6F` | Cor de destaque: botões primários, aba/pill ativa, foco |
| `--color-primary-hover` | `#4E8A62` | Estado hover/press do primário |
| `--color-secondary` | `#2C5561` | Teal escuro: superfícies de ênfase, cabeçalhos, ícones |
| `--color-text` | `#1F2A2E` | Texto principal |
| `--color-text-muted` | `#6B7A80` | Texto secundário (metadados, rótulos, placeholders) |
| `--color-border` | `#E2E6E8` | Bordas de 1px e divisores |
| `--color-success` | `#5B9A6F` | Status "indexado" / deltas positivos |
| `--color-warning` | `#D9A441` | Status "em processamento" |
| `--color-danger` | `#D96C6C` | Status "falha no processamento" / erros |

#### Forma, sombra e espaçamento

| Token | Valor | Observação |
|---|---|---|
| `--radius-card` | `20px` | Cantos dos cards e modais |
| `--radius-control` | `12px` | Botões, campos de entrada |
| `--radius-pill` | `999px` | Pills de navegação, chips de status, avatares |
| `--shadow-card` | `0 8px 24px rgba(31, 42, 46, 0.08)` | Sombra difusa e suave dos cards |
| `--space-unit` | `8px` | Grade de espaçamento base (múltiplos de 8) |
| `--card-padding` | `24px` | Preenchimento interno padrão dos cards |

#### Tipografia

- **Família**: sans-serif humanista (ex.: `Inter`, `Nunito Sans` ou fallback do sistema), consistente com a suavidade da referência.
- **Escala**: título de seção ~28px/600, título de card ~18px/600, corpo ~14px/400, rótulo/metadado ~12px/500 em `--color-text-muted`.
- **Peso**: uso de 600 para títulos e ações; 400 para corpo. Evitar negrito em texto corrido.

#### Componentes visuais recorrentes

- **Card**: superfície branca, `--radius-card`, `--shadow-card`, `--card-padding`, sobre `--color-canvas`. É o contêiner base de ambas as áreas.
- **Navegação em pills**: abas horizontais em formato pill; a aba ativa é preenchida com `--color-primary` e texto branco; as inativas ficam em `--color-surface-muted` com texto `--color-text-muted`.
- **Botão primário**: preenchido com `--color-primary`, texto branco, `--radius-control`; ícone opcional à esquerda. Botão secundário: contorno de 1px `--color-border` sobre `--color-surface`.
- **Campo de entrada**: superfície branca, borda `--color-border`, `--radius-control`, ícone/afixo opcional à esquerda; foco realça a borda com `--color-primary`.
- **Chip de status (pill)**: pill com fundo tênue e texto na cor correspondente — mapeado diretamente aos status de Documento: `indexado` → `--color-success`, `em processamento` → `--color-warning`, `falha no processamento` → `--color-danger`.
- **Avatar/ícone chip**: círculo (`--radius-pill`) para avatares e ícones de origem (ex.: distinguir citação de página de wiki vs. chunk).

#### Aplicação às áreas do produto

- **Gerenciamento de documentos**: a área de upload (drag-and-drop) e a lista de documentos são cards. Cada documento é uma linha/cartão com nome, tipo, tamanho e data em `--color-text-muted` e o status como chip de status (cores acima). O botão de reprocessar (visível só em falha) usa o estilo de botão secundário; a remoção abre um modal com o mesmo padrão de card.
- **Chat**: o histórico e o compositor de mensagem vivem em cards. As mensagens do usuário e do assistente são "bolhas" com `--radius-card`; a bolha do assistente pode usar `--color-surface-muted` e a do usuário um tom com `--color-primary` suave. O indicador de "processando" é discreto (ex.: três pontos animados em `--color-text-muted`). As referências de origem aparecem como chips com ícone, distinguindo `wiki_page` de `chunk`. A **sidebar de conversas** é um card lateral com uma lista de itens (cada item mostra título e data em `--color-text-muted`); o item ativo é realçado com `--color-surface-muted`. O botão de nova conversa segue o estilo de botão secundário. O seletor de escopo de documentos usa chips selecionáveis (pills) sobre `--color-surface-muted`, com o estado ativo em `--color-primary`.
- **Wiki**: a área de wiki é composta por um card de índice (lista de páginas por título/tópico) e um card de detalhe que renderiza o Markdown curado; os relacionados aparecem como chips/links navegáveis (pill) em `--color-secondary`. O estado de wiki vazia usa um bloco discreto em `--color-text-muted` orientando o usuário a enviar arquivos.

Estes tokens são normativos para as tarefas de front-end (scaffold da SPA e componentes); valores específicos podem ser afinados na implementação desde que preservem a hierarquia visual e o mapeamento de cores de status descrito acima.

## Data Models

### Estrutura de diretórios

O conhecimento reside em duas áreas complementares no armazenamento local:

```
storage/
├── raw/                # fontes brutas imutáveis (arquivos originais)
│   ├── <document_id>.pdf
│   └── ...
└── wiki/               # núcleo — conhecimento compilado (Markdown)
    ├── index.md        # índice global (WikiIndex): sumário de todas as páginas
    ├── log.md          # log de operações append-only (OperationLog)
    └── pages/
        ├── <page_id>.md  # páginas de conhecimento curadas por tópico
        └── ...
```

A base vetorial de fallback (ChromaDB) persiste em seu próprio diretório e contém os chunks derivados das fontes brutas.

### Document (SQLite — tabela `documents`)

```python
class DocumentStatus(str, Enum):
    EM_PROCESSAMENTO = "em processamento"
    INDEXADO = "indexado"
    FALHA = "falha no processamento"

class Document:
    id: str                    # UUID
    name: str                  # nome original (<=255)
    type: str                  # pdf|docx|txt|md|csv
    size_bytes: int            # <=50MB
    uploaded_at: datetime
    storage_path: str          # caminho no FileStore
    status: DocumentStatus
    error_reason: str | None   # preenchido quando status=FALHA (R2.6/8/9/10)
    chunk_count: int           # nº de chunks indexados (0 até concluir)
```

### WikiPage (metadados em SQLite — tabela `wiki_pages`; conteúdo em `wiki/pages/`)

Cada página de conhecimento curada tem seu conteúdo Markdown em disco e seus metadados no banco para busca e rastreio de origem:

```python
class WikiPage:
    id: str                        # UUID (também nome do arquivo <id>.md)
    path: str                      # caminho em wiki/pages/
    title: str                     # título da página
    topic: str                     # tópico/assunto principal
    content: str                   # conteúdo Markdown curado
    related_page_ids: list[str]    # cross-links para outras páginas
    source_document_ids: list[str] # documentos que contribuíram para a página
    created_at: datetime
    updated_at: datetime
```

Uma página pode ter sido derivada de **múltiplos** documentos (`source_document_ids`). Isso é essencial para a remoção: ao remover um documento, o conteúdo derivado exclusivamente dele é removido; páginas com outras fontes são atualizadas, não apagadas.

### WikiIndex (`wiki/index.md`)

Sumário global (tabela de conteúdos) que lista todas as páginas de wiki. Serve à navegação, à recuperação primária e à verificação de integridade do Lint.

```python
class WikiIndexEntry:
    page_id: str
    title: str
    topic: str
    path: str

class WikiIndex:
    entries: list[WikiIndexEntry]  # uma entrada por página existente
```

Invariante mantido pelo Lint: existe exatamente uma entrada em `WikiIndex` para cada `WikiPage` existente, e nenhuma entrada aponta para uma página inexistente.

### OperationLog (`wiki/log.md`, append-only)

Registro cronológico e imutável (apenas append) das operações que modificaram o conhecimento.

```python
class OperationType(str, Enum):
    INGEST = "ingest"     # incorporação de uma fonte (com as ações de compilação)
    UPDATE = "update"     # atualização de páginas
    LINT = "lint"         # execução de verificação/reparo de integridade
    REMOVE = "remove"     # remoção de conteúdo derivado de um documento

class OperationLogEntry:
    id: str
    timestamp: datetime
    operation: OperationType
    document_id: str | None        # fonte envolvida (quando aplicável)
    affected_page_ids: list[str]
    summary: str                   # descrição legível (ações, contradições, reparos)
```

### ChunkRecord (Base_de_Conhecimento — ChromaDB — camada de fallback)

Cada registro vetorial (usado apenas no fallback) armazena o embedding e metadados suficientes para recuperação e citação de origem:

```
chunk_id      (id do vetor)
embedding     (vetor de floats)
document_id   (metadado — permite delete_by_document e rastreio de origem)
document_name (metadado — usado nas SourceReference do tipo CHUNK)
text          (documento/payload — usado como contexto para a LLM no fallback)
```

### ChatSession e ChatMessage (SQLite — tabela `chat_messages`)

```python
class ChatRole(str, Enum):
    USER = "user"
    ASSISTANT = "assistant"

class ChatMessage:
    id: str
    session_id: str
    role: ChatRole
    content: str
    sources: list[SourceReference]  # apenas para mensagens do assistant
    created_at: datetime

class ChatSession:
    id: str                # UUID
    title: str             # derivado da 1ª pergunta (truncado a 60), provisório até então (R5.9)
    created_at: datetime
    updated_at: datetime   # atualizado a cada resposta; base da ordenação da sidebar (R5.7)
    # histórico obtido por consulta a chat_messages ordenada por created_at, limitado a 50
```

> **Mudança (Funcionalidade C — sidebar de conversas)**: no escopo anterior, `ChatSession` era apenas um id em memória — não havia tabela de sessão, e uma nova sessão descartava o id anterior. Para persistir e listar conversas (R5.6–R5.10), introduz-se a tabela **`chat_sessions`** no SQLite, materializando `ChatSession` com `id`, `title`, `created_at` e `updated_at`. O `Servico_Chat` grava a sessão em `new_session`, define o `title` na primeira pergunta e atualiza `updated_at` a cada resposta; `list_sessions` consulta essa tabela (até 50, por `updated_at` decrescente). O histórico continua derivando de `chat_messages` por `session_id`.

```python
# SQLite — tabela `chat_sessions` (nova)
class ChatSessionORM:
    id: str                # PK (UUID)
    title: str             # título derivado/provisório (<=60 chars)
    created_at: datetime
    updated_at: datetime   # index para ordenação da listagem
```

### Resultado de upload (payload de resposta da API)

```python
class UploadBatchResponse:
    accepted: list[UploadResultItem]   # cada item com document_id
    rejected: list[UploadResultItem]   # cada item com reason
```

### Modelo relacional (visão)

```mermaid
erDiagram
    DOCUMENT ||--o{ CHUNK : "gera (fallback vetorial)"
    DOCUMENT ||--o{ WIKI_PAGE : "contribui para (compilação)"
    WIKI_PAGE }o--o{ WIKI_PAGE : "cross-link"
    WIKI_INDEX ||--o{ WIKI_PAGE : "indexa"
    OPERATION_LOG }o--o| DOCUMENT : "registra"
    CHAT_SESSION ||--o{ CHAT_MESSAGE : contém
    CHAT_MESSAGE ||--o{ SOURCE_REFERENCE : cita
    SOURCE_REFERENCE }o--o| WIKI_PAGE : "referencia (kind=wiki_page)"
    SOURCE_REFERENCE }o--o| DOCUMENT : "referencia (kind=chunk)"

    DOCUMENT {
        string id PK
        string name
        string type
        int size_bytes
        datetime uploaded_at
        string storage_path
        string status
        string error_reason
        int chunk_count
    }
    WIKI_PAGE {
        string id PK
        string path
        string title
        string topic
        string related_page_ids
        string source_document_ids
        datetime created_at
        datetime updated_at
    }
    WIKI_INDEX {
        string page_id FK
        string title
        string topic
        string path
    }
    OPERATION_LOG {
        string id PK
        datetime timestamp
        string operation
        string document_id FK
        string affected_page_ids
        string summary
    }
    CHAT_SESSION {
        string id PK
        string title
        datetime created_at
        datetime updated_at
    }
    CHAT_MESSAGE {
        string id PK
        string session_id FK
        string role
        string content
        datetime created_at
    }
    SOURCE_REFERENCE {
        string kind
        string page_id FK
        string page_title
        string document_id FK
        string document_name
    }
```

## Correctness Properties

*Uma propriedade é uma característica ou comportamento que deve ser verdadeiro em todas as execuções válidas de um sistema — essencialmente, uma afirmação formal sobre o que o sistema deve fazer. As propriedades servem de ponte entre especificações legíveis por humanos e garantias de correção verificáveis por máquina.*

As propriedades abaixo foram derivadas da análise de prework e consolidadas para eliminar redundância. Cobrem a camada de lógica pura do sistema (validação, chunking, recuperação híbrida, atomicidade da compilação de conhecimento, integridade da wiki, seleção de fallback, remoção, histórico e serialização), que é onde o teste baseado em propriedades agrega mais valor. Aspectos de infraestrutura (LLM, armazenamento vetorial, extração por bibliotecas externas) e de UI são cobertos por testes de integração/exemplo, conforme a Testing Strategy.

### Property 1: Validação de arquivo por precedência

*Para qualquer* arquivo com tipo, nome e tamanho arbitrários, a validação SHALL aceitá-lo se e somente se o tipo pertence a Fonte_Suportada E o nome tem no máximo 255 caracteres E o tamanho é no máximo 50 MB; quando rejeitado, o motivo retornado SHALL corresponder à primeira regra violada na ordem de precedência formato → nome → tamanho.

**Validates: Requirements 1.4, 1.5, 1.6, 1.7**

### Property 2: Limite de tamanho do lote

*Para qualquer* quantidade n de arquivos em uma operação de upload, a operação SHALL ser aceita se e somente se 1 ≤ n ≤ 20; caso contrário SHALL ser rejeitada com a mensagem de limite correspondente (lote vazio ou acima de 20).

**Validates: Requirements 1.2, 1.3**

### Property 3: Independência e correspondência dos resultados por arquivo

*Para qualquer* lote de 1 a 20 arquivos, a resposta SHALL conter exatamente um resultado por arquivo, na correspondência correta, e o veredicto (aceito/rejeitado com motivo) de cada arquivo SHALL ser idêntico ao veredicto que ele receberia se validado isoladamente.

**Validates: Requirements 1.8**

### Property 4: Isolamento de falha de armazenamento

*Para qualquer* lote de arquivos válidos em que o armazenamento persistente falha para um subconjunto arbitrário, cada arquivo cujo armazenamento falhou SHALL ser reportado como rejeitado e não SHALL ter metadados registrados, enquanto todos os demais arquivos SHALL ter seus metadados registrados normalmente.

**Validates: Requirements 1.9**

### Property 5: Invariante de chunking e cobertura

*Para qualquer* texto de entrada não vazio, cada Chunk gerado SHALL ter no máximo 1000 caracteres, e a concatenação ordenada dos Chunks SHALL reconstruir o texto original sem perda nem duplicação de conteúdo.

**Validates: Requirements 2.2**

### Property 6: Atomicidade e consistência da ingestão (wiki + fallback)

*Para qualquer* Documento cuja ingestão não seja concluída com sucesso (texto extraído vazio, falha na compilação de conhecimento, falha na geração de qualquer Embedding, falha na gravação na Base_de_Conhecimento_Wiki ou na Base_de_Conhecimento, ou tempo limite excedido), ao final do processamento a Base_de_Conhecimento_Wiki não SHALL conter nenhuma edição de página, entrada de índice ou registro de log persistente atribuível a esse Documento (estado idêntico ao snapshot anterior à ingestão), a Base_de_Conhecimento não SHALL conter nenhum Chunk associado a esse Documento, e o status do Documento SHALL ser "falha no processamento" com um motivo de erro registrado.

**Validates: Requirements 2.6, 2.8, 2.10**

### Property 7: Remoção de um Documento purga chunks e conteúdo de wiki derivado

*Para qualquer* base contendo Chunks e páginas de wiki derivadas de múltiplos Documentos, remover um Documento SHALL eliminar da Base_de_Conhecimento todos os Chunks e Embeddings com aquele document_id, SHALL remover as páginas de wiki cujo conteúdo deriva exclusivamente desse Documento e atualizar (removendo o document_id de source_document_ids) as páginas com múltiplas fontes, e SHALL preservar intactos todos os Chunks e todo o conteúdo de wiki dos demais Documentos.

**Validates: Requirements 2.7**

### Property 8: Recuperação por similaridade (threshold, top-5 e ordenação)

*Para qualquer* conjunto de Chunks candidatos com pontuações de similaridade arbitrárias em [0,0; 1,0], o resultado da busca SHALL conter no máximo 5 Chunks, todos com pontuação maior ou igual a 0,7, ordenados por pontuação decrescente, e SHALL ser exatamente os Chunks de maior pontuação dentre todos os candidatos elegíveis (pontuação ≥ 0,7).

**Validates: Requirements 3.1**

### Property 9: Validação de comprimento da pergunta com preservação de histórico

*Para qualquer* pergunta e qualquer estado de histórico de uma Sessao_de_Chat, o Servico_Chat SHALL processar a pergunta se e somente se seu comprimento estiver entre 1 e 2000 caracteres; quando o comprimento for inválido, o histórico SHALL permanecer inalterado e nenhuma resposta SHALL ser gerada.

**Validates: Requirements 3.2**

### Property 10: Contexto fornecido à LLM contém os Chunks recuperados

*Para qualquer* conjunto de Chunks recuperados, o contexto fornecido à LLM para geração da resposta SHALL conter o texto de cada Chunk recuperado.

**Validates: Requirements 3.3**

### Property 11: Referências de origem correspondem às fontes efetivamente usadas

*Para qualquer* resposta gerada, o conjunto de referências de origem apresentado SHALL corresponder exatamente às fontes fornecidas como contexto à LLM: quando a resposta é produzida a partir de páginas de wiki (answered_from = "wiki"), as referências SHALL ser exatamente o conjunto de páginas distintas (page_id/page_title) com kind = "wiki_page"; quando produzida pelo fallback (answered_from = "fallback"), as referências SHALL ser exatamente o conjunto de Documentos distintos (document_id/document_name) dos Chunks fornecidos, com kind = "chunk".

**Validates: Requirements 3.5**

### Property 12: Informação insuficiente quando o fallback não encontra Chunk relevante

*Para qualquer* pergunta válida sobre uma base não vazia em que a recuperação por páginas de wiki é insuficiente e, no fallback, nenhum Chunk atinge pontuação de similaridade maior ou igual a 0,7, o Servico_Chat SHALL indicar ao usuário que não há informação suficiente e não SHALL invocar a LLM.

**Validates: Requirements 3.7**

### Property 13: Seleção de fallback

*Para qualquer* pergunta válida sobre uma base de conhecimento não vazia, o Servico_Chat SHALL invocar a busca vetorial de fallback (Base_de_Conhecimento) se e somente se a recuperação por páginas de wiki não produzir conteúdo suficiente para responder; quando a recuperação por wiki é suficiente, o fallback vetorial não SHALL ser invocado.

**Validates: Requirements 3.1, 3.7**

### Property 14: Integridade da wiki após Lint

*Para qualquer* estado da Base_de_Conhecimento_Wiki, após a execução da operação de Lint o índice global (index.md) SHALL conter exatamente uma entrada para cada página de wiki existente e nenhum cross-link interno SHALL apontar para uma página inexistente; além disso, executar o Lint novamente sobre o estado já corrigido não SHALL produzir novas correções (idempotência).

**Validates: Requirements 2.1, 2.2, 2.3**

### Property 15: Janela de histórico das 50 mensagens mais recentes

*Para qualquer* sequência de mensagens anexadas a uma Sessao_de_Chat, o histórico armazenado SHALL conter no máximo as 50 mensagens mais recentes (na ordem cronológica correta), e o histórico considerado ao gerar uma resposta de acompanhamento SHALL ser exatamente essa janela das até 50 mensagens mais recentes.

**Validates: Requirements 3.8, 3.9**

### Property 16: Completude da listagem de Documentos

*Para qualquer* conjunto de Documentos, a listagem produzida pela Interface_Web SHALL incluir, para cada Documento, seu nome, tipo, tamanho, data de envio e status de processamento.

**Validates: Requirements 4.1**

### Property 17: Confinamento da recuperação ao Escopo_de_Documentos

*Para qualquer* pergunta válida sobre uma base não vazia com um Escopo_de_Documentos não vazio, todo item usado como contexto SHALL pertencer ao escopo: cada Pagina_Wiki considerada SHALL ter ao menos um id em `source_document_ids` pertencente ao escopo, e cada Chunk recuperado no fallback SHALL ter `document_id` pertencente ao escopo; nenhum item cuja origem esteja fora do escopo SHALL ser usado como contexto ou citado. Quando o escopo é ausente/vazio, a recuperação SHALL considerar a base inteira (comportamento idêntico ao das Properties 8 e 13).

**Validates: Requirements 3.12, 3.13, 3.15**

## Error Handling

O tratamento de erros segue dois princípios: **isolamento** (a falha de uma unidade — um arquivo, um documento, uma requisição — não derruba as demais) e **feedback claro** (toda falha tratável gera uma mensagem específica ao usuário e um registro de log para diagnóstico, R6.4).

### Upload (Servico_Upload)

| Condição | Tratamento | Requisito |
|---|---|---|
| Lote vazio | Rejeita a operação; mensagem "ao menos um arquivo deve ser selecionado" | R1.2 |
| Lote > 20 arquivos | Rejeita a operação; mensagem de limite de 20 | R1.3 |
| Formato não suportado | Rejeita o arquivo; mensagem com formatos aceitos | R1.5 |
| Nome > 255 caracteres | Rejeita o arquivo; mensagem de limite de nome | R1.6 |
| Tamanho > 50 MB | Rejeita o arquivo; mensagem de limite de tamanho | R1.7 |
| Falha de armazenamento | Rejeita só o arquivo afetado, sem gravar metadados; UI mostra "upload não concluído"; demais seguem | R1.9, R6.1 |

### Ingestão (Servico_Ingestao)

Cada documento é processado sob um orçamento de 60s. Qualquer falha aciona rollback **atômico das duas camadas** — restauração do snapshot da wiki (revertendo edições de página, entradas de índice e registros de log do documento) e remoção dos vetores parciais (via `delete_by_document`) — e status `falha no processamento` com `error_reason`:

| Condição | Motivo registrado | Requisito |
|---|---|---|
| Extração falha ou texto de 0 caracteres | "falha/erro na extração de texto" | R2.6 |
| Falha na compilação de conhecimento (LLM) | "falha ao compilar as páginas de conhecimento" | R2.6, R2.10 |
| Falha na geração de embedding | "falha na geração de embedding" | R2.8 |
| Processamento > 60s | "tempo limite de processamento excedido" | R2.9 |
| Falha na gravação (wiki ou base vetorial) | "falha ao gravar na base de conhecimento" | R2.10 |

Documentos em falha ficam elegíveis a reprocessamento (R4.5), que limpa qualquer resíduo (páginas de wiki e chunks) antes de reiniciar.

**Manutenção da wiki (Lint)**: a operação de Lint é tolerante a falhas e não destrutiva — problemas que podem ser reparados com segurança (entrada de índice ausente, cross-link quebrado, cross-ref desatualizado) são auto-corrigidos; os que exigem julgamento são apenas reportados no `LintReport` sem alterar conteúdo curado. Toda execução de Lint é registrada no log de operações. Uma falha durante o Lint não corrompe o estado: correções são aplicadas de forma incremental e verificáveis pela reexecução idempotente.

### Chat (Servico_Chat)

| Condição | Tratamento | Requisito |
|---|---|---|
| Pergunta vazia ou > 2000 caracteres | Rejeita; mensagem de limite de comprimento; histórico preservado; sem resposta | R3.2 |
| Base vazia (sem páginas de wiki e sem chunks) | Mensagem "envie arquivos antes de iniciar o chat"; sem recuperação/LLM | R3.10 |
| Recuperação por wiki insuficiente | Aciona o fallback vetorial (transparente ao usuário) | R3.1 |
| Fallback: nenhum chunk com score ≥ 0,7 | Mensagem "sem informação suficiente na base"; sem chamada à LLM | R3.7 |
| LLM sem resposta em 30s ou falha (wiki ou fallback) | Mensagem "resposta não pôde ser gerada, tente novamente"; histórico preservado | R3.6, R6.2 |
| Requisição de chat > 60s | Encerra a requisição; mensagem de tempo de resposta excedido | R6.3 |

### Logging transversal

Todo erro tratável (upload, ingestão, chat) é registrado com contexto estruturado (identificador do documento/sessão, tipo de erro, mensagem) por um logger central, atendendo R6.4. Mensagens ao usuário são amigáveis; detalhes técnicos ficam apenas nos logs.

## Testing Strategy

A estratégia combina **testes baseados em propriedades** (camada de lógica pura), **testes de exemplo/estado** (UI e casos determinísticos) e **testes de integração** (I/O, LLM, base vetorial e extração por bibliotecas externas). As três abordagens são complementares.

### Testes baseados em propriedades (PBT)

- **Biblioteca**: [Hypothesis](https://hypothesis.readthedocs.io/) para Python. Não implementar geração/encolhimento de casos do zero.
- **Iterações**: no mínimo 100 por propriedade (cada teste usa geração aleatória).
- **Rastreabilidade**: cada teste de propriedade referencia a propriedade de design correspondente por meio de um comentário com o formato:
  `Feature: ai-wiki, Property {número}: {texto da propriedade}`
- **Cobertura**: uma única propriedade de design é implementada por um único teste de propriedade. As 17 propriedades acima mapeiam a: validação de arquivo (P1), limite de lote (P2), independência por arquivo (P3), isolamento de falha de armazenamento com FileStore mock (P4), chunking (P5), atomicidade de ingestão wiki+fallback com provedores/stores mock que falham (P6), remoção de chunks e conteúdo de wiki (P7), recuperação/threshold/ordenação do fallback (P8), validação de comprimento (P9), montagem de contexto com LLM mock (P10), referências de origem wiki/fallback (P11), informação insuficiente após fallback (P12), seleção de fallback com spy no VectorStore (P13), integridade da wiki após Lint, incluindo idempotência (P14), janela de histórico (P15), serialização da lista (P16) e confinamento da recuperação ao escopo de documentos (P17) — com wiki/vector stores em memória povoados com fontes distintas, verificando que todo item de contexto pertence ao escopo e que escopo vazio equivale à base inteira.
- **Uso de mocks em PBT**: para propriedades que tocam dependências externas apenas para exercitar a lógica (P4, P6, P10, P11, P12, P13), usar mocks/spies determinísticos (FileStore, EmbeddingProvider, VectorStore, WikiStore, LlmProvider) para manter as 100+ iterações rápidas e baratas. A lógica testada é do nosso código (orquestração de ingestão, decisão de fallback, montagem de citações, reparo de integridade), não do serviço externo. Para P6, a compilação de conhecimento é mockada com um WikiStore em memória que suporta snapshot/restore, permitindo verificar o rollback atômico das duas camadas. Para P14, gera-se estados arbitrários de wiki (páginas com cross-links, alguns quebrados, entradas de índice faltantes) sobre um WikiStore em memória.

### Testes de exemplo e de estado (unitários/UI)

Focados em casos determinísticos e comportamento de interface, sem varredura de espaço de entrada:

- **UI**: campo de entrada de chat (R5.1), renderização de pergunta→resposta (R5.2), indicador de processamento (R5.3), nova conversa preserva as anteriores (R5.4, R5.10), exibição de referências (R5.5), diálogo de confirmação de remoção (R4.2), atualização da lista após remoção (R4.4), botão de reprocessar apenas em falha (R4.5), status "em processamento"/"indexado" (R2.4, R2.5), mensagem de falha de upload (R6.1).
- **UI — sidebar de conversas (Funcionalidade C)**: renderização da lista de conversas com título e data (R5.6), reabertura de uma conversa carregando o histórico (R5.8), título provisório vs. derivado da 1ª pergunta (R5.9); e **seletor de escopo** enviando `document_ids` na pergunta (R5.11).
- **UI — navegação da wiki (Funcionalidade B)**: listagem de páginas por título/tópico (R8.1), abertura de página com conteúdo (R8.2), relacionados navegáveis que abrem a página-alvo (R8.3, R8.4) e estado de wiki vazia (R8.5).
- **Casos determinísticos**: base vazia → orientação para enviar arquivos (R3.10), falha/timeout da LLM com mensagem e sugestão (R3.6, R6.2), timeout de requisição de chat (R6.3), timeout de ingestão de 60s com etapa lenta simulada (R2.9), registro de log em erro tratável com logger mock (R6.4).

### Testes de integração

Para I/O real e dependências externas, com 1 a 3 exemplos representativos (não varredura):

- Persistência e remoção de arquivos no FileStore (R1.1, R4.3).
- Extração de texto por formato (PDF, DOCX, TXT, Markdown, CSV) com arquivos-amostra, dentro do orçamento de tempo (R2.1, R1.10).
- Compilação de conhecimento fim-a-fim com LLM mock: um documento gera/atualiza página(s) de wiki, o `index.md` recebe a entrada correspondente e o `log.md` registra a operação de Ingest (R2.1–R2.3).
- Geração de embeddings e gravação/consulta na Base_de_Conhecimento (fallback) com contagem correta por documento (R2.3).
- Fluxo híbrido fim-a-fim com LLM mock rápida: (a) caminho primário respondendo a partir de páginas de wiki com citações do tipo `wiki_page`; (b) caminho de fallback (wiki insuficiente) respondendo a partir de chunks com citações do tipo `chunk`, ambos dentro do prazo (R3.4, R3.5).
- Remoção de documento em base com páginas de fonte única e de múltiplas fontes: verifica purga de chunks, remoção de página de fonte única e atualização de página multi-fonte (R2.7).
- **Chat com escopo de documentos (Funcionalidade A)**: fluxo híbrido fim-a-fim com escopo — a recuperação restrita retorna apenas páginas/chunks dentro do escopo, e escopo sem contexto suficiente resulta em "sem informação suficiente" sem chamada à LLM (R3.12–R3.15); inclui o repasse do filtro `document_ids` ao `VectorStore.search`.
- **Persistência de sessões (Funcionalidade C)**: `new_session` grava a sessão, `ask` define o título na 1ª pergunta e atualiza `updated_at`, e `list_sessions`/`GET /chat/sessions` retorna as até 50 mais recentes ordenadas; reabrir por `GET /chat/sessions/{id}/messages` recupera o histórico (R5.6–R5.10).
- **Endpoint de detalhe da wiki (Funcionalidade B)**: `GET /wiki/pages/{id}` resolve os relacionados em `{page_id, title, topic}` a partir dos `related_page_ids` (R8.3).

### Smoke tests

- Conjunto de formatos suportados contém pdf, docx, txt, md, csv (R1.10).
- Inicialização dos serviços com configuração válida (WikiStore com `wiki/`+`index.md`+`log.md`, base vetorial de fallback e provedores acessíveis).
- Lint sobre uma wiki íntegra retorna um relatório sem correções (integridade preservada).
