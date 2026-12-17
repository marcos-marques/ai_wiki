# Spec — IA Wiki: preparação para portfólio

## Objetivo da etapa

Transformar o IA Wiki em uma peça de portfólio publicável, que:

- rode **100% local** (LLM e embeddings sem dependência de nuvem);
- tenha uma **demonstração com corpus real e público** (documentos oficiais da Reforma Tributária);
- **meça a própria qualidade** com um conjunto de avaliação reprodutível;
- tenha um **README que explique as decisões**, e não apenas o modo de uso.

## Fora de escopo

- Conexão com banco de dados ou consultas em linguagem natural sobre dados estruturados
- Autenticação e multiusuário completos
- Deploy em nuvem
- Novas funcionalidades de interface além do mínimo necessário para as tarefas abaixo
- Cobertura completa da legislação tributária (o corpus é demonstrativo)

## Tarefas (na ordem)

### T1 — Auditoria para publicação

- Varrer o histórico do Git em busca de segredos (por exemplo, com gitleaks) e de arquivos sensíveis.
- Conferir se `.env`, `storage/` e artefatos locais estão no `.gitignore`.
- **Pronto quando:** existe um relatório em `docs/auditoria-publicacao.md`. Se algo sensível for encontrado, propor uma estratégia (reescrever o histórico ou criar um repositório novo) e **aguardar aprovação**.

### T2 — Atualizar os modelos padrão

- Os defaults atuais (`gpt-4o-mini`, `claude-3-5-sonnet-latest`) estão desatualizados.
- **Pronto quando:** os defaults foram atualizados para modelos vigentes, **confirmados com o Marcos**, sem nomes inventados.

### T3 — Execução 100% local

- Adicionar suporte a modelo local (Ollama ou equivalente) para **LLM e embeddings**: pela API compatível com OpenAI (`OPENAI_BASE_URL`) ou por um provedor dedicado.
- Avaliar se são necessárias URLs base separadas para LLM e embeddings.
- Registrar a escolha em um ADR, incluindo os modelos testados e o hardware usado.
- **Pronto quando:** ingestão e chat funcionam sem internet com modelos locais; existe um teste ou roteiro de verificação; o `.env.example` traz um exemplo local.

### T4 — Corpus de demonstração

- Criar `demo/corpus/` com um `manifest` (CSV ou YAML) registrando, para cada documento: título, órgão, URL oficial, data de coleta e versão ou data de publicação.
- **Somente fontes oficiais** (textos legais, Receita Federal, gov.br). Nada de portais ou consultorias.
- Criar um script de carga do corpus via API.
- Incluir o aviso "não é orientação fiscal" no README da demo.
- **O Marcos coleta os documentos**; o Claude Code cria a estrutura, o manifest e o script.
- **Pronto quando:** um comando carrega o corpus inteiro e a wiki é compilada.

### T5 — Avaliação

- Criar `evals/` com 20 a 30 perguntas de referência sobre o corpus. Cada item traz: pergunta, resposta esperada (resumo), fontes esperadas e tipo (factual, multi-documento ou fora da base).
- Criar um script que rode as perguntas e gere um relatório em Markdown com:
  - taxa de acerto (LLM como juiz + amostra revisada por humano);
  - citação correta (as fontes citadas batem com as esperadas);
  - taxa de acionamento do fallback RAG;
  - recusa correta quando a resposta não está na base.
- **Desejável:** comparar "wiki + fallback" com "somente RAG". Esse comparativo é o principal argumento da arquitetura.
- **Pronto quando:** o relatório é reprodutível com um comando e o resultado está versionado em `evals/resultados/`.

### T6 — Documentação de portfólio

- **README.md** no padrão do portfólio:
  1. Problema em uma frase
  2. Diagrama de arquitetura
  3. Decisões e trade-offs (por que wiki + fallback e não só RAG; provedores plugáveis; modo fake)
  4. Como medir (resumo dos evals, com link para o relatório)
  5. Como rodar (local, com o corpus de demonstração)
  6. Limitações e próximos passos
- Mover o manual de uso atual para `docs/uso.md`.
- `docs/implantacao.md`: modelo local ou via API, dimensionamento de hardware, escolha das primeiras fontes, rotina de atualização.
- `docs/governanca.md`: curadoria e correção de páginas, `/wiki/lint`, log de operações, controle de acesso (estado atual e limitações).
- Mover `.kiro/specs/ai-wiki/` para `docs/especificacao-original/`.
- Adicionar `LICENSE` (MIT).
- **Pronto quando:** um avaliador entende o projeto pelo README e consegue rodar a demo seguindo a documentação.

## Critérios de pronto da etapa

- [ ] Auditoria sem pendências
- [ ] Roda 100% local com o corpus de demonstração
- [ ] Relatório de avaliação reprodutível e versionado
- [ ] README de portfólio, documentos de implantação e de governança, e LICENSE
- [ ] Testes passando
- [ ] ADRs para: execução local, estratégia de avaliação e organização do corpus
