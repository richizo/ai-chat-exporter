"""Exportador de conversas do Qwen Chat (chat.qwen.ai)."""

from __future__ import annotations

import contextlib
import json
from datetime import UTC, datetime
from pathlib import Path

from loguru import logger
from playwright.async_api import Page
from playwright.async_api import TimeoutError as PWTimeout

from ai_chat_exporter import browser as br
from ai_chat_exporter import checkpoint, display
from ai_chat_exporter.models import Conversation, ExportConfig, ExportOutput, ThreadMeta

PLATFORM = "Qwen"
BASE_URL = "https://chat.qwen.ai"

# Fragmentos presentes nas URLs de API que listam conversas
_LIST_URL_HINTS = (
    "/conversations",
    "/chat-list",
    "/history",
    "/threads",
    "/sessions",
    "/chats",
)

# Templates de endpoint para detalhe de conversa (tentados em ordem)
_DETAIL_ENDPOINT_TPLS = [
    "/api/chat/conversations/{id}",
    "/api/conversations/{id}",
    "/api/v1/conversations/{id}",
    "/api/chats/{id}",
]

# Padrões de URL de conversa para coleta no DOM
_CONV_URL_PATS_JS = [
    r"/c/([a-zA-Z0-9_-]{8,})",
    r"/chat/([a-zA-Z0-9_-]{8,})",
    r"/conversation/([a-zA-Z0-9_-]{8,})",
    r"conversationId=([a-zA-Z0-9_-]{8,})",
]


# ─────────────────────────────────────────────────────────────────────────────
# Coleta lista de conversas via interceptação + scroll
# ─────────────────────────────────────────────────────────────────────────────


def _parse_thread_from_item(item: dict) -> ThreadMeta | None:
    """Tenta extrair um ThreadMeta de um item JSON genérico."""
    cid = (
        item.get("id")
        or item.get("conversation_id")
        or item.get("conversationId")
        or item.get("chatId")
        or item.get("uuid")
        or item.get("sessionId")
        or item.get("thread_id")
    )
    if not cid:
        return None
    title = (
        item.get("title")
        or item.get("name")
        or item.get("summary")
        or item.get("firstMessage")
        or item.get("first_message")
        or "Sem título"
    )
    ts = (
        item.get("created_at")
        or item.get("createdAt")
        or item.get("create_time")
        or item.get("timestamp")
        or ""
    )
    return ThreadMeta(id=str(cid), title=str(title), created_at=str(ts),
                      space_id=None, space_name=None)


async def _fetch_conversation_list(page: Page) -> list[ThreadMeta]:
    """
    Coleta TODAS as conversas do Qwen Chat.

    Estratégia:
    1. Registra interceptor amplo — captura qualquer resposta JSON com lista
       de conversas retornada durante o carregamento e scroll.
    2. Recarrega BASE_URL para disparar a chamada inicial.
    3. Rola a sidebar com mouse.wheel() (dispara IntersectionObserver/scroll
       events) até 3 rodadas consecutivas sem novas conversas.
    4. Fallback DOM caso a interceptação não capture nada.
    """
    logger.info("Buscando conversas do Qwen Chat (interceptação + scroll)...")
    captured: dict[str, ThreadMeta] = {}

    async def _on_response(response) -> None:
        if response.status != 200:
            return
        url = response.url
        # Filtra apenas URLs que parecem ser de listagem de conversas
        if not any(h in url for h in _LIST_URL_HINTS):
            return
        content_type = response.headers.get("content-type", "")
        if "json" not in content_type:
            return
        try:
            data = await response.json()
            items = br.normalize_api_response(data)
            new = 0
            for item in items:
                th = _parse_thread_from_item(item)
                if th and th["id"] not in captured:
                    captured[th["id"]] = th
                    new += 1
            if new:
                logger.debug(f"Interceptado: +{new} conversas ({len(captured)} total) — {url.split('?')[0]}")
        except Exception:
            pass

    page.on("response", _on_response)
    try:
        await page.goto(BASE_URL, wait_until="domcontentloaded", timeout=30_000)
        await page.wait_for_timeout(3_000)

        prev_count = 0
        stable_rounds = 0

        while stable_rounds < 3:
            # Posição da sidebar para mouse.wheel()
            sidebar_pos = await page.evaluate("""
                () => {
                    const sel = [
                        '[class*="ConversationList"]', '[class*="conversationList"]',
                        '[class*="ChatList"]',         '[class*="chatList"]',
                        '[class*="HistoryList"]',      '[class*="historyList"]',
                        '[class*="sidebar"]',          '[class*="Sidebar"]',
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
                        const sel = ['[class*="sidebar"]', '[class*="Sidebar"]', 'aside', 'nav'];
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

    logger.warning("Interceptação vazia. Extraindo do DOM...")
    return await _fetch_from_dom(page)


async def _fetch_from_dom(page: Page) -> list[ThreadMeta]:
    """Fallback DOM: rola sidebar com mouse.wheel() até estabilizar."""
    await page.goto(BASE_URL, wait_until="domcontentloaded", timeout=30_000)
    await page.wait_for_timeout(3_000)

    pat_js_list = ", ".join(f"/{p}/" for p in _CONV_URL_PATS_JS)
    _count_js = f"""
        () => {{
            const pats = [{pat_js_list}];
            const seen = new Set();
            for (const a of document.querySelectorAll('a[href]')) {{
                for (const p of pats) {{
                    const m = a.href.match(p);
                    if (m) seen.add(m[1]);
                }}
            }}
            return seen.size;
        }}
    """

    prev_count = 0
    stable_rounds = 0

    while stable_rounds < 3:
        sidebar_pos = await page.evaluate("""
            () => {
                const sel = [
                    '[class*="ConversationList"]', '[class*="chatList"]',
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
                    const el = document.querySelector('aside, nav');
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

    threads = await page.evaluate(f"""
        () => {{
            const pats = [{pat_js_list}];
            const seen = new Set(), res = [];
            for (const a of document.querySelectorAll('a[href]')) {{
                for (const p of pats) {{
                    const m = a.href.match(p);
                    if (m && !seen.has(m[1])) {{
                        seen.add(m[1]);
                        res.push({{
                            id:         m[1],
                            title:      a.innerText?.trim() || a.textContent?.trim() || 'Sem título',
                            created_at: '',
                            space_id:   null,
                            space_name: null,
                        }});
                    }}
                }}
            }}
            return res;
        }}
    """)
    logger.info(f"{len(threads)} conversa(s) extraída(s) do DOM")
    return [ThreadMeta(**t) for t in threads]


# ─────────────────────────────────────────────────────────────────────────────
# Extração de conteúdo de uma conversa
# ─────────────────────────────────────────────────────────────────────────────


async def _extract(
    page: Page, thread: ThreadMeta, delay_ms: int, max_retries: int
) -> Conversation | None:
    cid = thread["id"]

    # 1ª tentativa: API REST interna
    for ep_tpl in _DETAIL_ENDPOINT_TPLS:
        ep = ep_tpl.format(id=cid)
        resp = await br.api_fetch(page, f"{BASE_URL}{ep}", f"detalhe {cid}")
        if not resp:
            continue
        conv = _parse_api_response(resp, thread)
        if conv:
            logger.debug(f"Extraído via API: {cid}")
            return conv

    # 2ª tentativa: navega e raspa o DOM
    for url_path in (f"/c/{cid}", f"/chat/{cid}", f"/conversation/{cid}"):
        url = f"{BASE_URL}{url_path}"
        for attempt in range(1, max_retries + 1):
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
                await page.wait_for_timeout(delay_ms)

                # Redireccionou para home/404 → tenta próximo path
                if not any(p in page.url for p in ("/c/", "/chat/", "/conversation/")):
                    break

                # Aguarda qualquer conteúdo de mensagem
                with contextlib.suppress(PWTimeout):
                    await page.wait_for_selector(
                        "[class*='message'], [class*='Message'], "
                        "[class*='bubble'], [class*='Bubble'], "
                        "[class*='turn'], [class*='Turn'], "
                        "article, main p",
                        timeout=15_000,
                    )  # Tenta extrair mesmo assim

                data = await page.evaluate("""
                    () => {
                        // Seletores de mensagens do usuário (ordem: específico → genérico)
                        const uSels = [
                            '[class*="UserMessage"]',    '[class*="userMessage"]',
                            '[class*="HumanMessage"]',   '[class*="humanMessage"]',
                            '[class*="human-turn"]',     '[class*="user-turn"]',
                            '[data-role="user"]',        '[data-author-role="user"]',
                            '[data-message-author-role="user"]',
                        ].join(',');

                        // Seletores de mensagens do assistente
                        const aSels = [
                            '[class*="AssistantMessage"]', '[class*="assistantMessage"]',
                            '[class*="BotMessage"]',       '[class*="botMessage"]',
                            '[class*="QwenMessage"]',      '[class*="qwenMessage"]',
                            '[class*="AiMessage"]',        '[class*="aiMessage"]',
                            '[class*="ai-turn"]',          '[class*="assistant-turn"]',
                            '[data-role="assistant"]',     '[data-author-role="assistant"]',
                            '[data-message-author-role="assistant"]',
                        ].join(',');

                        const userEls = [...document.querySelectorAll(uSels)];
                        const botEls  = [...document.querySelectorAll(aSels)];

                        let turns = [];

                        if (userEls.length || botEls.length) {
                            const n = Math.max(userEls.length, botEls.length);
                            for (let i = 0; i < n; i++) {
                                if (userEls[i]) turns.push({ role: 'user',      content: userEls[i].innerText.trim() });
                                if (botEls[i])  turns.push({ role: 'assistant', content: botEls[i].innerText.trim() });
                            }
                        }

                        // Fallback: articles alternados
                        if (!turns.length) {
                            const articles = [...document.querySelectorAll('article')];
                            articles.forEach((art, i) => {
                                turns.push({
                                    role:    i % 2 === 0 ? 'user' : 'assistant',
                                    content: art.innerText.trim(),
                                });
                            });
                        }

                        // Fallback: parágrafos em <main>
                        if (!turns.length) {
                            const main = document.querySelector('main');
                            if (main) turns.push({ role: 'assistant', content: main.innerText.trim() });
                        }

                        const srcEls = [...document.querySelectorAll('a[href^="http"]')];
                        const sources = [...new Set(
                            srcEls.map(e => JSON.stringify({ url: e.href, title: e.innerText.trim() }))
                        )].map(s => JSON.parse(s))
                          .filter(s => s.url && !s.url.startsWith(window.location.origin))
                          .slice(0, 50);

                        return {
                            turns:   turns.filter(t => t.content),
                            sources: sources,
                            title:   document.title.replace(/\\s*[-|]\\s*(Qwen|Tongyi).*$/i, '').trim(),
                            url:     window.location.href,
                        };
                    }
                """)

                if not data.get("turns"):
                    logger.warning(f"Sem conteúdo (tentativa {attempt}/{max_retries}) — {cid}")
                    if attempt < max_retries:
                        await page.wait_for_timeout(2_000 * attempt)
                    continue

                return Conversation(
                    id=cid,
                    title=thread.get("title") or data.get("title") or "Sem título",
                    url=data.get("url", url),
                    created_at=thread.get("created_at", ""),
                    exported_at=datetime.now(UTC).isoformat().replace('+00:00', 'Z'),
                    space_id=None,
                    space_name=None,
                    turns=data.get("turns", []),
                    sources=data.get("sources", []),
                )

            except PWTimeout:
                logger.warning(f"Timeout (tentativa {attempt}/{max_retries}) — {cid}")
                if attempt < max_retries:
                    await page.wait_for_timeout(3_000 * attempt)
            except Exception as e:
                logger.warning(f"Erro (tentativa {attempt}/{max_retries}): {e}")
                if attempt < max_retries:
                    await page.wait_for_timeout(2_000 * attempt)
        else:
            continue
        break  # URL retornou redirecionamento — não tenta os próximos paths

    logger.error(f"Falha definitiva: {cid}")
    return None


def _parse_api_response(resp: dict | list, thread: ThreadMeta) -> Conversation | None:
    """Parseia resposta JSON da API interna para Conversation."""
    if not isinstance(resp, dict):
        return None

    messages = (
        resp.get("messages")
        or resp.get("turns")
        or resp.get("history")
        or (resp.get("data", {}).get("messages") if isinstance(resp.get("data"), dict) else None)
        or []
    )
    if not messages:
        return None

    turns = []
    for m in messages:
        role = (
            m.get("role")
            or ("user" if m.get("sender") in ("human", "user") else "assistant")
        )
        content = m.get("content") or m.get("text") or m.get("message") or ""
        if isinstance(content, list):
            # Formato multimodal: lista de {type, text}
            content = " ".join(
                c.get("text", "") for c in content if isinstance(c, dict)
            )
        if content and role in ("user", "assistant"):
            turns.append({"role": role, "content": str(content).strip()})

    if not turns:
        return None

    return Conversation(
        id=thread["id"],
        title=resp.get("title") or thread.get("title") or "Sem título",
        url=f"{BASE_URL}/c/{thread['id']}",
        created_at=str(
            resp.get("created_at") or resp.get("createdAt")
            or resp.get("create_time") or thread.get("created_at", "")
        ),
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
    output_file = output_dir / f"qwen_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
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
                # Elementos presentes apenas após login autenticado
                "[class*='ConversationList']", "[class*='conversationList']",
                "[class*='ChatList']",         "[class*='chatList']",
                "[class*='HistoryList']",      "[class*='historyList']",
                "[class*='NewChat']",          "[class*='newChat']",
                "a[href*='/c/']",
                "[data-testid*='new-chat']",
                "[data-testid*='conversation']",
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

        # ── Checkpoint ────────────────────────────────────────────────────────
        conversations: list[Conversation] = []
        failed: list[ThreadMeta] = []
        if cfg.use_checkpoint:
            conversations, failed = checkpoint.load(checkpoint_file)
            if conversations:
                display.checkpoint_notice(len(conversations))

        done_ids = {c["id"] for c in conversations} | prev_exported_ids
        pending = [t for t in unique if t["id"] not in done_ids]
        done = len(done_ids)

        # ── Loop de extração ──────────────────────────────────────────────────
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

        # ── Salva JSON final ──────────────────────────────────────────────────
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
