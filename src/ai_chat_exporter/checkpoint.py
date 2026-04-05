"""Checkpoint — salva e retoma progresso de exportações interrompidas."""

from __future__ import annotations

import json
from pathlib import Path

from loguru import logger


def save(conversations: list, failed: list, path: Path) -> None:
    """Persiste o progresso atual em disco."""
    try:
        path.write_text(
            json.dumps(
                {"conversations": conversations, "failed": failed}, ensure_ascii=False, indent=2
            ),
            encoding="utf-8",
        )
        logger.debug(f"Checkpoint salvo em {path} ({len(conversations)} conversas)")
    except Exception as e:
        logger.warning(f"Não foi possível salvar checkpoint: {e}")


def load(path: Path) -> tuple[list, list]:
    """
    Carrega checkpoint existente.
    Retorna (conversations, failed) — listas vazias se não houver checkpoint.
    """
    if not path.exists():
        return [], []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        conversations = data.get("conversations", [])
        failed = data.get("failed", [])
        logger.info(f"Checkpoint carregado: {len(conversations)} conversa(s) já exportada(s)")
        return conversations, failed
    except Exception as e:
        logger.warning(f"Checkpoint corrompido, ignorando: {e}")
        return [], []


def delete(path: Path) -> None:
    """Remove o arquivo de checkpoint após exportação completa."""
    try:
        if path.exists():
            path.unlink()
            logger.debug("Checkpoint removido (exportação completa)")
    except Exception as e:
        logger.warning(f"Não foi possível remover checkpoint: {e}")


def load_exported_ids(output_dir: Path, platform: str) -> set[str]:
    """
    Lê todos os JSONs de exports anteriores do diretório e retorna
    o conjunto de IDs de conversas já exportadas.

    Usado pelo modo incremental para evitar re-exportar conversas já salvas.
    """
    ids: set[str] = set()
    pattern = f"{platform.lower()}_*.json"
    for f in sorted(output_dir.glob(pattern)):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            for conv in data.get("conversations", []):
                if cid := conv.get("id"):
                    ids.add(cid)
            for convs in data.get("by_space", {}).values():
                for conv in convs:
                    if cid := conv.get("id"):
                        ids.add(cid)
            logger.debug(f"Export anterior '{f.name}': {len(ids)} IDs acumulados")
        except Exception as e:
            logger.debug(f"Não foi possível ler '{f.name}': {e}")
    return ids
