# ai-chat-exporter

Browser automation tool that exports your complete AI chat history from Perplexity, Grok, ChatGPT, and Qwen to structured JSON. Drives a real Chromium instance you log into manually — no API keys, no credential storage, 2FA works out of the box.

## How it works

Each exporter follows the same flow:

1. Launches Chromium (or connects to one already running) and opens the platform.
2. Waits for you to log in. Once authenticated, proceeds automatically.
3. Collects the full conversation list by intercepting the platform's own API responses while scrolling the sidebar. Falls back to DOM scraping when the API is unreachable or returns nothing.
4. Navigates to each conversation and extracts turns (role + content) and source citations.
5. Saves a checkpoint every 10 conversations so interrupted exports can resume without re-fetching what was already done.

The checkpoint file is deleted automatically on clean completion. On the next run, the `--incremental` flag (on by default) skips any conversation ID already present in a previous export file in the same output directory.

## Installation

Requires Python ≥ 3.11 and [uv](https://docs.astral.sh/uv/).

```sh
git clone <repo-url>
cd ai-chat-exporter
uv sync
uv run playwright install chromium
```

## Usage

```sh
uv run ai-export perplexity
uv run ai-export grok
uv run ai-export chatgpt
uv run ai-export qwen
```

Each command opens a browser window. Log in normally. If the platform requires 2FA (TOTP, SMS, or hardware key), complete it in the browser — the script detects login by watching for post-auth DOM elements, not by hooking into the authentication flow.

All commands share the same options:

| Option | Default | Description |
|---|---|---|
| `--output-dir`, `-o` | `<platform>_export` | Output directory |
| `--login-timeout`, `-t` | `180` | Seconds to wait for manual login |
| `--delay`, `-d` | `1200` | Milliseconds between conversation fetches |
| `--checkpoint / --no-checkpoint` | on | Save progress and resume on failure |
| `--incremental / --no-incremental` | on | Skip conversations already in previous exports |
| `--headless / --no-headless` | off | Run browser without UI |
| `--profile-dir`, `-p` | — | Use an existing Chromium profile directory (`auto` to detect) |
| `--cdp-url` | — | Connect to a running Chromium via CDP (e.g. `http://localhost:9222`) |
| `--verbose`, `-v` | off | Enable DEBUG logging |

### Using an existing browser session

If you're already logged into Chromium, you can reuse that session instead of logging in again each time. Two options:

**Profile directory** — Chromium must be closed before running:

```sh
uv run ai-export chatgpt --profile-dir ~/.config/chromium
# or let it auto-detect:
uv run ai-export chatgpt --profile-dir auto
```

**CDP connection** — start Chromium with remote debugging enabled, leave it running:

```sh
chromium --remote-debugging-port=9222
uv run ai-export chatgpt --cdp-url http://localhost:9222
```

## Output format

```
<platform>_export/
├── <platform>_20240615_143022.json
└── checkpoint.json              ← deleted on clean completion
```

Each JSON file has the following structure:

```json
{
  "exported_at": "2024-06-15T14:30:22Z",
  "platform": "Perplexity",
  "total_exported": 344,
  "total_failed": 2,
  "summary": { "— Geral —": 280, "Trabalho": 44, "Pesquisa": 20 },
  "failed_threads": [
    { "id": "abc123", "title": "...", "created_at": "...", "space_id": null, "space_name": null }
  ],
  "conversations": [
    {
      "id": "o-que-e-tcp-ip-AV9.unQORkesEX7ZQzwSlg",
      "title": "O que é TCP/IP?",
      "url": "https://www.perplexity.ai/search/o-que-e-tcp-ip-AV9.unQORkesEX7ZQzwSlg",
      "created_at": "2024-01-10T08:42:00Z",
      "exported_at": "2024-06-15T14:30:22Z",
      "space_id": null,
      "space_name": null,
      "turns": [
        { "role": "user",      "content": "O que é TCP/IP?" },
        { "role": "assistant", "content": "TCP/IP é um conjunto de protocolos..." }
      ],
      "sources": [
        { "url": "https://tools.ietf.org/html/rfc793", "title": "RFC 793" }
      ]
    }
  ],
  "by_space": {
    "Trabalho": [ ... ]
  }
}
```

`failed_threads` lists conversations that could not be extracted after all retries. Their IDs are excluded from the next incremental run, so re-running with `--no-incremental` is needed to retry them.

## Platform notes

**Perplexity** — collects threads and Spaces from `/library`. Unregisters service workers before navigating to force real network requests (otherwise the SW cache bypasses response interception). Uses `mouse.wheel()` instead of JS `scrollTop` because Perplexity's infinite scroll triggers on `IntersectionObserver`, not on scroll events. Thread IDs contain `.` (base64-like hash), so URL pattern matching includes the period character.

**Grok** — intercepts the conversation list API during sidebar scroll. Also fetches project conversations separately via cursor-based pagination, merging them with the general list at the end.

**ChatGPT** — intercepts `/backend-api/conversations` batches during sidebar scroll. Individual conversations are fetched via `/backend-api/conversation/<id>`, which returns the full message tree with `create_time` ordering. DOM scraping is the fallback.

**Qwen** — no documented internal API, so the interceptor casts a wide net over any response URL containing `/conversations`, `/history`, `/chats`, etc. Conversation ID field names are tried in order: `id`, `conversation_id`, `conversationId`, `chatId`, `uuid`, `sessionId`, `thread_id`. If the first run captures nothing, check `--verbose` output to see what the interceptor is receiving and report an issue.

## Project structure

```
src/ai_chat_exporter/
├── browser.py        # Chromium factory (fresh / persistent profile / CDP), login detection
├── checkpoint.py     # Save, load, and delete export progress
├── cli.py            # CLI commands (typer)
├── display.py        # Terminal UI (Rich)
├── models.py         # TypedDict schemas and ExportConfig dataclass
└── exporters/
    ├── chatgpt.py
    ├── grok.py
    ├── perplexity.py
    └── qwen.py

tests/
├── test_browser.py
├── test_checkpoint.py
├── test_models.py
├── test_perplexity.py
├── test_grok.py
├── test_chatgpt.py
└── test_qwen.py
```

## Development

```sh
uv sync --all-extras

# lint and format
uv run ruff check src/ tests/
uv run ruff format src/ tests/

# tests (no browser required — all unit tests)
uv run pytest -v
```

Adding a new platform means creating `src/ai_chat_exporter/exporters/<platform>.py` with a `run(cfg: ExportConfig)` async function, then wiring it in `cli.py`. The `browser`, `checkpoint`, and `display` modules are platform-agnostic.

## Limitations

- Platform UI and API changes may break selectors or response parsing. The exporters are written to degrade gracefully (API failure → DOM scraping → checkpoint the failure), but a breaking change will require a code update.
- The incremental mode skips by conversation ID only. If a conversation's content was updated after a previous export, it will not be re-fetched unless you pass `--no-incremental`.
- Conversations marked as failed are recorded in `failed_threads` but not retried automatically on the next run (incremental mode skips them). Pass `--no-incremental` to retry.
- Headless mode (`--headless`) works for profile and CDP sessions. For fresh sessions requiring manual login, it has no effect (the browser must be visible).

## License

MIT
