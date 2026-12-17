# CLAUDE.md — IA Wiki (projeto de portfólio)

## Contexto

Este repositório é um **projeto de portfólio público** de Marcos Marques (Arquiteto de IA & Dados).
O objetivo é demonstrar competência em:

- bases de conhecimento com LLM (wiki compilada por LLM + RAG vetorial como fallback);
- fundação de dados (rastreabilidade, versionamento de fontes);
- implantação local (dados que não saem da empresa).

**Não é um produto.** Prefira clareza e boas decisões documentadas a funcionalidades novas.

## Documentos de referência

- `docs/spec.md` — escopo da etapa atual. **Leia antes de planejar qualquer tarefa.**
- `docs/adr/` — registros de decisão de arquitetura (ADRs).
- `.kiro/specs/ai-wiki/` — requisitos e design originais (serão movidos para `docs/` na tarefa de documentação).

## Princípios

1. **Pequeno e compreensível:** quem abrir o README deve entender o projeto em cerca de 5 minutos.
2. **Somente dados públicos oficiais ou sintéticos.** Nunca dados de clientes, de empregadores ou documentos privados.
3. **Não é orientação fiscal:** todo material de demonstração sobre legislação tributária leva esse aviso.
4. **Toda decisão relevante vira um ADR** em `docs/adr/NNNN-titulo.md`, com as seções: Contexto, Decisão, Alternativas consideradas, Consequências.
5. **Preserve o modo fake determinístico:** o projeto precisa continuar rodando sem nenhuma chave de API.
6. **Os testes precisam continuar passando** (pytest + Hypothesis no backend; Vitest no frontend). Funcionalidade nova vem com teste.
7. **Nada fora do escopo de `docs/spec.md`.** Se identificar algo útil fora do escopo, proponha em vez de implementar.

## Como trabalhar

- Comece cada tarefa em **modo de planejamento**: apresente o plano, aguarde aprovação e só então implemente.
- Trabalhe em etapas pequenas, com um commit por tarefa ou subtarefa e mensagens claras.
- Nunca faça commit de `.env`, chaves, conteúdo de `storage/` ou documentos que não sejam públicos.
- Não invente nomes de modelos, versões ou URLs. Se não puder confirmar, pergunte ao Marcos.
- Ações irreversíveis (reescrever o histórico do Git, apagar dados, publicar) **sempre exigem aprovação explícita**.

## Comandos

```bash
# backend (na raiz, com .venv ativo)
uvicorn app.main:app --reload
pytest

# frontend
cd frontend
npm run dev
npm test
npm run build
```
