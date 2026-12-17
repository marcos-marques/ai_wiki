"""Testes do carregamento automático do `.env` (app/env.py -> load_env).

Cobrem os comportamentos essenciais exigidos pela feature:

- ``load_env(path=...)`` carrega variáveis de um arquivo ``.env`` (aqui um
  arquivo temporário) para dentro de ``os.environ``.
- Precedência ``override=False``: uma variável já definida no ambiente NÃO é
  sobrescrita pelo ``.env``.
- Ausência do arquivo não é erro: ``load_env`` retorna ``False`` e não levanta.
- Idempotência: carregar mais de uma vez é seguro.

Os testes NÃO dependem de um ``.env`` real na raiz do projeto: usamos
``tmp_path`` e o parâmetro opcional ``path`` de ``load_env``. O estado de
``os.environ`` é restaurado via ``monkeypatch`` (setenv/delenv), que o pytest
desfaz automaticamente ao fim de cada teste — evitando vazamento entre testes.
"""

from __future__ import annotations

import os
from pathlib import Path

from app.env import load_env


def _write_env(tmp_path: Path, content: str) -> Path:
    """Escreve um arquivo ``.env`` temporário e retorna o caminho."""
    env_file = tmp_path / ".env"
    env_file.write_text(content, encoding="utf-8")
    return env_file


def test_load_env_carrega_variaveis_do_arquivo(tmp_path, monkeypatch):
    """Uma variável definida no ``.env`` aparece em ``os.environ`` após load."""
    var = "AI_WIKI_TESTE_DOTENV_CARGA"
    # Garante que a variável não existe antes (e será limpa pelo monkeypatch).
    monkeypatch.delenv(var, raising=False)
    assert var not in os.environ

    env_file = _write_env(tmp_path, f"{var}=valor_do_env\n")

    loaded = load_env(path=env_file)

    assert loaded is True
    assert os.environ.get(var) == "valor_do_env"


def test_load_env_nao_sobrescreve_variavel_ja_definida(tmp_path, monkeypatch):
    """override=False: o ambiente do processo tem precedência sobre o ``.env``."""
    var = "AI_WIKI_TESTE_DOTENV_PRECEDENCIA"
    # Já definida no ambiente real (via monkeypatch, restaurado ao fim).
    monkeypatch.setenv(var, "valor_do_ambiente")

    env_file = _write_env(tmp_path, f"{var}=valor_do_env\n")

    load_env(path=env_file)

    # Deve permanecer o valor do ambiente, não o do arquivo .env.
    assert os.environ.get(var) == "valor_do_ambiente"


def test_load_env_ausente_nao_falha(tmp_path):
    """Se o arquivo não existe, ``load_env`` retorna False e não levanta."""
    inexistente = tmp_path / "nao_existe.env"
    assert not inexistente.exists()

    resultado = load_env(path=inexistente)

    assert resultado is False


def test_load_env_e_idempotente(tmp_path, monkeypatch):
    """Carregar mais de uma vez é seguro e mantém o valor do ``.env``."""
    var = "AI_WIKI_TESTE_DOTENV_IDEMPOTENTE"
    monkeypatch.delenv(var, raising=False)

    env_file = _write_env(tmp_path, f"{var}=um_so_valor\n")

    assert load_env(path=env_file) is True
    assert load_env(path=env_file) is True
    assert os.environ.get(var) == "um_so_valor"
