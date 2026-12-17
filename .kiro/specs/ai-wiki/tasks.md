# Implementation Plan: IA Wiki

## Overview

Este plano converte o design híbrido "núcleo LLM Wiki + fallback RAG vetorial" em uma
série de tarefas de codificação incrementais em **Python 3.11+ / FastAPI** no backend e
**React** no front-end, conforme a stack definida no design. A construção segue uma ordem
orientada a testes: primeiro os modelos de dados, provedores plugáveis e stores
(fundações), depois os serviços (Upload, Ingestão, Chat), em seguida os endpoints REST e,
por fim, a SPA React. Cada tarefa se apoia nas anteriores e termina integrada, sem código
órfão.

Os testes baseados em propriedades usam **Hypothesis** (mínimo de 100 iterações por
propriedade) e cada teste referencia sua propriedade de design pela convenção de comentário
`Feature: ai-wiki, Property {N}: {texto da propriedade}`. Testes de exemplo, integração e
smoke complementam a cobertura conforme a Testing Strategy do design.

## Tasks

- [x] 1. Configurar estrutura do projeto e fundações
  - [x] 1.1 Criar esqueleto do backend Python/FastAPI e ferramentas de teste
    - Criar a estrutura de diretórios (`app/`, `app/models/`, `app/providers/`, `app/stores/`, `app/services/`, `app/api/`, `tests/`)
    - Configurar `pyproject.toml`/`requirements.txt` com FastAPI, SQLAlchemy, ChromaDB, pypdf, python-docx, pytest e Hypothesis
    - Configurar o esqueleto de layout de armazenamento local (`storage/raw/`, `storage/wiki/pages/`, `storage/wiki/index.md`, `storage/wiki/log.md`)
    - Configurar pytest e Hypothesis (perfil com mínimo de 100 iterações)
    - _Requirements: 1.1, 2.1_

  - [x] 1.2 Definir constantes e enums centrais do domínio
    - Definir `SUPPORTED_TYPES`, `MAX_FILES_PER_BATCH`, `MAX_FILENAME_LENGTH`, `MAX_FILE_SIZE_BYTES`, `MAX_CHUNK_CHARS`, `INGESTION_TIMEOUT_SECONDS`, `SIMILARITY_THRESHOLD`, `TOP_K`, limites de chat
    - Definir enums `DocumentStatus`, `CompileAction`, `OperationType`, `ChatRole`, `SourceKind`
    - _Requirements: 1.10, 2.2, 3.1, 3.2, 3.8_

  - [x] 1.3 Escrever smoke test do conjunto de formatos suportados
    - Verificar que `SUPPORTED_TYPES` contém pdf, docx, txt, md, csv
    - _Requirements: 1.10_

- [x] 2. Implementar modelos de dados e camada de persistência de metadados
  - [x] 2.1 Implementar modelos de dados centrais e schema SQLite
    - Definir `Document`, `WikiPage`, `WikiIndexEntry`/`WikiIndex`, `OperationLogEntry`, `ChunkRecord`, `ChatSession`, `ChatMessage`, `SourceReference` com validação
    - Definir os modelos SQLAlchemy e o schema das tabelas `documents`, `wiki_pages`, `chat_messages`
    - Implementar serialização/desserialização de `SourceReference` e da listagem de documentos
    - _Requirements: 4.1, 3.5, 2.4_

  - [x] 2.2 Escrever teste de propriedade para completude da listagem de Documentos
    - **Property 16: Completude da listagem de Documentos**
    - **Validates: Requirements 4.1**

  - [x] 2.3 Escrever teste de propriedade para referências de origem
    - **Property 11: Referências de origem correspondem às fontes efetivamente usadas**
    - **Validates: Requirements 3.5**
    - Cobre a serialização de `SourceReference` (kind wiki_page vs chunk); a montagem completa é reexercitada na tarefa do Servico_Chat

- [x] 3. Implementar provedores plugáveis e o FileStore
  - [x] 3.1 Definir interfaces `LlmProvider` e `EmbeddingProvider`
    - Definir a interface abstrata `LlmProvider` (compilar conhecimento + gerar resposta)
    - Definir a interface abstrata `EmbeddingProvider` (gerar embedding de texto)
    - Fornecer implementações fake/determinísticas para uso em testes
    - _Requirements: 2.2, 2.3, 3.4_

  - [x] 3.2 Implementar a interface `FileStore` com backend de sistema de arquivos local
    - Implementar persistência imutável em `storage/raw/`, leitura e remoção por documento
    - Sinalizar falha de armazenamento de forma que o chamador possa isolar o arquivo afetado
    - _Requirements: 1.1, 4.3, 2.1_

- [x] 4. Implementar o Servico_Upload
  - [x] 4.1 Implementar validação de arquivo por precedência e limite de lote
    - Implementar `validate_file` na ordem formato → nome → tamanho, com mensagem específica por regra
    - Implementar a verificação de tamanho de lote (1..20) antes do processamento individual
    - _Requirements: 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.10_

  - [x] 4.2 Escrever teste de propriedade para validação por precedência
    - **Property 1: Validação de arquivo por precedência**
    - **Validates: Requirements 1.4, 1.5, 1.6, 1.7**

  - [x] 4.3 Escrever teste de propriedade para limite de tamanho do lote
    - **Property 2: Limite de tamanho do lote**
    - **Validates: Requirements 1.2, 1.3**

  - [x] 4.4 Implementar `upload_batch` com processamento independente por arquivo
    - Processar cada arquivo isoladamente, persistir os válidos via FileStore, registrar metadados com status `em processamento` e enfileirar a ingestão
    - Em falha de armazenamento, rejeitar apenas o arquivo afetado sem gravar metadados; agregar `UploadResultItem` por arquivo
    - _Requirements: 1.1, 1.8, 1.9, 2.4_

  - [x] 4.5 Escrever teste de propriedade para independência de resultados por arquivo
    - **Property 3: Independência e correspondência dos resultados por arquivo**
    - **Validates: Requirements 1.8**

  - [x] 4.6 Escrever teste de propriedade para isolamento de falha de armazenamento
    - **Property 4: Isolamento de falha de armazenamento** (FileStore mock que falha em subconjunto)
    - **Validates: Requirements 1.9**

- [x] 5. Checkpoint - Garantir que os testes passam
  - Garantir que todos os testes passam; perguntar ao usuário se surgirem dúvidas.

- [x] 6. Implementar a Base_de_Conhecimento_Wiki (WikiStore) — núcleo
  - [x] 6.1 Implementar CRUD de páginas, índice e log append-only
    - Implementar `create_page`, `update_page`, `get_page` gravando Markdown em `wiki/pages/` e mantendo entradas em `index.md`
    - Implementar `append_log` (append-only em `log.md`) e `is_empty`
    - _Requirements: 2.2, 2.3, 7.1, 7.2, 7.3_

  - [x] 6.2 Implementar snapshot/restore e remoção de conteúdo derivado
    - Implementar `snapshot`/`restore` do estado completo da wiki (páginas, índice, log) para o rollback atômico da ingestão
    - Implementar `remove_document_content`: remover páginas de fonte única e atualizar `source_document_ids` de páginas multi-fonte, atualizando índice e log
    - _Requirements: 2.7, 2.8, 2.10_

  - [x] 6.3 Implementar `search_pages` (recuperação primária)
    - Selecionar páginas relevantes via índice + similaridade sobre títulos/tópicos, sinalizando insuficiência quando aplicável
    - _Requirements: 3.1_

  - [x] 6.4 Implementar a operação de Lint com auto-correção idempotente
    - Detectar e corrigir cross-links quebrados, entradas ausentes no índice e cross-refs desatualizados; reportar problemas remanescentes em `LintReport`
    - Garantir idempotência e registrar a operação no log
    - _Requirements: 7.4, 7.5, 7.6_

  - [x] 6.5 Escrever teste de propriedade para integridade da wiki após Lint
    - **Property 14: Integridade da wiki após Lint** (inclui idempotência, sobre WikiStore em memória)
    - **Validates: Requirements 2.1, 2.2, 2.3**

  - [x] 6.6 Escrever teste de propriedade para remoção de conteúdo de wiki derivado
    - **Property 7: Remoção de um Documento purga chunks e conteúdo de wiki derivado** (parte wiki)
    - **Validates: Requirements 2.7**
    - A parte de chunks é reexercitada na tarefa da Base_de_Conhecimento

  - [x] 6.7 Escrever smoke test de Lint sobre wiki íntegra
    - Lint sobre uma wiki íntegra retorna relatório sem correções
    - _Requirements: 7.6_

- [x] 7. Implementar a Base_de_Conhecimento (fallback vetorial)
  - [x] 7.1 Implementar `VectorStore` sobre ChromaDB com metadado `document_id`
    - Implementar `add_chunks`, `delete_by_document`, `is_empty`
    - _Requirements: 2.2, 2.7, 3.10_

  - [x] 7.2 Implementar `search` com threshold 0.7 e corte top-5 ordenado
    - Retornar no máximo 5 chunks com score ≥ 0.7 ordenados por score decrescente; lista vazia quando nenhum elegível
    - _Requirements: 3.1_

  - [x] 7.3 Escrever teste de propriedade para recuperação por similaridade
    - **Property 8: Recuperação por similaridade (threshold, top-5 e ordenação)**
    - **Validates: Requirements 3.1**

- [x] 8. Implementar o Servico_Ingestao — compilação de conhecimento + fallback
  - [x] 8.1 Implementar extração de texto por formato e chunking
    - Implementar `extract_text` (pypdf, python-docx, leitura direta, parser md/csv) e `chunk_text` (fragmentos ≤ 1000 chars sem perda de conteúdo)
    - Tratar texto vazio / falha de extração como caminho de falha
    - _Requirements: 2.1, 2.2, 2.6_

  - [x] 8.2 Escrever teste de propriedade para invariante de chunking
    - **Property 5: Invariante de chunking e cobertura**
    - **Validates: Requirements 2.2**

  - [x] 8.3 Implementar `compile_knowledge` (invocação da LLM para páginas de wiki)
    - Invocar `LlmProvider` para criar/atualizar páginas, fortalecer cross-links ou registrar contradição; delegar gravação/índice/log ao WikiStore
    - _Requirements: 2.2, 2.3, 7.2_

  - [x] 8.4 Implementar `ingest` com timeout de 60s e rollback atômico das duas camadas
    - Orquestrar extração → snapshot da wiki → compilação → chunking + embeddings → gravação, sob timeout de 60s
    - Em qualquer falha (extração vazia, compilação, embedding, gravação, timeout): restaurar snapshot da wiki, `delete_by_document` no fallback e status `falha no processamento` com motivo
    - Em sucesso total: status `indexado` com contagem de chunks
    - _Requirements: 2.1, 2.3, 2.6, 2.8, 2.9, 2.10_

  - [x] 8.5 Escrever teste de propriedade para atomicidade da ingestão (wiki + fallback)
    - **Property 6: Atomicidade e consistência da ingestão (wiki + fallback)** (provedores/stores mock que falham; WikiStore em memória com snapshot/restore)
    - **Validates: Requirements 2.6, 2.8, 2.10**

  - [x] 8.6 Escrever teste de exemplo para timeout de ingestão de 60s
    - Etapa lenta simulada dispara rollback e status de falha com motivo de tempo limite
    - _Requirements: 2.9_

  - [x] 8.7 Implementar `reprocess` e `remove_document`
    - `reprocess`: limpar resíduo anterior (páginas e chunks) e reiniciar a ingestão de documento em falha
    - `remove_document`: `delete_by_document` no fallback + `remove_document_content` no WikiStore
    - _Requirements: 4.5, 2.7_

  - [x] 8.8 Escrever teste de propriedade para remoção purgando chunks do fallback
    - **Property 7: Remoção de um Documento purga chunks e conteúdo de wiki derivado** (parte chunks/fallback)
    - **Validates: Requirements 2.7**

- [x] 9. Checkpoint - Garantir que os testes passam
  - Garantir que todos os testes passam; perguntar ao usuário se surgirem dúvidas.

- [x] 10. Implementar o Servico_Chat — query híbrida
  - [x] 10.1 Implementar sessões e janela de histórico de 50 mensagens
    - Implementar `new_session`, `get_history` e persistência de mensagens com poda para as 50 mais recentes em ordem cronológica
    - _Requirements: 3.8, 3.9, 5.4_

  - [x] 10.2 Escrever teste de propriedade para janela de histórico
    - **Property 15: Janela de histórico das 50 mensagens mais recentes**
    - **Validates: Requirements 3.8, 3.9**

  - [x] 10.3 Implementar validação de comprimento e verificação de base vazia
    - Validar comprimento (1..2000) preservando histórico em caso inválido; detectar base vazia (sem páginas de wiki nem chunks) antes de recuperar
    - _Requirements: 3.2, 3.10_

  - [x] 10.4 Escrever teste de propriedade para validação de comprimento da pergunta
    - **Property 9: Validação de comprimento da pergunta com preservação de histórico**
    - **Validates: Requirements 3.2**

  - [x] 10.5 Implementar recuperação primária por wiki com fallback determinístico
    - Recuperar páginas de wiki; acionar fallback vetorial se e somente se a wiki for insuficiente; indicar "sem informação suficiente" quando nenhum chunk ≥ 0.7 e não invocar a LLM
    - _Requirements: 3.1, 3.7_

  - [x] 10.6 Escrever teste de propriedade para seleção de fallback
    - **Property 13: Seleção de fallback** (spy no VectorStore)
    - **Validates: Requirements 3.1, 3.7**

  - [x] 10.7 Escrever teste de propriedade para informação insuficiente após fallback
    - **Property 12: Informação insuficiente quando o fallback não encontra Chunk relevante**
    - **Validates: Requirements 3.7**

  - [x] 10.8 Implementar `ask` completo: contexto, geração com timeout e citações
    - Montar contexto (páginas de wiki ou chunks) + histórico, invocar LLM sob timeout de 30s (requisição total 60s), montar `SourceReference` correspondentes à origem e persistir
    - Tratar falha/timeout da LLM com mensagem preservando o histórico
    - _Requirements: 3.3, 3.4, 3.5, 3.6, 6.2, 6.3_

  - [x] 10.9 Escrever teste de propriedade para contexto fornecido à LLM
    - **Property 10: Contexto fornecido à LLM contém os Chunks recuperados** (LLM mock)
    - **Validates: Requirements 3.3**

  - [x] 10.10 Escrever teste de propriedade para referências de origem (montagem completa)
    - **Property 11: Referências de origem correspondem às fontes efetivamente usadas** (caminhos wiki e fallback)
    - **Validates: Requirements 3.5**

  - [x] 10.11 Escrever testes de exemplo para casos determinísticos do chat
    - Base vazia orienta envio de arquivos; falha/timeout da LLM sugere nova tentativa; timeout de requisição de 60s
    - _Requirements: 3.10, 6.2, 6.3_

- [x] 11. Implementar logging central de erros
  - [x] 11.1 Implementar logger central e integrá-lo a upload, ingestão e chat
    - Registrar todo erro tratável com contexto estruturado (documento/sessão, tipo, mensagem); mensagens amigáveis ao usuário, detalhes só no log
    - _Requirements: 6.4_

  - [x] 11.2 Escrever teste de exemplo para registro de erro tratável
    - Verificar registro com logger mock em um erro tratável
    - _Requirements: 6.4_

- [x] 12. Implementar endpoints REST da API (FastAPI)
  - [x] 12.1 Implementar endpoints de documentos
    - `POST /documents` (upload em lote), `GET /documents` (lista com metadados+status), `DELETE /documents/{id}`, `POST /documents/{id}/reprocess`, `GET /documents/{id}/status`
    - Fiar Servico_Upload e Servico_Ingestao; retornar `UploadBatchResponse`
    - _Requirements: 1.1, 2.4, 2.5, 4.1, 4.3, 4.5_

  - [x] 12.2 Implementar endpoints de chat
    - `POST /chat/sessions`, `POST /chat/sessions/{id}/messages` (query híbrida), `GET /chat/sessions/{id}/messages`
    - Fiar o Servico_Chat e mapear os status de `ChatResponse` para respostas HTTP
    - _Requirements: 3.1, 3.2, 3.5, 3.6, 3.7, 3.8, 5.2, 5.4_

  - [x] 12.3 Implementar endpoints de wiki
    - `GET /wiki/pages`, `GET /wiki/pages/{id}`, `POST /wiki/lint`
    - Fiar o WikiStore
    - _Requirements: 3.5, 7.4, 7.6_

  - [x] 12.4 Escrever testes de integração fim-a-fim do backend
    - Compilação de conhecimento com LLM mock (página + entrada de índice + log); fluxo híbrido nos dois caminhos (wiki e fallback) com citações; remoção de documento de fonte única e multi-fonte; extração por formato
    - _Requirements: 2.1, 2.2, 2.3, 2.7, 3.4, 3.5_

- [x] 13. Checkpoint - Garantir que os testes passam
  - Garantir que todos os testes passam; perguntar ao usuário se surgirem dúvidas.

- [x] 14. Implementar a SPA React — gerenciamento de documentos
  - [x] 14.1 Implementar o scaffold da SPA e o cliente da API REST
    - Configurar o projeto React e um cliente HTTP para os endpoints do backend
    - _Requirements: 4.1_

  - [x] 14.2 Implementar upload e lista de documentos com status por polling
    - Componente de upload (seleção múltipla) e lista com nome, tipo, tamanho, data de envio e status; polling em `GET /documents` enquanto houver `em processamento`
    - Exibir mensagem de falha de upload
    - _Requirements: 1.1, 2.4, 2.5, 4.1, 6.1_

  - [x] 14.3 Implementar remoção com confirmação e reprocessamento
    - Diálogo de confirmação de remoção, atualização da lista após remoção, botão de reprocessar visível apenas em status de falha
    - _Requirements: 4.2, 4.3, 4.4, 4.5_

  - [x] 14.4 Escrever testes de UI para gerenciamento de documentos
    - Diálogo de confirmação, atualização pós-remoção, botão de reprocessar só em falha, exibição de status, mensagem de falha de upload
    - _Requirements: 4.2, 4.4, 4.5, 2.4, 2.5, 6.1_

- [x] 15. Implementar a SPA React — interface de chat
  - [x] 15.1 Implementar a UI de chat com histórico, indicador e nova sessão
    - Campo de entrada, renderização de pergunta→resposta, indicador de "processando", botão de nova sessão que limpa o histórico exibido
    - _Requirements: 5.1, 5.2, 5.3, 5.4_

  - [x] 15.2 Implementar exibição de referências de origem
    - Exibir referências junto à resposta indicando origem (Pagina_Wiki ou Fallback_Vetorial via SourceKind)
    - _Requirements: 5.5_

  - [x] 15.3 Escrever testes de UI para a interface de chat
    - Campo de entrada, renderização pergunta→resposta, indicador de processamento, nova sessão limpa histórico, exibição de referências
    - _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5_

- [x] 16. Checkpoint final - Garantir que os testes passam
  - Garantir que todos os testes passam; perguntar ao usuário se surgirem dúvidas.

- [x] 17. Estender a Base_de_Conhecimento (fallback) com filtro por Escopo_de_Documentos
  - [x] 17.1 Adicionar o parâmetro opcional `document_ids` ao `VectorStore.search`
    - Estender a assinatura para `search(query_embedding, document_ids: list[str] | None = None)`, mantendo o comportamento atual quando `document_ids` é ausente/vazio (base inteira)
    - Aplicar o filtro de metadado `document_id` (no ChromaDB, cláusula `where={"document_id": {"$in": document_ids}}`, análoga a `delete_by_document`; na implementação em memória, filtro equivalente antes do corte top-5), preservando threshold ≥ 0.7, corte top-5 e ordenação decrescente
    - _Requirements: 3.12, 3.13_

  - [x]* 17.2 Escrever teste de propriedade para recuperação por similaridade com escopo
    - **Property 8: Recuperação por similaridade (threshold, top-5 e ordenação)** reexercitada sob filtro de `document_ids` (escopo restringe candidatos antes do threshold/top-5; escopo vazio equivale à base inteira)
    - **Validates: Requirements 3.1, 3.12, 3.13**

- [x] 18. Implementar o Escopo_de_Documentos no Servico_Chat (recuperação híbrida confinada)
  - [x] 18.1 Confinar `retrieve_context` ao Escopo_de_Documentos
    - Aceitar `document_ids: list[str] | None`; quando não vazio, filtrar as páginas retornadas por `search_pages` às cujo `source_document_ids` intersecta o escopo e repassar os mesmos ids ao `VectorStore.search`; quando ausente/vazio, considerar a base inteira (comportamento preservado)
    - _Requirements: 3.12, 3.13_

  - [x] 18.2 Propagar o escopo em `ask` e confinar citações e sinalização de insuficiência
    - Aceitar `document_ids` em `ask` e repassá-lo a `retrieve_context`; garantir que as `SourceReference` refletem apenas fontes efetivamente usadas dentro do escopo; quando o escopo não produz contexto suficiente (nem wiki intersectada nem chunks ≥ 0.7), sinalizar "sem informação suficiente" sem invocar a LLM
    - _Requirements: 3.14, 3.15_

  - [x]* 18.3 Escrever teste de propriedade para confinamento da recuperação ao escopo
    - **Property 17: Confinamento da recuperação ao Escopo_de_Documentos** (Hypothesis, ≥100 iterações; wiki/vector stores em memória povoados com fontes distintas; todo item de contexto/citação pertence ao escopo; escopo vazio equivale à base inteira)
    - **Validates: Requirements 3.12, 3.13, 3.15**

  - [x]* 18.4 Escrever teste de exemplo para escopo sem contexto suficiente
    - Escopo restrito cuja recuperação não produz contexto resulta em "sem informação suficiente" sem chamada à LLM (reutiliza o caminho da Property 12)
    - _Requirements: 3.14_

- [x] 19. Persistir e listar Sessoes_de_Chat (sidebar de conversas)
  - [x] 19.1 Criar a tabela `chat_sessions` e o `ChatSessionORM`
    - Definir o modelo SQLAlchemy `ChatSessionORM` (`id`, `title`, `created_at`, `updated_at`) com índice em `updated_at` e criar a tabela `chat_sessions`; definir `MAX_LISTED_SESSIONS = 50` e `MAX_SESSION_TITLE_CHARS = 60` e o modelo `SessionSummary`
    - _Requirements: 5.6, 5.7, 5.9_

  - [x] 19.2 Persistir sessão em `new_session` e derivar título na primeira pergunta
    - `new_session` grava uma linha em `chat_sessions` com título provisório e retorna o id; `ask`, na primeira pergunta da sessão, define o título derivado da pergunta truncado a `MAX_SESSION_TITLE_CHARS` (60) e atualiza `updated_at` a cada resposta bem-sucedida
    - _Requirements: 5.4, 5.9, 5.10_

  - [x] 19.3 Implementar `list_sessions` e `get_session`
    - `list_sessions` retorna até `MAX_LISTED_SESSIONS` (50) `SessionSummary` ordenados por `updated_at` decrescente; `get_session` retorna os metadados de uma sessão persistida (título/datas)
    - _Requirements: 5.6, 5.7_

  - [x]* 19.4 Escrever teste de exemplo para derivação de título e listagem ordenada
    - Título provisório antes da 1ª pergunta e título derivado (truncado a 60) após; `list_sessions` limita a 50 e ordena por `updated_at` decrescente; nova conversa não remove nem torna inacessíveis as anteriores
    - _Requirements: 5.6, 5.7, 5.9, 5.10_

- [x] 20. Estender os endpoints REST para as novas funcionalidades
  - [x] 20.1 Aceitar `document_ids` opcional em `POST /chat/sessions/{id}/messages`
    - Adicionar o campo opcional `document_ids: list[str]` ao corpo da requisição (além de `question`), repassá-lo a `Servico_Chat.ask`; corpo sem o campo mantém o comportamento atual (base inteira), sem quebrar clientes existentes
    - _Requirements: 3.12, 3.13_

  - [x] 20.2 Implementar `GET /chat/sessions`
    - Retornar as até 50 sessões mais recentes como `{session_id, title, created_at, updated_at}` ordenadas por `updated_at` decrescente, fiando `Servico_Chat.list_sessions`
    - _Requirements: 5.6, 5.7_

  - [x] 20.3 Resolver os relacionados em `GET /wiki/pages/{id}`
    - Resolver `related_page_ids` para uma lista `related` de `{page_id, title, topic}` (em vez de apenas ids), consultando o WikiStore/índice para título e tópico de cada relacionado
    - _Requirements: 8.3_

  - [x]* 20.4 Escrever testes de integração para os endpoints estendidos
    - `POST /chat/sessions/{id}/messages` com e sem `document_ids` (escopo confinado vs. base inteira); `GET /chat/sessions` retornando a lista ordenada e limitada; `GET /wiki/pages/{id}` resolvendo `related` em `{page_id, title, topic}`
    - _Requirements: 3.12, 5.6, 5.7, 8.3_

- [x] 21. Implementar a área de Wiki na SPA React (navegação de páginas)
  - [x] 21.1 Adicionar a aba/área de Wiki com índice e detalhe de página
    - Adicionar a pill de navegação "Wiki"; painel de índice listando as páginas (título/tópico) via `GET /wiki/pages`; ao selecionar, carregar `GET /wiki/pages/{id}` e renderizar o Markdown curado; exibir estado de wiki vazia quando não há páginas
    - _Requirements: 8.1, 8.2, 8.5_

  - [x] 21.2 Renderizar relacionados navegáveis (Cross_Links)
    - Exibir a seção de relacionados como chips/links navegáveis usando `{page_id, title, topic}`; clicar em um relacionado abre a página-alvo e seus próprios relacionados; área somente leitura (sem edição de relações)
    - _Requirements: 8.3, 8.4, 8.6_

  - [x]* 21.3 Escrever testes de UI para a navegação da wiki
    - Listagem por título/tópico, abertura de página com conteúdo, relacionados navegáveis que abrem a página-alvo, estado de wiki vazia
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.5_

- [x] 22. Implementar a sidebar de conversas e o seletor de escopo na SPA React
  - [x] 22.1 Implementar a barra lateral de conversas
    - Card lateral listando as conversas via `GET /chat/sessions` (título + data), item ativo realçado; clicar reabre a conversa carregando o histórico via `GET /chat/sessions/{id}/messages`; botão de nova conversa (`POST /chat/sessions`) sem remover nem esconder as anteriores; reordenação ao receber novas mensagens; título provisório substituído pelo derivado após a 1ª pergunta
    - _Requirements: 5.6, 5.7, 5.8, 5.9, 5.10_

  - [x] 22.2 Implementar o seletor de Escopo_de_Documentos no chat
    - Controle de seleção múltipla (chips/pills) para escolher um ou mais Documentos; enviar a seleção no campo `document_ids` de `POST /chat/sessions/{id}/messages`; sem seleção, a consulta usa a base inteira
    - _Requirements: 5.11_

  - [x]* 22.3 Escrever testes de UI para sidebar de conversas e seletor de escopo
    - Renderização da lista com título e data; reabertura carregando histórico; título provisório vs. derivado da 1ª pergunta; nova conversa preserva as anteriores; seletor enviando `document_ids` na pergunta
    - _Requirements: 5.6, 5.8, 5.9, 5.10, 5.11_

- [x] 23. Checkpoint final (novas funcionalidades) - Garantir que os testes passam
  - Garantir que todos os testes passam; perguntar ao usuário se surgirem dúvidas.

## Notes

- Tarefas marcadas com `*` são opcionais (testes) e podem ser puladas para um MVP mais rápido; as tarefas de implementação principal nunca são opcionais.
- Cada tarefa referencia requisitos específicos para rastreabilidade.
- Os checkpoints garantem validação incremental ao longo da construção.
- Os testes de propriedade (Hypothesis, ≥100 iterações) validam as 17 propriedades de correção; cada teste referencia sua propriedade pela convenção `Feature: ai-wiki, Property N: ...`.
- Testes de exemplo, integração e smoke complementam os testes de propriedade conforme a Testing Strategy do design.
- A ordem prioriza fundações (modelos, provedores, stores) antes de serviços, endpoints e UI, com montagem incremental orientada a testes.
- As tarefas 17–23 cobrem as três novas funcionalidades sobre a base já implementada (tarefas 1–16): escopo de documentos no chat (R3.12–R3.15, Property 17), navegação por relacionamentos da wiki (R8) e sidebar de conversas persistidas (R5.6–R5.11), abrangendo backend e front-end com seus testes.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2", "1.3"] },
    { "id": 2, "tasks": ["2.1", "3.1", "3.2"] },
    { "id": 3, "tasks": ["2.2", "2.3", "4.1", "6.1", "7.1"] },
    { "id": 4, "tasks": ["4.2", "4.3", "6.2", "6.3", "6.4", "7.2"] },
    { "id": 5, "tasks": ["4.4", "6.5", "6.6", "6.7", "7.3", "8.1", "8.3"] },
    { "id": 6, "tasks": ["4.5", "4.6", "8.2", "8.4"] },
    { "id": 7, "tasks": ["8.5", "8.6", "8.7", "10.1"] },
    { "id": 8, "tasks": ["8.8", "10.2", "10.3", "10.5"] },
    { "id": 9, "tasks": ["10.4", "10.6", "10.7", "10.8", "11.1"] },
    { "id": 10, "tasks": ["10.9", "10.10", "10.11", "11.2", "12.1", "12.2", "12.3"] },
    { "id": 11, "tasks": ["12.4", "14.1"] },
    { "id": 12, "tasks": ["14.2", "14.3", "15.1", "15.2"] },
    { "id": 13, "tasks": ["14.4", "15.3"] },
    { "id": 14, "tasks": ["17.1", "19.1", "20.3"] },
    { "id": 15, "tasks": ["17.2", "18.1", "19.2", "19.3"] },
    { "id": 16, "tasks": ["18.2", "19.4"] },
    { "id": 17, "tasks": ["18.3", "18.4", "20.1", "20.2"] },
    { "id": 18, "tasks": ["20.4", "21.1", "22.1", "22.2"] },
    { "id": 19, "tasks": ["21.2"] },
    { "id": 20, "tasks": ["21.3", "22.3"] }
  ]
}
```
