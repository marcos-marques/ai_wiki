# Requirements Document

## Introduction

O projeto **IA Wiki** é uma aplicação web que permite aos usuários construir uma base de conhecimento própria a partir do upload de arquivos de diversos tipos (documentos, textos, planilhas, etc.) e, em seguida, interagir com esse conhecimento por meio de uma interface de chat.

O sistema adota uma arquitetura **híbrida de conhecimento**. Durante a ingestão, em vez de apenas fragmentar e vetorizar texto bruto, o modelo de linguagem (LLM) **compila e atualiza** páginas de conhecimento curadas em Markdown — o **núcleo** do sistema. Cada nova fonte pode criar uma página nova, atualizar páginas existentes, fortalecer referências cruzadas (cross-links) entre páginas ou registrar contradições em relação ao conhecimento já compilado, mantendo um índice global e um log de operações. As fontes brutas originais são preservadas de forma imutável.

Complementarmente, uma camada de **Geração Aumentada por Recuperação (RAG)** sobre busca vetorial por similaridade permanece disponível como **apoio (fallback)**: ela é acionada apenas quando a recuperação a partir das páginas de wiki não encontra conteúdo suficiente para responder a uma pergunta. Dessa forma, o esforço de raciocínio se concentra no momento da ingestão (conhecimento pré-digerido e interligado), enquanto o fallback vetorial garante cobertura para tópicos ainda não compilados em página.

A ideia é inspirada em abordagens de "LLM Wiki" (referências: [Build your own AI-powered wiki](https://blog.devgenius.io/build-your-own-ai-powered-wiki-with-obsidian-karpathy-llm-wiki-ollama-beba1cbbd2bc), [Data Science Dojo - LLM Wiki Tutorial](https://datasciencedojo.com/blog/llm-wiki-tutorial/) e [Nous Research - Research LLM Wiki](https://hermes-agent.nousresearch.com/docs/user-guide/skills/bundled/research/research-llm-wiki)) e inspirada na implementação de referência [Karpathy LLM Wiki](https://github.com/Astro-Han/karpathy-llm-wiki), em que o conteúdo carregado pelo usuário é compilado em uma wiki consultável pelo modelo.

O sistema é composto pelas seguintes capacidades centrais:
1. Upload de arquivos de múltiplos tipos por uma interface web.
2. Ingestão que compila o conteúdo dos documentos em páginas de wiki curadas (núcleo) e, adicionalmente, produz fragmentos/embeddings de fallback.
3. Manutenção da integridade da wiki (índice global, cross-links e log de operações), com verificação e auto-correção.
4. Chat de perguntas e respostas fundamentado (grounded), com recuperação híbrida: páginas de wiki como via primária e fallback vetorial (RAG).
5. Interface web para gerenciar arquivos e conversar com a base.

## Glossary

- **IA_Wiki**: O sistema completo descrito neste documento, composto pela interface web, o serviço de ingestão e o serviço de chat.
- **Interface_Web**: O componente de front-end que permite ao usuário fazer upload de arquivos, visualizar documentos e interagir com o chat.
- **Servico_Upload**: O componente responsável por receber, validar e armazenar os arquivos enviados pelo usuário.
- **Servico_Ingestao**: O componente responsável por extrair texto dos arquivos, compilar o conhecimento em páginas de wiki (criar/atualizar Pagina_Wiki, manter Indice_Wiki e Cross_Links, registrar no Log_de_Operacoes) e, adicionalmente, dividir o conteúdo em Chunks, gerar Embeddings e indexá-los no Fallback_Vetorial.
- **Pagina_Wiki**: Uma página de conhecimento curada em Markdown, compilada pela LLM por tópico, que consolida e reconcilia o conhecimento extraído de uma ou mais Fontes_Brutas. Constitui o núcleo consultável do sistema.
- **Indice_Wiki**: O índice global da wiki (arquivo `index.md`) que contém uma entrada para cada Pagina_Wiki existente, funcionando como sumário de navegação.
- **Log_de_Operacoes**: O registro append-only (arquivo `log.md`) que documenta, em ordem cronológica, as operações realizadas sobre a wiki (ingestão, atualização e lint).
- **Cross_Link**: Uma referência cruzada entre Paginas_Wiki, que interliga tópicos relacionados dentro da wiki.
- **Fonte_Bruta**: O arquivo original enviado pelo usuário, preservado de forma imutável no diretório `raw/` após o armazenamento. Serve como origem rastreável do conhecimento compilado e dos Chunks.
- **Operacao_Lint**: A operação de verificação de integridade da wiki que detecta e corrige automaticamente Cross_Links quebrados, entradas ausentes no Indice_Wiki e referências cruzadas desatualizadas, reportando os problemas remanescentes.
- **Fallback_Vetorial**: A camada de apoio de recuperação baseada em armazenamento vetorial (Base_de_Conhecimento) que indexa os Chunks das Fontes_Brutas e é consultada apenas quando a recuperação por Paginas_Wiki é insuficiente.
- **Base_de_Conhecimento**: O repositório indexado (armazenamento vetorial) que contém os fragmentos de texto e seus embeddings, usado pelo Fallback_Vetorial para recuperação de contexto.
- **Servico_Chat**: O componente que recebe perguntas do usuário, recupera conteúdo relevante (primeiro de Paginas_Wiki, depois do Fallback_Vetorial) e gera respostas usando a LLM.
- **LLM**: O modelo de linguagem (Large Language Model) usado tanto para compilar o conhecimento em Paginas_Wiki na ingestão quanto para gerar as respostas do chat.
- **Embedding**: A representação vetorial numérica de um fragmento de texto, usada para busca por similaridade semântica.
- **Chunk**: Um fragmento de texto extraído de uma Fonte_Bruta, unidade básica de indexação e recuperação no Fallback_Vetorial.
- **RAG**: Geração Aumentada por Recuperação; técnica em que a LLM gera respostas com base em fragmentos recuperados da Base_de_Conhecimento.
- **Documento**: Um arquivo enviado pelo usuário e processado pelo sistema, do qual derivam a Fonte_Bruta, o conteúdo compilado em Paginas_Wiki e os Chunks de fallback.
- **Fonte_Suportada**: Um formato de arquivo aceito pelo sistema (ex.: PDF, DOCX, TXT, Markdown, CSV).
- **Sessao_de_Chat**: Uma conversa contínua entre o usuário e o Servico_Chat, com histórico de mensagens. É persistida e pode ser listada e reaberta posteriormente pela Interface_Web.
- **Escopo_de_Documentos**: Um conjunto opcional de Documentos selecionados pelo usuário no chat que restringe a recuperação híbrida (Paginas_Wiki e Fallback_Vetorial) a esses Documentos. Quando ausente (nenhuma seleção), a recuperação considera a base inteira, preservando o comportamento padrão.

## Requirements

### Requisito 1: Upload de Arquivos de Múltiplos Tipos

**User Story:** Como usuário, quero fazer upload de arquivos de diversos tipos pela interface web, para que esses arquivos passem a compor minha base de conhecimento.

#### Acceptance Criteria

1. WHEN o usuário seleciona de 1 a 20 arquivos e confirma o envio, THE Servico_Upload SHALL receber os arquivos e armazená-los de forma persistente.
2. IF o usuário confirma o envio sem nenhum arquivo selecionado, THEN THE Servico_Upload SHALL rejeitar a operação e retornar uma mensagem indicando que ao menos um arquivo deve ser selecionado.
3. IF o usuário confirma o envio de mais de 20 arquivos em uma única operação, THEN THE Servico_Upload SHALL rejeitar a operação e retornar uma mensagem indicando o limite máximo de 20 arquivos por operação.
4. WHEN um arquivo enviado corresponde a uma Fonte_Suportada e possui nome com no máximo 255 caracteres, THE Servico_Upload SHALL aceitar o arquivo e registrar seus metadados (nome, tipo, tamanho e data de envio).
5. IF um arquivo enviado não corresponde a nenhuma Fonte_Suportada, THEN THE Servico_Upload SHALL rejeitar o arquivo e retornar uma mensagem indicando os formatos aceitos.
6. IF o nome de um arquivo enviado excede 255 caracteres, THEN THE Servico_Upload SHALL rejeitar o arquivo e retornar uma mensagem indicando o limite de 255 caracteres para o nome.
7. IF um arquivo enviado excede o tamanho máximo permitido de 50 MB, THEN THE Servico_Upload SHALL rejeitar o arquivo e retornar uma mensagem indicando o limite de tamanho.
8. WHEN o usuário envia múltiplos arquivos em uma única operação, THE Servico_Upload SHALL processar cada arquivo de forma independente e reportar, para cada arquivo, o resultado individual como aceito ou rejeitado com o respectivo motivo.
9. IF a operação de armazenamento persistente de um arquivo falha, THEN THE Servico_Upload SHALL rejeitar esse arquivo, retornar uma mensagem indicando a falha no armazenamento e não registrar os metadados do arquivo afetado, mantendo o processamento dos demais arquivos da operação.
10. THE Servico_Upload SHALL suportar, no mínimo, os formatos PDF, DOCX, TXT, Markdown e CSV como Fonte_Suportada.

### Requisito 2: Ingestão e Compilação de Conhecimento

**User Story:** Como usuário, quero que meus arquivos enviados sejam compilados automaticamente em páginas de conhecimento curadas e também indexados como fallback, para que seu conteúdo fique disponível para consulta pelo chat.

#### Acceptance Criteria

1. WHEN um Documento é armazenado com sucesso pelo Servico_Upload, THE Servico_Ingestao SHALL preservar a Fonte_Bruta de forma imutável e extrair o conteúdo textual do Documento em até 60 segundos.
2. WHEN o conteúdo textual de um Documento é extraído, THE Servico_Ingestao SHALL invocar a LLM para criar ou atualizar uma ou mais Paginas_Wiki que consolidem o conhecimento extraído.
3. WHEN uma ou mais Paginas_Wiki são criadas ou atualizadas a partir de um Documento, THE Servico_Ingestao SHALL atualizar o Indice_Wiki, manter os Cross_Links entre as Paginas_Wiki afetadas e anexar uma entrada correspondente ao Log_de_Operacoes.
4. WHEN o conteúdo textual de um Documento é extraído, THE Servico_Ingestao SHALL dividir o conteúdo em Chunks de no máximo 1000 caracteres cada, gerar um Embedding para cada Chunk e armazená-los no Fallback_Vetorial.
5. WHILE um Documento está sendo processado, THE Interface_Web SHALL exibir o status de processamento do Documento como "em processamento".
6. WHEN a ingestão de um Documento é concluída com a compilação das Paginas_Wiki e a indexação dos Chunks de fallback, THE Interface_Web SHALL exibir o status do Documento como "indexado".
7. IF a extração de texto de um Documento falha ou o conteúdo textual extraído tem 0 caracteres, THEN THE Servico_Ingestao SHALL registrar o erro, preservar a Fonte_Bruta armazenada sem criar Chunks nem editar Paginas_Wiki e exibir o status do Documento como "falha no processamento" com uma indicação de erro do motivo da falha.
8. IF a compilação de conhecimento, a geração de qualquer Embedding ou o armazenamento no Fallback_Vetorial de um Documento falha, THEN THE Servico_Ingestao SHALL registrar o erro, reverter todas as edições de Pagina_Wiki e entradas de Log_de_Operacoes associadas ao Documento, descartar do Fallback_Vetorial todos os Chunks e Embeddings do Documento e exibir o status do Documento como "falha no processamento" com uma indicação de erro do motivo da falha.
9. IF o processamento de um Documento excede 60 segundos, THEN THE Servico_Ingestao SHALL interromper o processamento, reverter todas as edições de Pagina_Wiki e entradas de Log_de_Operacoes associadas ao Documento, descartar do Fallback_Vetorial todos os Chunks e Embeddings do Documento e exibir o status do Documento como "falha no processamento" com uma indicação de erro de tempo limite excedido.
10. WHEN a ingestão de um Documento resulta em status "falha no processamento", THE Servico_Ingestao SHALL garantir que nenhuma edição parcial de Pagina_Wiki e nenhum Chunk do Documento permaneça no sistema.

### Requisito 3: Chat com Recuperação Híbrida (Wiki + Fallback Vetorial)

**User Story:** Como usuário, quero fazer perguntas em linguagem natural sobre o conteúdo dos meus arquivos, para que eu obtenha respostas fundamentadas primeiro nas páginas de wiki curadas e, quando necessário, no fallback vetorial.

#### Acceptance Criteria

1. WHEN o usuário envia uma pergunta com pelo menos 1 caractere e no máximo 2.000 caracteres sobre uma base de conhecimento não vazia, THE Servico_Chat SHALL primeiro recuperar o conteúdo das Paginas_Wiki relevantes para a pergunta.
2. IF a recuperação a partir das Paginas_Wiki é insuficiente para responder à pergunta, THEN THE Servico_Chat SHALL recorrer ao Fallback_Vetorial, recuperando por busca por similaridade de Embedding os até 5 Chunks com maior pontuação de similaridade cuja pontuação seja maior ou igual a 0,7 em uma escala de 0,0 a 1,0.
3. IF o usuário envia uma pergunta vazia ou com mais de 2.000 caracteres, THEN THE Servico_Chat SHALL rejeitar a pergunta, exibir uma indicação de erro informando o limite de comprimento válido e preservar o histórico da Sessao_de_Chat sem gerar resposta.
4. WHEN o conteúdo relevante é recuperado, seja de Paginas_Wiki ou do Fallback_Vetorial, THE Servico_Chat SHALL fornecer esse conteúdo como contexto para a LLM gerar a resposta.
5. WHEN a LLM gera uma resposta, THE Servico_Chat SHALL apresentar a resposta ao usuário na Interface_Web em até 30 segundos após o envio da pergunta.
6. WHEN o Servico_Chat apresenta uma resposta, THE Servico_Chat SHALL incluir referências às fontes efetivamente utilizadas e indicar se a resposta foi obtida a partir de Paginas_Wiki ou do Fallback_Vetorial.
7. IF a LLM não retorna uma resposta em até 30 segundos ou retorna falha, THEN THE Servico_Chat SHALL exibir uma indicação de erro informando que a resposta não pôde ser gerada e preservar o histórico da Sessao_de_Chat.
8. IF a recuperação por Paginas_Wiki é insuficiente e o Fallback_Vetorial não contém nenhum Chunk com pontuação de similaridade maior ou igual a 0,7 para a pergunta, THEN THE Servico_Chat SHALL exibir uma indicação ao usuário de que não há informação suficiente na base de conhecimento para responder.
9. WHILE uma Sessao_de_Chat está ativa, THE Servico_Chat SHALL manter o histórico das mensagens trocadas na sessão, armazenando no máximo as 50 mensagens mais recentes.
10. WHEN o usuário envia uma pergunta de acompanhamento em uma Sessao_de_Chat, THE Servico_Chat SHALL considerar as até 50 mensagens mais recentes do histórico da sessão ao gerar a resposta.
11. IF a base de conhecimento não contém nenhuma Pagina_Wiki nem nenhum Chunk indexado, THEN THE Servico_Chat SHALL exibir uma indicação ao usuário de que é necessário enviar arquivos antes de iniciar o chat.
12. WHEN o usuário seleciona um ou mais Documentos como Escopo_de_Documentos ao enviar uma pergunta, THE Servico_Chat SHALL restringir a recuperação híbrida a esses Documentos, considerando apenas as Paginas_Wiki cujos source_document_ids intersectam o Escopo_de_Documentos e apenas os Chunks do Fallback_Vetorial cujo document_id pertence ao Escopo_de_Documentos.
13. WHEN o usuário envia uma pergunta sem selecionar nenhum Documento (Escopo_de_Documentos ausente ou vazio), THE Servico_Chat SHALL considerar a base inteira na recuperação híbrida, preservando o comportamento padrão de recuperação por Paginas_Wiki e Fallback_Vetorial.
14. IF um Escopo_de_Documentos é fornecido e a recuperação restrita a esses Documentos não produz contexto suficiente (nem por Paginas_Wiki intersectadas nem por Chunks do Fallback_Vetorial com pontuação de similaridade maior ou igual a 0,7), THEN THE Servico_Chat SHALL exibir a mesma indicação de que não há informação suficiente na base de conhecimento para responder, sem invocar a LLM.
15. WHEN o Servico_Chat apresenta uma resposta obtida sob um Escopo_de_Documentos, THE Servico_Chat SHALL incluir referências apenas às fontes efetivamente utilizadas dentro do escopo, indicando se a resposta foi obtida a partir de Paginas_Wiki ou do Fallback_Vetorial.

### Requisito 4: Gerenciamento de Documentos pela Interface Web

**User Story:** Como usuário, quero visualizar e gerenciar os arquivos que enviei, para que eu tenha controle sobre o conteúdo da minha base de conhecimento.

#### Acceptance Criteria

1. THE Interface_Web SHALL exibir uma lista dos Documentos enviados, mostrando nome, tipo, tamanho, data de envio e status de processamento de cada Documento.
2. WHEN o usuário solicita a remoção de um Documento, THE Interface_Web SHALL solicitar confirmação antes de executar a remoção.
3. WHEN o usuário confirma a remoção de um Documento, THE Servico_Ingestao SHALL remover a Fonte_Bruta do armazenamento persistente, remover do Fallback_Vetorial todos os Chunks e Embeddings do Documento e remover ou atualizar o conteúdo de Paginas_Wiki derivado exclusivamente do Documento, preservando o conteúdo derivado de outros Documentos.
4. WHEN um Documento é removido, THE Interface_Web SHALL atualizar a lista de Documentos exibida.
5. WHERE um Documento possui status "falha no processamento", THE Interface_Web SHALL oferecer ao usuário a opção de reprocessar o Documento.

### Requisito 5: Interface Web de Chat

**User Story:** Como usuário, quero uma interface de chat clara e responsiva, para que eu possa conversar com minha base de conhecimento de forma fluida.

#### Acceptance Criteria

1. THE Interface_Web SHALL apresentar um campo de entrada de texto para o usuário digitar perguntas.
2. WHEN o usuário envia uma pergunta, THE Interface_Web SHALL exibir a pergunta e, em seguida, a resposta correspondente no histórico da conversa.
3. WHILE o Servico_Chat está gerando uma resposta, THE Interface_Web SHALL exibir um indicador de que a resposta está sendo processada.
4. WHEN o usuário inicia uma nova Sessao_de_Chat, THE Interface_Web SHALL criar uma nova Sessao_de_Chat, exibir uma conversa vazia e preservar o acesso às Sessoes_de_Chat anteriores por meio da lista de conversas.
5. WHERE uma resposta contém referências às fontes de origem, THE Interface_Web SHALL exibir essas referências junto à resposta, indicando se a origem é uma Pagina_Wiki ou o Fallback_Vetorial.
6. THE Interface_Web SHALL apresentar uma barra lateral listando as Sessoes_de_Chat persistidas mais recentes, exibindo, para cada uma, um título derivado da primeira pergunta do usuário e a respectiva data.
7. THE Interface_Web SHALL limitar a lista de conversas às 50 Sessoes_de_Chat mais recentes, ordenadas da mais recente para a mais antiga.
8. WHEN o usuário seleciona uma Sessao_de_Chat na barra lateral de conversas, THE Interface_Web SHALL reabrir essa conversa e exibir o seu histórico com as até 50 mensagens mais recentes, conforme o Requisito 3.9.
9. THE Interface_Web SHALL derivar o título de uma Sessao_de_Chat a partir da primeira pergunta do usuário nessa sessão, truncada a no máximo 60 caracteres, e SHALL exibir um título provisório enquanto a sessão ainda não tiver nenhuma pergunta.
10. THE Interface_Web SHALL oferecer uma ação de nova conversa que cria uma nova Sessao_de_Chat sem remover nem tornar inacessíveis as Sessoes_de_Chat anteriores.
11. WHERE o usuário deseja restringir a consulta, THE Interface_Web SHALL permitir selecionar um ou mais Documentos como Escopo_de_Documentos para a pergunta e SHALL enviar essa seleção ao Servico_Chat; sem seleção, a consulta considera a base inteira.

### Requisito 6: Feedback de Erros e Estados do Sistema

**User Story:** Como usuário, quero receber mensagens claras quando algo não funciona, para que eu entenda o que aconteceu e como proceder.

#### Acceptance Criteria

1. IF o Servico_Upload falha ao armazenar um arquivo, THEN THE Interface_Web SHALL exibir uma mensagem de erro indicando que o upload não foi concluído.
2. IF o Servico_Chat não consegue gerar uma resposta devido a uma falha da LLM, THEN THE Servico_Chat SHALL retornar uma mensagem informando que a resposta não pôde ser gerada e sugerir nova tentativa.
3. IF uma requisição ao Servico_Chat excede o tempo limite de 60 segundos, THEN THE Servico_Chat SHALL encerrar a requisição e informar ao usuário que o tempo de resposta foi excedido.
4. WHEN qualquer erro tratável ocorre no processamento de uma requisição, THE IA_Wiki SHALL registrar o erro para fins de diagnóstico.

### Requisito 7: Compilação e Integridade da Wiki

**User Story:** Como usuário, quero que a wiki compilada permaneça íntegra e navegável, para que eu confie que o índice, os cross-links e o histórico de operações refletem corretamente o conhecimento acumulado.

#### Acceptance Criteria

1. THE IA_Wiki SHALL manter um Indice_Wiki que contenha uma entrada para cada Pagina_Wiki existente.
2. WHEN a compilação de um Documento produz conhecimento que contradiz o conteúdo de uma Pagina_Wiki existente, THE Servico_Ingestao SHALL registrar a contradição no Log_de_Operacoes e na Pagina_Wiki afetada.
3. THE Log_de_Operacoes SHALL ser append-only e registrar cada operação de ingestão, atualização e lint realizada sobre a wiki, em ordem cronológica.
4. WHEN a Operacao_Lint é executada, THE IA_Wiki SHALL detectar e corrigir automaticamente Cross_Links quebrados, entradas ausentes no Indice_Wiki e referências cruzadas desatualizadas.
5. WHEN a Operacao_Lint conclui a auto-correção, THE IA_Wiki SHALL reportar os problemas de integridade remanescentes que não puderam ser corrigidos automaticamente.
6. WHEN a Operacao_Lint conclui com sucesso, THE IA_Wiki SHALL garantir que o Indice_Wiki contenha uma entrada para cada Pagina_Wiki e que nenhum Cross_Link aponte para uma Pagina_Wiki inexistente.

### Requisito 8: Navegação da Wiki na Interface Web

**User Story:** Como usuário, quero navegar pelas páginas de conhecimento compiladas e seguir os relacionamentos entre elas, para que eu possa explorar minha base de conhecimento e entender como os tópicos se conectam.

#### Acceptance Criteria

1. THE Interface_Web SHALL apresentar uma área de Wiki que lista as Paginas_Wiki compiladas a partir do Indice_Wiki, exibindo, para cada Pagina_Wiki, seu título e seu tópico.
2. WHEN o usuário seleciona uma Pagina_Wiki na listagem, THE Interface_Web SHALL abrir a Pagina_Wiki e exibir o seu conteúdo Markdown curado.
3. WHEN uma Pagina_Wiki é exibida, THE Interface_Web SHALL exibir os Cross_Links dessa Pagina_Wiki para as Paginas_Wiki relacionadas, apresentando cada relacionado por um nome navegável (título/tópico).
4. WHEN o usuário seleciona um Cross_Link de uma Pagina_Wiki relacionada, THE Interface_Web SHALL abrir a Pagina_Wiki correspondente e exibir o seu conteúdo e os seus próprios Cross_Links.
5. IF o Indice_Wiki não contém nenhuma Pagina_Wiki, THEN THE Interface_Web SHALL exibir um estado de wiki vazia, indicando que ainda não há páginas de conhecimento compiladas.
6. THE Interface_Web SHALL apenas expor os Cross_Links automáticos gerados durante a ingestão, sem oferecer edição manual dos relacionamentos entre Paginas_Wiki.
