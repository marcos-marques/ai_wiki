"""Central domain enumerations for the IA Wiki backend.

These enums model the closed sets of values that flow through the domain:
document lifecycle status, knowledge-compilation actions, operation-log types,
chat message roles and source-reference kinds. All are ``str`` enums so their
values serialize directly to/from JSON, SQLite and the Markdown wiki files.
"""

from __future__ import annotations

from enum import Enum


class DocumentStatus(str, Enum):
    """Lifecycle status of an uploaded document."""

    EM_PROCESSAMENTO = "em processamento"
    INDEXADO = "indexado"
    FALHA = "falha no processamento"


class CompileAction(str, Enum):
    """Action taken by the LLM while compiling knowledge during ingestion."""

    CREATE_PAGE = "create_page"                    # cria nova página de wiki
    UPDATE_PAGE = "update_page"                    # atualiza página(s) existente(s)
    STRENGTHEN_LINKS = "strengthen_links"          # fortalece cross-links
    RECORD_CONTRADICTION = "record_contradiction"  # registra contradição
    LOG_ONLY = "log_only"                          # nada novo: apenas registra no log


class OperationType(str, Enum):
    """Type of operation recorded in the append-only wiki log."""

    INGEST = "ingest"   # incorporação de uma fonte (com as ações de compilação)
    UPDATE = "update"   # atualização de páginas
    LINT = "lint"       # execução de verificação/reparo de integridade
    REMOVE = "remove"   # remoção de conteúdo derivado de um documento


class ChatRole(str, Enum):
    """Role of a message within a chat session."""

    USER = "user"
    ASSISTANT = "assistant"


class SourceKind(str, Enum):
    """Origin of a source reference cited in a chat answer."""

    WIKI_PAGE = "wiki_page"  # resposta veio de página(s) de wiki curada(s)
    CHUNK = "chunk"          # resposta veio do fallback vetorial


__all__ = [
    "DocumentStatus",
    "CompileAction",
    "OperationType",
    "ChatRole",
    "SourceKind",
]
