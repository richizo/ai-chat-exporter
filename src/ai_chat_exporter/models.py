"""Modelos de dados compartilhados entre os exportadores."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TypedDict


class Source(TypedDict):
    url: str
    title: str


class Turn(TypedDict):
    role: str  # "user" | "assistant"
    content: str


class ThreadMeta(TypedDict):
    """Metadados mínimos de uma thread antes de extrair o conteúdo."""

    id: str
    title: str
    created_at: str
    space_id: str | None
    space_name: str | None


class Conversation(TypedDict):
    """Conversa completa após extração de conteúdo."""

    id: str
    title: str
    url: str
    created_at: str
    exported_at: str
    space_id: str | None
    space_name: str | None
    turns: list[Turn]
    sources: list[Source]


class ExportOutput(TypedDict):
    """Estrutura do arquivo JSON final."""

    exported_at: str
    platform: str
    total_exported: int
    total_failed: int
    summary: dict[str, int]
    failed_threads: list[ThreadMeta]
    conversations: list[Conversation]
    by_space: dict[str, list[Conversation]]


@dataclass
class ExportConfig:
    """Configurações compartilhadas entre todos os exportadores."""

    output_dir: str = "export"
    login_timeout_sec: int = 180
    page_delay_ms: int = 1200
    max_retries: int = 3
    api_limit: int = 50
    use_checkpoint: bool = True
    headless: bool = False
    # Sessão existente do Chromium
    profile_dir: str | None = None   # caminho do perfil (ou "auto" para detectar)
    cdp_url: str | None = None       # URL do CDP (ex: http://localhost:9222)
    # Exportação incremental
    incremental: bool = True         # pula conversas já exportadas em runs anteriores
