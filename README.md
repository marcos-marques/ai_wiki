# IA Wiki

**Transforma documentos dispersos em uma base de conhecimento organizada, que responde perguntas citando de onde veio cada informação.**

Você envia PDFs, planilhas e textos; uma LLM lê esse material e o compila em páginas de wiki curadas, com índice e links entre os assuntos. Depois, um chat responde perguntas sobre essa base, sempre mostrando as fontes usadas e avisando quando a informação não está lá, em vez de inventar.

> Projeto de portfólio. Não é um produto e usa apenas dados públicos ou sintéticos.

## O problema

Em muitas organizações, o conhecimento que importa está espalhado em documentos longos, versões diferentes do mesmo arquivo e na cabeça de poucas pessoas. Isso gera alguns sintomas conhecidos:

- **Tempo perdido procurando:** a resposta existe, mas está na página 47 de um PDF que ninguém lembra onde salvou.
- **Respostas sem lastro:** assistentes de IA genéricos respondem com confiança, mas sem dizer de onde tiraram a informação, o que inviabiliza o uso em temas sensíveis.
- **Conhecimento que não acumula:** cada busca recomeça do zero. Nada do que foi entendido ontem fica organizado para amanhã.
- **Dados que não podem sair de casa:** muitas empresas não podem enviar documentos internos para serviços de terceiros.

## O que a IA Wiki entrega

| Problema | Como a IA Wiki resolve |
| --- | --- |
| Conhecimento espalhado em documentos brutos | A LLM compila os documentos em **páginas de wiki curadas**, com índice e links entre assuntos. O conhecimento fica organizado e acumula a cada novo documento. |
| Respostas sem fonte | Toda resposta do chat **cita a origem**: a página de wiki usada ou o trecho do documento original. |
| Alucinação | Quando a base não tem a informação, o chat **diz que não sabe** em vez de inventar. |
| Perguntas que a wiki ainda não cobre | Um **fallback de busca vetorial (RAG)** consulta os trechos dos documentos originais quando as páginas não bastam. |
| Dependência de um fornecedor de IA | **Provedores plugáveis** (OpenAI, Anthropic e um modo fake determinístico). A execução 100% local está no roteiro. |
| Auditoria e correção | As fontes originais ficam **imutáveis**, há um **log de operações** e uma rotina de verificação da integridade da wiki. |

## Como funciona

```mermaid
flowchart LR
    A[Documentos<br/>PDF, DOCX, TXT, MD, CSV] --> B[Ingestão]
    B --> C[Fontes brutas<br/>imutáveis]
    B --> D[LLM compila<br/>páginas de wiki]
    B --> E[Trechos vetorizados<br/>ChromaDB]
    F[Pergunta no chat] --> G{A wiki responde?}
    D --> G
    G -- sim --> H[Resposta citando<br/>páginas de wiki]
    G -- não --> E
    E --> I[Resposta citando<br/>trechos dos documentos]
```

1. **Ingestão:** cada documento enviado é guardado intacto, dividido em trechos e indexado. A LLM lê o conteúdo e cria ou atualiza as páginas de wiki relacionadas.
2. **Resposta:** o chat busca primeiro nas páginas de wiki, que são a via principal. Se elas não bastam, consulta os trechos dos documentos originais.
3. **Rastreabilidade:** cada resposta mostra se veio de uma página de wiki ou de um trecho de documento, e de qual.

## Por que wiki + fallback, e não só RAG

O RAG tradicional busca trechos soltos a cada pergunta. Funciona bem para fatos pontuais, mas tem dificuldade com perguntas que exigem juntar informação de vários documentos, e nada do que foi entendido fica registrado.

A IA Wiki faz o trabalho de síntese **uma vez, na ingestão**, e guarda o resultado em páginas legíveis por pessoas. Isso traz três vantagens:

- **Respostas mais consistentes** para perguntas que cruzam documentos, porque a síntese já está feita.
- **Conhecimento auditável:** qualquer pessoa pode abrir uma página da wiki, conferir e corrigir.
- **Custo previsível:** o trabalho pesado da LLM acontece na ingestão, não a cada pergunta.

O RAG continua lá como rede de segurança, para o que a wiki ainda não cobre. Medir essa diferença de forma reprodutível é uma das próximas etapas do projeto (veja abaixo).

## Outras decisões de projeto

- **Modo fake determinístico:** o projeto roda e os testes passam sem nenhuma chave de API. Qualquer pessoa consegue clonar e experimentar.
- **Provedores plugáveis:** trocar de OpenAI para Anthropic, ou para um modelo local, é questão de configuração, não de código.
- **Armazenamento simples e local:** Markdown no disco, metadados em SQLite e vetores no ChromaDB. Fácil de inspecionar, fazer backup e implantar dentro da empresa.
- **Testes como especificação:** testes de propriedade (Hypothesis) garantem regras como "toda resposta cita fontes válidas" e "remover um documento não apaga conhecimento de outros".

## Estado atual e próximos passos

Já funciona:

- Upload em lote, ingestão em segundo plano, reprocessamento e remoção de documentos.
- Compilação da wiki pela LLM e chat com citação de fontes e fallback RAG.
- Provedores OpenAI e Anthropic, além do modo fake.
- Interface web (React) e API REST documentada.

Em andamento (escopo em [docs/spec.md](docs/spec.md)):

- Execução 100% local, com LLM e embeddings rodando na própria máquina.
- Corpus de demonstração com documentos públicos oficiais da Reforma Tributária. Material de demonstração, **não é orientação fiscal**.
- Avaliação reprodutível, comparando "wiki + fallback" com "somente RAG".
- Documentos de implantação e de governança.

Limitações conhecidas: não há autenticação nem multiusuário, e o projeto não foi pensado para deploy em nuvem.

## Quer rodar ou entender os detalhes?

O guia técnico completo, com instalação, configuração dos provedores de IA, passo a passo de uso, endpoints da API e testes, está em **[docs/uso.md](docs/uso.md)**.

Resumo para quem tem pressa (Python 3.11+ e Node.js 18+):

```bash
# backend, na raiz do projeto
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload

# frontend, em outro terminal
cd frontend
npm install
npm run dev
```

Abra http://localhost:5173. Sem configuração nenhuma, o projeto usa o modo fake: as respostas são sintéticas, mas todo o fluxo funciona.

## Stack

Python 3.11+, FastAPI, SQLite, ChromaDB, React, TypeScript, Vite, pytest, Hypothesis e Vitest.
