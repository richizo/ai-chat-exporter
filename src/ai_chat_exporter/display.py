"""Componentes de UI com Rich — progress bars, painéis, tabelas, etc."""

from __future__ import annotations

from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
)
from rich.table import Table
from rich.text import Text

console = Console()


def banner(platform: str) -> None:
    """Exibe o banner de boas-vindas."""
    icons = {"Perplexity": "🔍", "Grok": "🤖", "ChatGPT": "💬", "Qwen": "🧠"}
    icon = icons.get(platform, "📦")

    console.print()
    console.print(
        Panel.fit(
            f"[bold cyan]{icon}  {platform} — Exportador de Conversas[/]\n"
            f"[dim]Login manual · 2FA · Checkpoint · Spaces[/]",
            border_style="cyan",
            padding=(1, 4),
        )
    )
    console.print()


def login_instructions(platform: str, timeout: int) -> None:
    """Exibe instruções de login."""
    console.print(
        Panel(
            f"[bold yellow]🔐  Faça login no browser que foi aberto.[/]\n\n"
            f"  [dim]• Você tem [bold]{timeout}s[/] para completar o login\n"
            f"  • Se precisar de [bold]2FA[/] (TOTP / SMS), complete normalmente\n"
            f"  • O script continua [bold]automaticamente[/] após detectar o login[/]",
            title=f"[bold]{platform} — Login[/]",
            border_style="yellow",
            padding=(0, 2),
        )
    )


def login_success() -> None:
    console.print("[bold green]✅  Login detectado![/]\n")


def login_timeout() -> None:
    console.print("[bold red]❌  Timeout aguardando login. Encerrando.[/]")


def summary_table(platform: str, by_space: dict[str, int], total: int) -> None:
    """Exibe tabela de resumo antes de exportar."""
    table = Table(
        title=f"[bold]{platform} — {total} conversa(s) a exportar[/]",
        box=box.ROUNDED,
        border_style="cyan",
        show_lines=True,
    )
    table.add_column("Origem", style="bold white", no_wrap=True)
    table.add_column("Conversas", justify="right", style="cyan")

    for name, count in sorted(by_space.items(), key=lambda x: -x[1]):
        label = Text(name, style="dim" if name == "— Geral —" else "")
        table.add_row(label, str(count))

    console.print(table)
    console.print()


def make_progress() -> Progress:
    """Cria e retorna uma barra de progresso Rich."""
    return Progress(
        SpinnerColumn(),
        TextColumn("[bold cyan]{task.description}"),
        BarColumn(bar_width=36),
        MofNCompleteColumn(),
        TaskProgressColumn(),
        TimeElapsedColumn(),
        TimeRemainingColumn(),
        console=console,
        transient=False,
    )


def checkpoint_notice(n: int) -> None:
    console.print(f"  [dim]♻️   Retomando checkpoint: [bold]{n}[/] conversa(s) já exportada(s)[/]")


def incremental_notice(n: int) -> None:
    if n:
        console.print(
            f"  [dim]⏭️   Modo incremental: [bold]{n}[/] conversa(s) "
            f"já exportadas anteriormente serão ignoradas[/]"
        )


def checkpoint_saved(n: int) -> None:
    console.print(f"  [dim]💾  Checkpoint: [bold]{n}[/] salvas[/]")


def final_report(platform: str, output_path: str, total: int, failed: int) -> None:
    """Exibe o relatório final."""
    lines = [
        f"[bold green]✅  {total} conversa(s) exportada(s)[/]",
    ]
    if failed:
        lines.append(f"[bold yellow]⚠️   {failed} falha(s) — listadas no JSON[/]")
    lines.append(f"\n[dim]📄  [underline]{output_path}[/][/]")

    console.print()
    console.print(
        Panel(
            "\n".join(lines),
            title=f"[bold green]{platform} — Exportação concluída[/]",
            border_style="green",
            padding=(1, 2),
        )
    )
    console.print()
