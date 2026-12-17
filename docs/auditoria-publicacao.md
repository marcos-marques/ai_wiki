# Auditoria para publicação (T1)

- **Data:** 17/12/2026
- **Escopo:** árvore de arquivos atual do projeto `ai_wiki`, antes do primeiro commit.
- **Resultado geral:** nenhum segredo encontrado nos arquivos que seriam versionados. Há 3 ajustes recomendados antes do primeiro commit (seção 4).

## 1. Contexto

O diretório ainda **não é um repositório Git**: não existe histórico. Por isso, a varredura de histórico prevista na spec foi substituída por uma auditoria pré-publicação, cujo objetivo é garantir que o primeiro commit já nasça limpo. A escolha entre reescrever o histórico e criar um repositório novo **não se aplica**.

## 2. Método

| Verificação | Ferramenta | Abrangência |
|---|---|---|
| Busca de segredos | gitleaks v8.30.1 (`gitleaks dir --redact`), compilado a partir do código oficial | 180 arquivos; excluídos `.env`, `.venv/`, `node_modules/`, `.hypothesis/`, `.pytest_cache/` e `__pycache__/` |
| Padrões de chave conhecidos (`sk-`, `sk-ant-`, `AKIA`, `api_key=`) | grep | Mesmos arquivos |
| Dados pessoais (e-mails e caminhos locais com nome de usuário) | grep | Mesmos arquivos |
| Efeito do `.gitignore` | `git init` + `git add -n .` numa cópia temporária | Árvore completa, com `.env` e as pastas locais simuladas |
| Conteúdo de `storage/raw` | Leitura dirigida do único arquivo de texto | `storage/raw/*.txt` |

O `.env` foi excluído de propósito: ele contém chaves reais e não deve sair da máquina local. Apenas os **nomes** das variáveis foram conferidos, nunca os valores.

**Limitação:** o gitleaks analisa arquivos de texto. O conteúdo interno dos PDFs, do `metadata.db` e do `chroma.sqlite3` não foi inspecionado como texto. Esses arquivos já ficam fora do Git pelo `.gitignore`, e os PDFs são documentos públicos.

## 3. Achados

| # | Severidade | Achado | Situação |
|---|---|---|---|
| A1 | Informativo | O gitleaks não encontrou nenhum segredo (0 ocorrências). | OK |
| A2 | Alta, mitigada | O `.env` contém `OPENAI_API_KEY` e `ANTHROPIC_API_KEY` preenchidas. | Ignorado corretamente pelo `.gitignore` e confirmado na simulação. |
| A3 | Baixa | `storage/wiki/index.md` e `storage/wiki/log.md` **entrariam no primeiro commit**. São artefatos gerados em tempo de execução, e o `index.md` contém caminhos absolutos da máquina local, incluindo o nome do usuário do Windows. | Corrigido (R1). |
| A4 | Baixa | O `.env.example` não existe, embora o README mande copiá-lo e o `.gitignore` já o libere (`!.env.example`). Quem clonar o projeto não consegue seguir o README. | Corrigido (R2). |
| A5 | Baixa | `storage/raw/*.txt` é uma NF-e fictícia em ambiente de homologação (`tpAmb=2`, CNPJ `99999999000199`, certificado de testes do SERPRO). Ela não traz dados reais, mas o atributo `schemaLocation` contém um caminho local com identificador de usuário de outra máquina. | Fora do Git (`storage/raw/` é ignorado). Se o arquivo for para o corpus de demonstração (T4), remover esse caminho (R3). |
| A6 | Informativo | Existe uma pasta `frontend/.venv/` (ambiente Python dentro do frontend). | Ignorada pela regra `.venv/` da raiz. Pode ser apagada quando você quiser. |
| A7 | Informativo | `frontend/dist/` e `frontend/node_modules/` ficam fora do Git (`frontend/.gitignore`). | OK |

### O que entraria no primeiro commit hoje

São 157 arquivos: código (`app/`, `tests/`, `frontend/src/`), configuração, `README.md`, `CLAUDE.md`, `docs/spec.md`, `.kiro/specs/ai-wiki/`, os `.gitkeep` de `storage/` e, indevidamente, `storage/wiki/index.md` e `storage/wiki/log.md` (A3).

## 4. Recomendações

R1 e R2 foram aprovadas e aplicadas em 17/12/2026. R3 fica para a T4, e R4 não foi aprovada.

| # | Ação | Arquivo |
|---|---|---|
| R1 | Incluir `storage/wiki/index.md` e `storage/wiki/log.md` no `.gitignore`. Alternativa mais simples: ignorar `storage/wiki/*` e manter só `!storage/wiki/pages/.gitkeep`. | `.gitignore` |
| R2 | Criar o `.env.example` com os nomes das variáveis, os valores vazios e o modo fake como padrão. Na T3 entra também o exemplo local. | `.env.example` |
| R3 | Antes de usar a NF-e de exemplo na demo, remover o caminho local do `schemaLocation`. | `storage/raw/*.txt` ou cópia em `demo/corpus/` |
| R4 (opcional) | Adicionar o gitleaks como hook de pre-commit, para evitar vazamentos nos commits futuros. | `.pre-commit-config.yaml` |

## 5. Conclusão

Não há vazamento a corrigir, porque nada foi versionado ainda. Com R1 e R2 aplicadas, o projeto pode receber o `git init` e o primeiro commit com segurança.
