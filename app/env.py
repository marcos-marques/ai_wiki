"""Carregamento automático do arquivo ``.env`` no startup do backend.

Este módulo centraliza a leitura de um arquivo ``.env`` (na raiz do projeto)
para dentro de ``os.environ``, de forma que o usuário **não precise exportar**
variáveis de ambiente manualmente na linha de comando antes de subir o
servidor (``uvicorn app.main:app``).

Como funciona
-------------
- :func:`load_env` usa ``python-dotenv`` para carregar o ``.env`` e injetar as
  variáveis nele definidas em ``os.environ``.
- A localização do ``.env`` é **robusta ao diretório de trabalho**: por padrão
  procuramos o arquivo relativo à raiz do projeto (dois níveis acima deste
  arquivo, ou seja, ``app/env.py`` -> raiz). Se ele não existir ali, caímos em
  ``dotenv.find_dotenv()``, que sobe a árvore de diretórios a partir do CWD.

Precedência (``override=False``)
--------------------------------
Variáveis **já definidas** no ambiente real do processo **têm precedência** e
**não são sobrescritas** pelo ``.env``. Isso é o comportamento esperado em
produção/CI, onde as variáveis normalmente vêm do orquestrador/secrets, e o
``.env`` serve apenas para o desenvolvimento local.

"Carregado automaticamente" != "falha se ausente"
--------------------------------------------------
Dizer que o ``.env`` é "obrigatoriamente carregado automaticamente" significa
que a leitura é **sempre tentada no startup** — e **não** que a ausência do
arquivo cause erro. Se o ``.env`` não existir, :func:`load_env` **não falha**:
o app simplesmente segue com os defaults (provedores ``fake``), o que mantém a
aplicação funcionando out-of-the-box e permite rodar os testes/fakes sem
nenhum arquivo ``.env`` presente.

Idempotência
------------
Chamar :func:`load_env` mais de uma vez é seguro: recarregar apenas reaplica os
mesmos valores (respeitando ``override=False``), sem efeitos colaterais.

Onde é chamado
--------------
O carregamento é feito **apenas no entrypoint** (``app/main.py``), o mais cedo
possível — antes de compor as dependências e antes de a factory ler
``os.environ``. Módulos "puros" como ``app/providers/factory.py`` e
``app/config.py`` **não** chamam :func:`load_env`, para não afetar os testes
(que injetam ``env=`` explicitamente).
"""

from __future__ import annotations

import os
from pathlib import Path

from app.logging import get_logger

_LOGGER = get_logger(__name__)

# Raiz do projeto: este arquivo vive em ``app/env.py``, então a raiz é o pai do
# diretório ``app``.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Caminho canônico do ``.env`` na raiz do projeto.
_DEFAULT_ENV_PATH = _PROJECT_ROOT / ".env"


def load_env(path: str | os.PathLike[str] | None = None) -> bool:
    """Carrega o arquivo ``.env`` para dentro de ``os.environ`` (se existir).

    Sempre tentado no startup. Nunca falha quando o arquivo está ausente.

    Args:
        path: Caminho explícito para um arquivo ``.env`` (útil em testes). Se
            ``None`` (padrão), procura o ``.env`` na raiz do projeto e, caso não
            exista ali, usa ``dotenv.find_dotenv()`` para localizá-lo subindo a
            árvore de diretórios a partir do diretório de trabalho atual.

    Returns:
        ``True`` se um arquivo ``.env`` foi encontrado e carregado; ``False`` se
        nenhum arquivo foi encontrado (nesse caso o app segue com os defaults).

    Precedência:
        Usa ``override=False``: variáveis já presentes em ``os.environ`` **não**
        são sobrescritas pelo ``.env``. O ambiente do processo vence.
    """
    # Import local para manter o módulo leve e evitar que a ausência do pacote
    # quebre o import; ``python-dotenv`` é dependência de runtime.
    from dotenv import find_dotenv, load_dotenv

    if path is not None:
        env_path = str(path)
    elif _DEFAULT_ENV_PATH.exists():
        # Caminho preferencial: o ``.env`` da raiz do projeto, independente do
        # diretório de trabalho de onde o processo foi iniciado.
        env_path = str(_DEFAULT_ENV_PATH)
    else:
        # Fallback: procura subindo a partir do CWD. Retorna "" se não achar.
        env_path = find_dotenv(usecwd=True)

    if not env_path or not os.path.exists(env_path):
        # Ausência não é erro: seguimos com os defaults (provedores fake).
        _LOGGER.info(
            "Nenhum arquivo .env encontrado; seguindo com as variáveis de "
            "ambiente do processo e os defaults (provedores fake)."
        )
        return False

    # ``override=False`` garante que variáveis já definidas no ambiente real
    # tenham precedência sobre o .env (comportamento esperado em produção/CI).
    load_dotenv(dotenv_path=env_path, override=False)
    _LOGGER.info("Arquivo .env carregado de %s (override=False).", env_path)
    return True


__all__ = ["load_env"]
