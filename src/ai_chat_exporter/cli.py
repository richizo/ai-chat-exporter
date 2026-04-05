"""CLI principal — ai-export perplexity / grok / chatgpt."""

from __future__ import annotations

import asyncio
import sys
from typing import Annotated

import typer
from loguru import logger
from rich.console import Console

from ai_chat_exporter.models import ExportConfig

# Remove o handler padrão do loguru e adiciona um formatado
logger.remove()
logger.add(
    sys.stderr,
    format="<green>{time:HH:mm:ss}</green> | <level>{level: <8}</level> | {message}",
    level="INFO",
    colorize=True,
)

app = typer.Typer(
    name="ai-export",
    help="🤖  Export AI chat history to JSON (Perplexity, Grok, ChatGPT, Qwen)",
    add_completion=False,
    rich_markup_mode="rich",
)
console = Console()

# ── Opções compartilhadas ─────────────────────────────────────────────────────
_OPT_OUTPUT = Annotated[str, typer.Option("--output-dir", "-o", help="Diretório de saída")]
_OPT_TIMEOUT = Annotated[
    int, typer.Option("--login-timeout", "-t", help="Segundos para fazer login")
]
_OPT_DELAY = Annotated[int, typer.Option("--delay", "-d", help="Delay entre requisições (ms)")]
_OPT_CHECKPOINT = Annotated[
    bool, typer.Option("--checkpoint/--no-checkpoint", help="Usar checkpoint")
]
_OPT_HEADLESS = Annotated[bool, typer.Option("--headless/--no-headless", help="Browser headless")]
_OPT_VERBOSE = Annotated[bool, typer.Option("--verbose", "-v", help="Log detalhado (DEBUG)")]
_OPT_PROFILE = Annotated[
    str | None,
    typer.Option(
        "--profile-dir",
        "-p",
        help=(
            "Usa perfil existente do Chromium (ex: ~/.config/chromium). "
            "Use 'auto' para detectar automaticamente. "
            "ATENÇÃO: feche o Chromium antes de usar esta opção."
        ),
    ),
]
_OPT_CDP = Annotated[
    str | None,
    typer.Option(
        "--cdp-url",
        help=(
            "Conecta ao Chromium já rodando via CDP "
            "(ex: http://localhost:9222). "
            "Inicie o Chromium com: chromium --remote-debugging-port=9222"
        ),
    ),
]
_OPT_INCREMENTAL = Annotated[
    bool,
    typer.Option(
        "--incremental/--no-incremental",
        help=(
            "Pula conversas já presentes em exports anteriores do mesmo diretório. "
            "Ativo por padrão."
        ),
    ),
]


def _setup_logging(verbose: bool) -> None:
    if verbose:
        logger.remove()
        logger.add(
            sys.stderr,
            format="<green>{time:HH:mm:ss}</green> | <level>{level: <8}</level> | <cyan>{name}</cyan> | {message}",
            level="DEBUG",
            colorize=True,
        )


# ── Perplexity ────────────────────────────────────────────────────────────────


@app.command()
def perplexity(
    output_dir: _OPT_OUTPUT = "perplexity_export",
    login_timeout: _OPT_TIMEOUT = 180,
    delay: _OPT_DELAY = 1200,
    checkpoint: _OPT_CHECKPOINT = True,
    headless: _OPT_HEADLESS = False,
    verbose: _OPT_VERBOSE = False,
    profile_dir: _OPT_PROFILE = None,
    cdp_url: _OPT_CDP = None,
    incremental: _OPT_INCREMENTAL = True,
) -> None:
    """
    🔍  Exporta conversas do [bold cyan]Perplexity AI[/] (inclui todos os Spaces).
    """
    _setup_logging(verbose)
    from ai_chat_exporter.exporters import perplexity as exp

    cfg = ExportConfig(
        output_dir=output_dir,
        login_timeout_sec=login_timeout,
        page_delay_ms=delay,
        use_checkpoint=checkpoint,
        headless=headless,
        profile_dir=profile_dir,
        cdp_url=cdp_url,
        incremental=incremental,
    )
    asyncio.run(exp.run(cfg))


# ── Grok ──────────────────────────────────────────────────────────────────────


@app.command()
def grok(
    output_dir: _OPT_OUTPUT = "grok_export",
    login_timeout: _OPT_TIMEOUT = 180,
    delay: _OPT_DELAY = 1500,
    checkpoint: _OPT_CHECKPOINT = True,
    headless: _OPT_HEADLESS = False,
    verbose: _OPT_VERBOSE = False,
    profile_dir: _OPT_PROFILE = None,
    cdp_url: _OPT_CDP = None,
    incremental: _OPT_INCREMENTAL = True,
) -> None:
    """
    🤖  Exporta conversas do [bold cyan]Grok[/] (grok.com — login via X/Twitter).
    """
    _setup_logging(verbose)
    from ai_chat_exporter.exporters import grok as exp

    cfg = ExportConfig(
        output_dir=output_dir,
        login_timeout_sec=login_timeout,
        page_delay_ms=delay,
        use_checkpoint=checkpoint,
        headless=headless,
        profile_dir=profile_dir,
        cdp_url=cdp_url,
        incremental=incremental,
    )
    asyncio.run(exp.run(cfg))


# ── ChatGPT ───────────────────────────────────────────────────────────────────


@app.command()
def chatgpt(
    output_dir: _OPT_OUTPUT = "chatgpt_export",
    login_timeout: _OPT_TIMEOUT = 180,
    delay: _OPT_DELAY = 1200,
    checkpoint: _OPT_CHECKPOINT = True,
    headless: _OPT_HEADLESS = False,
    verbose: _OPT_VERBOSE = False,
    profile_dir: _OPT_PROFILE = None,
    cdp_url: _OPT_CDP = None,
    incremental: _OPT_INCREMENTAL = True,
) -> None:
    """
    💬  Exporta conversas do [bold cyan]ChatGPT[/] (chatgpt.com).
    """
    _setup_logging(verbose)
    from ai_chat_exporter.exporters import chatgpt as exp

    cfg = ExportConfig(
        output_dir=output_dir,
        login_timeout_sec=login_timeout,
        page_delay_ms=delay,
        use_checkpoint=checkpoint,
        headless=headless,
        profile_dir=profile_dir,
        cdp_url=cdp_url,
        incremental=incremental,
    )
    asyncio.run(exp.run(cfg))


# ── Standalone shortcuts (entry-points alternativos) ──────────────────────────


def perplexity_main() -> None:
    """python -m ai_chat_exporter.exporters.perplexity"""
    perplexity()


def grok_main() -> None:
    """python -m ai_chat_exporter.exporters.grok"""
    grok()


def chatgpt_main() -> None:
    """python -m ai_chat_exporter.exporters.chatgpt"""
    chatgpt()


# ── Qwen ──────────────────────────────────────────────────────────────────────


@app.command()
def qwen(
    output_dir: _OPT_OUTPUT = "qwen_export",
    login_timeout: _OPT_TIMEOUT = 180,
    delay: _OPT_DELAY = 1200,
    checkpoint: _OPT_CHECKPOINT = True,
    headless: _OPT_HEADLESS = False,
    verbose: _OPT_VERBOSE = False,
    profile_dir: _OPT_PROFILE = None,
    cdp_url: _OPT_CDP = None,
    incremental: _OPT_INCREMENTAL = True,
) -> None:
    """
    🧠  Exporta conversas do [bold cyan]Qwen Chat[/] (chat.qwen.ai).
    """
    _setup_logging(verbose)
    from ai_chat_exporter.exporters import qwen as exp

    cfg = ExportConfig(
        output_dir=output_dir,
        login_timeout_sec=login_timeout,
        page_delay_ms=delay,
        use_checkpoint=checkpoint,
        headless=headless,
        profile_dir=profile_dir,
        cdp_url=cdp_url,
        incremental=incremental,
    )
    asyncio.run(exp.run(cfg))


def qwen_main() -> None:
    """python -m ai_chat_exporter.exporters.qwen"""
    qwen()


if __name__ == "__main__":
    app()
