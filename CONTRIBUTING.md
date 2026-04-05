# Contributing

## Setup

```bash
git clone https://github.com/seu-usuario/ai-chat-exporter.git
cd ai-chat-exporter

# Instala uv (caso não tenha)
curl -LsSf https://astral.sh/uv/install.sh | sh

# Instala projeto + deps de dev
uv sync --all-extras

# Instala o browser Chromium
uv run playwright install chromium
```

## Estrutura

```
src/ai_chat_exporter/
├── cli.py          ← entry-points (Typer)
├── browser.py      ← launch, login, api_fetch
├── checkpoint.py   ← save / load / delete
├── display.py      ← Rich UI (banner, progress, tabelas)
├── models.py       ← TypedDicts e dataclasses
└── exporters/
    ├── perplexity.py
    ├── grok.py
    └── chatgpt.py
```

## Adicionar um novo exportador

1. Crie `src/ai_chat_exporter/exporters/nova_plataforma.py`
2. Implemente a função `async def run(cfg: ExportConfig) -> None`
3. Adicione um comando em `cli.py` seguindo o padrão dos existentes
4. Adicione o entry-point em `pyproject.toml`

## Desenvolvimento

```bash
# Lint
uv run ruff check src/

# Format
uv run ruff format src/

# Testes
uv run pytest -v

# Testar um exportador específico
uv run ai-export perplexity --verbose
uv run ai-export grok --verbose
uv run ai-export chatgpt --verbose

# Ver todos os comandos
uv run ai-export --help
```

## Pull Requests

- Um PR por feature/fix
- Adicione testes em `tests/` se aplicável
- Rode `ruff check` e `ruff format` antes de commitar
