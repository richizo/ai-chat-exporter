"""Exportador de conversas do ChatGPT (chat.openai.com) — 2FA incluso."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from loguru import logger
from playwright.async_api import Page
from playwright.async_api import TimeoutError as PWTimeout

from ai_chat_exporter import browser as br
from ai_chat_exporter import checkpoint, display
from ai_chat_exporter.models import Conversation, ExportConfig, ExportOutput, ThreadMeta

PLATFORM = "ChatGPT"
BASE_URL = "https://chatgpt.com"
BACKEND = f"{BASE_URL}/backend-api"


# ─────────────────────────────────────────────────────────────────────────────
# Coleta lista de conversas via interceptação + scroll
# ─────────────────────────────────────────────────────────────────────────────


async def _fetch_conversation_list(page: Page) -> list[ThreadMeta]:
    """
    Coleta TODAS as conversas do ChatGPT.

    Estratégia:
    1. Registra interceptor de respostas para /backend-api/conversations —
       captura automaticamente cada batch que o frontend solicita.
    2. Recarrega BASE_URL para garantir que o load inicial seja capturado.
    3. Rola a sidebar com mouse.wheel() (dispara IntersectionObserver/scroll
       events) até 3 rodadas consecutivas sem novas conversas.
    4. Fallback DOM caso nenhuma resposta tenha sido interceptada.
    """
    logger.info("Buscando conversas do ChatGPT (interceptação + scroll)...")
    captured: dict[str, ThreadMeta] = {}

    async def _on_response(response) -> None:
        if response.status != 200:
            return
        if "/backend-api/conversations" not in response.url:
            return
        try:
            data = await response.json()
            items = br.normalize_api_response(data)
            new = 0
            for item in items:
                cid = item.get("id", "")
                if cid and cid not in captured:
                    captured[cid] = ThreadMeta(
                        id=cid,
                        title=item.get("title") or "Sem título",
                        created_at=_ts(item.get("create_time")),
                        space_id=None,
                        space_name=None,
                    )
                    new += 1
            if new:
                logger.debug(f"Interceptado: +{new} conversas ({len(captured)} total)")
        except Exception:
            pass

    page.on("response", _on_response)
    try:
        await page.goto(BASE_URL, wait_until="domcontentloaded", timeout=30_000)
        await page.wait_for_timeout(3_000)

        prev_count = 0
        stable_rounds = 0

        while stable_rounds < 3:
            # Obtém posição central da sidebar para usar mouse.wheel()
            sidebar_pos = await page.evaluate("""
                () => {
                    const sel = [
                        'nav[aria-label="Chat history"]',
                        '[class*="ConversationList"]', '[class*="conversationList"]',
                        '[class*="sidebar"]', '[class*="Sidebar"]',
                        'aside', 'nav',
                    ];
                    const el = sel.map(s => document.querySelector(s)).find(Boolean);
                    if (!el) return null;
                    const r = el.getBoundingClientRect();
                    return { x: Math.round(r.left + r.width / 2),
                             y: Math.round(r.top  + r.height / 2) };
                }
            """)

            if sidebar_pos:
                await page.mouse.move(sidebar_pos["x"], sidebar_pos["y"])
                await page.mouse.wheel(0, 8_000)
            else:
                # Fallback: JS scrollBy
                await page.evaluate("""
                    () => {
                        const sel = [
                            'nav[aria-label="Chat history"]', 'aside', 'nav',
                        ];
                        const el = sel.map(s => document.querySelector(s)).find(Boolean);
                        for (let i = 0; i < 6; i++) {
                            if (el) el.scrollBy(0, 2000);
                            else window.scrollBy(0, 2000);
                        }
                    }
                """)

            await page.wait_for_timeout(1_500)

            if len(captured) > prev_count:
                logger.debug(f"Scroll: {len(captured)} conversas capturadas até agora")
                prev_count = len(captured)
                stable_rounds = 0
            else:
                stable_rounds += 1

    finally:
        page.remove_listener("response", _on_response)

    if captured:
        convs = list(captured.values())
        logger.success(f"{len(convs)} conversa(s) encontrada(s)")
        return convs

    logger.warning("Interceptação vazia. Tentando DOM...")
    return await _fetch_from_dom(page)


def _ts(val) -> str:
    """Converte timestamp Unix para ISO8601."""
    if not val:
        return ""
    try:
        return datetime.fromtimestamp(float(val), UTC).isoformat().replace('+00:00', 'Z')
    except Exception:
        return str(val)


async def _fetch_from_dom(page: Page) -> list[ThreadMeta]:
    """Fallback DOM: rola sidebar com mouse.wheel() até estabilizar."""
    await page.goto(BASE_URL, wait_until="domcontentloaded", timeout=30_000)
    await page.wait_for_timeout(3_000)

    _count_js = r"""
        () => {
            const seen = new Set();
            for (const a of document.querySelectorAll('a[href*="/c/"]')) {
                const m = a.href.match(/\/c\/([a-zA-Z0-9_-]+)/);
                if (m) seen.add(m[1]);
            }
            return seen.size;
        }
    """
    prev_count = 0
    stable_rounds = 0

    while stable_rounds < 3:
        sidebar_pos = await page.evaluate("""
            () => {
                const sel = [
                    'nav[aria-label="Chat history"]',
                    '[class*="ConversationList"]', '[class*="conversationList"]',
                    '[class*="sidebar"]', '[class*="Sidebar"]',
                    'aside', 'nav',
                ];
                const el = sel.map(s => document.querySelector(s)).find(Boolean);
                if (!el) return null;
                const r = el.getBoundingClientRect();
                return { x: Math.round(r.left + r.width / 2),
                         y: Math.round(r.top  + r.height / 2) };
            }
        """)
        if sidebar_pos:
            await page.mouse.move(sidebar_pos["x"], sidebar_pos["y"])
            await page.mouse.wheel(0, 8_000)
        else:
            await page.evaluate("""
                () => {
                    const el = document.querySelector('nav, aside');
                    if (el) el.scrollBy(0, 5000);
                    else window.scrollBy(0, 5000);
                }
            """)
        await page.wait_for_timeout(1_500)

        current = await page.evaluate(_count_js)
        if current > prev_count:
            prev_count = current
            stable_rounds = 0
        else:
            stable_rounds += 1

    threads = await page.evaluate(r"""
        () => {
            const seen = new Set(), res = [];
            for (const a of document.querySelectorAll('a[href*="/c/"]')) {
                const m = a.href.match(/\/c\/([a-zA-Z0-9_-]+)/);
                if (m && !seen.has(m[1])) {
                    seen.add(m[1]);
                    res.push({
                        id:    m[1],
                        title: a.innerText.trim() || 'Sem título',
                        created_at: '', space_id: null, space_name: null,
                    });
                }
            }
            return res;
        }
    """)
    logger.info(f"{len(threads)} conversa(s) no DOM")
    return [ThreadMeta(**t) for t in threads]


# ─────────────────────────────────────────────────────────────────────────────
# Extração de conteúdo de uma conversa
# ─────────────────────────────────────────────────────────────────────────────


async def _extract(
    page: Page, thread: ThreadMeta, delay_ms: int, max_retries: int
) -> Conversation | None:
    cid = thread["id"]

    # 1ª tentativa: backend-api (retorna JSON estruturado completo)
    api_url = f"{BACKEND}/conversation/{cid}"
    resp = await br.api_fetch(page, api_url, f"detalhe {cid}")
    if resp:
        conv = _parse_backend_response(resp, thread)
        if conv:
            logger.debug(f"Extraído via backend-api: {cid}")
            return conv

    # 2ª tentativa: navega e raspa o DOM
    url = f"{BASE_URL}/c/{cid}"
    for attempt in range(1, max_retries + 1):
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            await page.wait_for_timeout(delay_ms)
            await page.wait_for_selector(
                "[data-message-author-role], [class*='markdown'], [class*='message'], article",
                timeout=15_000,
            )
            data = await page.evaluate("""
                () => {
                    // ChatGPT usa data-message-author-role="user" / "assistant"
                    const msgs = [...document.querySelectorAll('[data-message-author-role]')];
                    const turns = msgs.map(el => ({
                        role:    el.dataset.messageAuthorRole || 'user',
                        content: el.innerText.trim(),
                    })).filter(t => t.content);

                    // Fallback se não houver data-message-author-role
                    if (!turns.length) {
                        const articles = [...document.querySelectorAll('article')];
                        articles.forEach((art, i) => {
                            turns.push({
                                role:    i % 2 === 0 ? 'user' : 'assistant',
                                content: art.innerText.trim(),
                            });
                        });
                    }

                    return {
                        turns: turns.filter(t => t.content),
                        title: document.title.replace(/\\s*[-|]\\s*ChatGPT.*$/i, '').trim(),
                        url:   window.location.href,
                    };
                }
            """)
            return Conversation(
                id=cid,
                title=thread.get("title") or data.get("title") or "Sem título",
                url=data.get("url", url),
                created_at=thread.get("created_at", ""),
                exported_at=datetime.now(UTC).isoformat().replace('+00:00', 'Z'),
                space_id=None,
                space_name=None,
                turns=data.get("turns", []),
                sources=[],
            )
        except PWTimeout:
            logger.warning(f"Timeout (tentativa {attempt}/{max_retries}) — {cid}")
            if attempt < max_retries:
                await page.wait_for_timeout(3_000 * attempt)
        except Exception as e:
            logger.warning(f"Erro (tentativa {attempt}/{max_retries}): {e}")
            if attempt < max_retries:
                await page.wait_for_timeout(2_000 * attempt)

    logger.error(f"Falha definitiva: {cid}")
    return None


def _parse_backend_response(resp: dict, thread: ThreadMeta) -> Conversation | None:
    """
    Parseia a resposta de /backend-api/conversation/<id>.
    O formato é: { mapping: { <node_id>: { message: { author, content } } } }
    """
    if not isinstance(resp, dict):
        return None

    mapping = resp.get("mapping", {})
    if not mapping:
        return None

    # Reconstrói a ordem correta usando parent/children
    nodes = {}
    for node_id, node in mapping.items():
        msg = node.get("message")
        if not msg:
            continue
        author = msg.get("author", {}).get("role", "")
        content = msg.get("content", {})
        text = ""
        if isinstance(content, dict):
            parts = content.get("parts", [])
            text = " ".join(p for p in parts if isinstance(p, str))
        elif isinstance(content, str):
            text = content
        if author in ("user", "assistant") and text.strip():
            nodes[node_id] = {
                "role": author,
                "content": text.strip(),
                "parent": node.get("parent"),
                "order": msg.get("create_time") or 0,
            }

    # Ordena por create_time
    turns = [
        {"role": n["role"], "content": n["content"]}
        for n in sorted(nodes.values(), key=lambda x: x["order"])
    ]

    if not turns:
        return None

    return Conversation(
        id=thread["id"],
        title=resp.get("title") or thread.get("title") or "Sem título",
        url=f"{BASE_URL}/c/{thread['id']}",
        created_at=_ts(resp.get("create_time") or resp.get("created_at")),
        exported_at=datetime.now(UTC).isoformat().replace('+00:00', 'Z'),
        space_id=None,
        space_name=None,
        turns=turns,
        sources=[],
    )


# ─────────────────────────────────────────────────────────────────────────────
# Entry-point
# ─────────────────────────────────────────────────────────────────────────────


async def run(cfg: ExportConfig) -> None:
    from playwright.async_api import async_playwright

    output_dir = Path(cfg.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    output_file = output_dir / f"chatgpt_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    checkpoint_file = output_dir / "checkpoint.json"

    display.banner(PLATFORM)

    async with async_playwright() as pw:
        handle = await br.launch(
            pw,
            headless=cfg.headless,
            profile_dir=cfg.profile_dir,
            cdp_url=cfg.cdp_url,
        )
        ctx = handle.context
        page = await ctx.new_page()

        logger.info(f"Abrindo {BASE_URL}...")
        await page.goto(BASE_URL, wait_until="domcontentloaded")

        display.login_instructions(PLATFORM, cfg.login_timeout_sec)
        ok = await br.wait_for_login(
            page,
            selectors=[
                # Elementos presentes APENAS após login autenticado
                "nav[aria-label='Chat history']",
                "[data-testid='profile-button']",
                "[class*='ConversationItem']",
                # Links de conversa (só existem quando logado e com histórico)
                "a[href*='/c/']",
            ],
            timeout_sec=cfg.login_timeout_sec,
        )
        if not ok:
            display.login_timeout()
            await handle.close()
            return
        display.login_success()

        unique = await _fetch_conversation_list(page)
        if not unique:
            logger.error("Nenhuma conversa encontrada.")
            await handle.close()
            return

        # ── Incremental: pula IDs já exportados ───────────────────────────────
        prev_exported_ids: set[str] = set()
        if cfg.incremental:
            prev_exported_ids = checkpoint.load_exported_ids(output_dir, PLATFORM)
            display.incremental_notice(len(prev_exported_ids & {t["id"] for t in unique}))

        display.summary_table(PLATFORM, {"— Todas as conversas —": len(unique)}, len(unique))

        conversations: list[Conversation] = []
        failed: list[ThreadMeta] = []
        if cfg.use_checkpoint:
            conversations, failed = checkpoint.load(checkpoint_file)
            if conversations:
                display.checkpoint_notice(len(conversations))

        done_ids = {c["id"] for c in conversations} | prev_exported_ids
        pending = [t for t in unique if t["id"] not in done_ids]
        done = len(done_ids)

        with display.make_progress() as progress:
            task = progress.add_task(f"Exportando {PLATFORM}...", total=len(pending))
            for thread in pending:
                done += 1
                progress.update(task, description=f"[cyan]{thread['title'][:55]}")
                conv = await _extract(page, thread, cfg.page_delay_ms, cfg.max_retries)
                if conv:
                    conversations.append(conv)
                else:
                    failed.append(thread)
                progress.advance(task)
                if cfg.use_checkpoint and done % 10 == 0:
                    checkpoint.save(conversations, failed, checkpoint_file)
                    display.checkpoint_saved(len(conversations))
                await page.wait_for_timeout(cfg.page_delay_ms)

        await handle.close()

        output = ExportOutput(
            exported_at=datetime.now(UTC).isoformat().replace('+00:00', 'Z'),
            platform=PLATFORM,
            total_exported=len(conversations),
            total_failed=len(failed),
            summary={"all": len(conversations)},
            failed_threads=failed,
            conversations=conversations,
            by_space={},
        )
        output_file.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
        if cfg.use_checkpoint:
            checkpoint.delete(checkpoint_file)

        display.final_report(PLATFORM, str(output_file.resolve()), len(conversations), len(failed))
