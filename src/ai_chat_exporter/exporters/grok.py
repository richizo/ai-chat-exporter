"""Exportador de conversas do Grok (grok.com) — login via X/Twitter + 2FA."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

from loguru import logger
from playwright.async_api import Page
from playwright.async_api import TimeoutError as PWTimeout

from ai_chat_exporter import browser as br
from ai_chat_exporter import checkpoint, display
from ai_chat_exporter.models import Conversation, ExportConfig, ExportOutput, ThreadMeta

PLATFORM = "Grok"
BASE_URL = "https://grok.com"

# Endpoints para listar conversas gerais (cursor-based)
_LIST_ENDPOINTS = [
    "/rest/app-chat/conversations",
    "/api/conversations",
    "/api/chats",
]
# Endpoints para projetos
_PROJECT_ENDPOINTS = [
    "/rest/app-chat/projects",
    "/api/projects",
    "/rest/projects",
]
# Endpoints para conversas de um projeto específico
_PROJECT_CONV_ENDPOINT_TPLS = [
    "/rest/app-chat/projects/{id}/conversations",
    "/rest/app-chat/conversations?projectId={id}",
    "/api/projects/{id}/conversations",
]
# Endpoints para detalhe de conversa
_DETAIL_ENDPOINT_TPLS = [
    "/rest/app-chat/conversations/{id}",
    "/api/conversations/{id}",
    "/api/chats/{id}",
]


# ─────────────────────────────────────────────────────────────────────────────
# Paginação cursor-based genérica
# ─────────────────────────────────────────────────────────────────────────────


async def _cursor_paginate(page: Page, base_url: str, label: str) -> list[dict]:
    """
    Faz fetch completo de um endpoint cursor-based do Grok.
    Tenta várias chaves de cursor (nextCursor, cursor, pageToken, etc.).
    Usa pageSize=50 para garantir compatibilidade (alguns endpoints limitam a isso).
    """
    all_items: list[dict] = []
    sep = "&" if "?" in base_url else "?"
    url = f"{base_url}{sep}pageSize=50"

    while url:
        resp = await br.api_fetch(page, url, label)
        if not resp:
            break

        batch = br.normalize_api_response(resp)
        if not batch:
            break

        all_items.extend(batch)
        logger.debug(f"{label}: {len(all_items)} itens acumulados")

        # Detecta cursor de próxima página com vários nomes possíveis
        cursor = None
        if isinstance(resp, dict):
            cursor = (
                resp.get("nextCursor")
                or resp.get("next_cursor")
                or resp.get("cursor")
                or resp.get("pageToken")
                or resp.get("next_page_token")
            )

        if cursor:
            url = f"{base_url}{sep}pageSize=50&cursor={cursor}"
            await asyncio.sleep(0.3)
        else:
            break

    return all_items


# ─────────────────────────────────────────────────────────────────────────────
# Coleta lista de conversas gerais
# ─────────────────────────────────────────────────────────────────────────────


async def _fetch_conversation_list(page: Page) -> list[ThreadMeta]:
    """
    Coleta TODAS as conversas gerais do Grok.

    Estratégia:
    1. Intercepta respostas de rede: captura automaticamente qualquer chamada
       à API de conversas que o Grok fizer durante o carregamento e scroll.
    2. Recarrega BASE_URL para garantir que a chamada inicial seja capturada.
    3. Rola a sidebar: o Grok usa lazy-loading — cada trecho rolado dispara
       uma nova chamada API que é capturada pelo interceptor.
    4. Para quando 3 rodadas consecutivas de scroll não trazem novas conversas.
    5. Fallback DOM puro caso nenhuma resposta tenha sido interceptada.
    """
    logger.info("Buscando conversas gerais do Grok (interceptação + scroll)...")
    captured: dict[str, ThreadMeta] = {}

    async def _on_response(response) -> None:
        if response.status != 200:
            return
        url = response.url
        if not any(ep.lstrip("/") in url for ep in _LIST_ENDPOINTS):
            return
        try:
            data = await response.json()
            batch = _parse_conversation_list(br.normalize_api_response(data))
            new = [c for c in batch if c["id"] and c["id"] not in captured]
            for c in new:
                captured[c["id"]] = c
            if new:
                logger.debug(f"Interceptado: +{len(new)} conversas ({len(captured)} total) — {url.split('?')[0]}")
        except Exception:
            pass

    page.on("response", _on_response)

    try:
        # Recarrega para capturar o load inicial (já autenticado)
        await page.goto(BASE_URL, wait_until="domcontentloaded", timeout=30_000)
        await page.wait_for_timeout(3_000)

        # Scroll da sidebar para disparar lazy-loading da API
        prev_count = 0
        stable_rounds = 0

        while stable_rounds < 3:
            await page.evaluate("""
                () => {
                    const sel = [
                        '[class*="ConversationList"]', '[class*="conversationList"]',
                        '[class*="sidebar"]',          '[class*="Sidebar"]',
                        'aside', 'nav',
                    ];
                    const el = sel.map(s => document.querySelector(s)).find(Boolean);
                    for (let i = 0; i < 8; i++) {
                        (el || document.documentElement).scrollBy(0, 2000);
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
        logger.success(f"{len(convs)} conversa(s) geral(is) encontrada(s)")
        return convs

    # Fallback DOM puro (caso interceptação não tenha capturado nada)
    logger.warning("Interceptação vazia. Extraindo do DOM...")
    return await _fetch_from_dom(page)


def _parse_conversation_list(raw: list) -> list[ThreadMeta]:
    convs = []
    for i in raw:
        cid = i.get("conversationId") or i.get("id") or i.get("uuid") or i.get("chatId", "")
        title = (
            i.get("title")
            or i.get("name")
            or i.get("firstMessage")
            or i.get("summary")
            or "Sem título"
        )
        ts = (
            i.get("createTime")
            or i.get("created_at")
            or i.get("createdAt")
            or i.get("timestamp", "")
        )
        if cid:
            convs.append(
                ThreadMeta(id=cid, title=title, created_at=str(ts), space_id=None, space_name=None)
            )
    return convs


async def _fetch_from_dom(page: Page) -> list[ThreadMeta]:
    """
    Extrai conversas rolando a sidebar até não aparecerem novos itens.
    Para quando 3 rodadas consecutivas não adicionam novas conversas.
    """
    await page.goto(BASE_URL, wait_until="domcontentloaded", timeout=30_000)
    await page.wait_for_timeout(3_000)

    _CONV_PATS = [
        r"/c/([a-zA-Z0-9_-]{8,})",
        r"/conversation/([a-zA-Z0-9_-]{8,})",
        r"/chat/([a-zA-Z0-9_-]{8,})",
        r"conversationId=([a-zA-Z0-9_-]{8,})",
    ]
    count_js = f"""
        () => {{
            const pats = [{", ".join(f'/{p}/' for p in _CONV_PATS)}];
            const seen = new Set();
            for (const el of document.querySelectorAll('a[href]')) {{
                for (const p of pats) {{
                    const m = el.href.match(p);
                    if (m) seen.add(m[1]);
                }}
            }}
            return seen.size;
        }}
    """

    prev_count = 0
    stable_rounds = 0

    while stable_rounds < 3:
        # Rola a sidebar agressivamente
        await page.evaluate("""
            () => {
                const candidates = [
                    '[class*="ConversationList"]', '[class*="conversationList"]',
                    '[class*="sidebar"]', '[class*="Sidebar"]',
                    'aside', 'nav',
                ];
                const el = candidates.map(s => document.querySelector(s)).find(e => e);
                for (let i = 0; i < 8; i++) {
                    if (el) el.scrollBy(0, 2000);
                    else window.scrollBy(0, 2000);
                }
            }
        """)
        await page.wait_for_timeout(1_500)

        current = await page.evaluate(count_js)
        logger.debug(f"DOM scroll: {current} conversas visíveis")

        if current > prev_count:
            prev_count = current
            stable_rounds = 0
        else:
            stable_rounds += 1

    # Extrai todos os itens encontrados
    threads = await page.evaluate(f"""
        () => {{
            const pats = [{", ".join(f'/{p}/' for p in _CONV_PATS)}];
            const seen = new Set(), res = [];
            for (const el of document.querySelectorAll('a[href], [data-conversation-id], [data-id]')) {{
                const href = el.href || el.dataset?.conversationId || el.dataset?.id || '';
                for (const p of pats) {{
                    const m = href.match(p);
                    if (m && !seen.has(m[1])) {{
                        seen.add(m[1]);
                        res.push({{
                            id: m[1],
                            title: el.innerText?.trim() || el.textContent?.trim() || 'Sem título',
                            created_at: '', space_id: null, space_name: null,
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
# Projetos
# ─────────────────────────────────────────────────────────────────────────────


async def _fetch_projects(page: Page) -> list[dict]:
    logger.info("Buscando projetos do Grok...")

    for ep in _PROJECT_ENDPOINTS:
        resp = await br.api_fetch(page, f"{BASE_URL}{ep}", f"projetos ({ep})")
        if resp:
            raw = br.normalize_api_response(resp)
            projects = []
            for p in raw:
                pid = (
                    p.get("projectId")
                    or p.get("id")
                    or p.get("uuid")
                    or p.get("slug", "")
                )
                name = p.get("title") or p.get("name") or f"Projeto {pid}"
                if pid:
                    projects.append({"id": pid, "name": name})
            if projects:
                logger.success(f"{len(projects)} projeto(s) encontrado(s) via API")
                return projects

    # Fallback DOM — procura links de projetos na sidebar
    logger.warning("API de projetos vazia. Tentando DOM...")
    projects = await page.evaluate(r"""
        () => {
            const pats = [
                /\/project\/([a-zA-Z0-9_-]{8,})/,
                /\/projects\/([a-zA-Z0-9_-]{8,})/,
                /projectId=([a-zA-Z0-9_-]{8,})/,
            ];
            const seen = new Set(), res = [];
            for (const a of document.querySelectorAll('a[href]')) {
                for (const p of pats) {
                    const m = a.href.match(p);
                    if (m && !seen.has(m[1])) {
                        seen.add(m[1]);
                        res.push({ id: m[1], name: a.innerText.trim() || `Projeto ${m[1]}` });
                    }
                }
            }
            return res;
        }
    """)
    if projects:
        logger.info(f"{len(projects)} projeto(s) encontrado(s) no DOM")
    else:
        logger.info("Nenhum projeto encontrado")
    return projects


async def _fetch_project_conversations(page: Page, project: dict) -> list[ThreadMeta]:
    pid, pname = project["id"], project["name"]
    logger.info(f"Projeto '{pname}': buscando conversas...")

    for ep_tpl in _PROJECT_CONV_ENDPOINT_TPLS:
        ep = ep_tpl.format(id=pid)
        raw = await _cursor_paginate(page, f"{BASE_URL}{ep}", f"projeto '{pname}'")
        if raw:
            convs = _parse_conversation_list(raw)
            if convs:
                for c in convs:
                    c["space_id"] = pid
                    c["space_name"] = pname
                logger.success(f"Projeto '{pname}': {len(convs)} conversa(s)")
                return convs

    logger.warning(f"Nenhuma conversa encontrada via API para o projeto '{pname}'")
    return []


# ─────────────────────────────────────────────────────────────────────────────
# Extração de conteúdo
# ─────────────────────────────────────────────────────────────────────────────


async def _extract(
    page: Page, thread: ThreadMeta, delay_ms: int, max_retries: int
) -> Conversation | None:
    cid = thread["id"]

    # 1ª tentativa: API REST estruturada
    for ep_tpl in _DETAIL_ENDPOINT_TPLS:
        ep = ep_tpl.format(id=cid)
        resp = await br.api_fetch(page, f"{BASE_URL}{ep}", f"detalhe {cid}")
        if not resp:
            continue
        conv = _parse_conversation_detail(resp, thread)
        if conv:
            logger.debug(f"Extraído via API: {cid}")
            return conv

    # 2ª tentativa: navega para a página e raspa o DOM
    for url_path in (f"/c/{cid}", f"/conversation/{cid}", f"/chat/{cid}"):
        url = f"{BASE_URL}{url_path}"
        for attempt in range(1, max_retries + 1):
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
                await page.wait_for_timeout(delay_ms)
                await page.wait_for_selector(
                    "[class*='message'],[class*='Message'],[class*='response'],[class*='answer']",
                    timeout=15_000,
                )
                data = await page.evaluate("""
                    () => {
                        const uSels = [
                            '[class*="HumanMessage"]','[class*="humanMessage"]',
                            '[class*="UserMessage"]','[class*="userMessage"]',
                            '[class*="human-turn"]','[data-message-author-role="user"]',
                        ].join(',');
                        const aSels = [
                            '[class*="GrokMessage"]','[class*="grokMessage"]',
                            '[class*="AssistantMessage"]','[class*="BotMessage"]',
                            '[class*="ai-turn"]','[data-message-author-role="assistant"]',
                            '[class*="markdown"]','[class*="response-content"]',
                        ].join(',');
                        const users = [...document.querySelectorAll(uSels)];
                        const bots  = [...document.querySelectorAll(aSels)];
                        const srcEls = [...document.querySelectorAll('a[href^="http"]')];
                        const sources = [...new Set(
                            srcEls.map(e => JSON.stringify({ url: e.href, title: e.innerText.trim() }))
                        )].map(s => JSON.parse(s)).filter(s => s.url.startsWith('http')).slice(0, 50);
                        const turns = [];
                        const n = Math.max(users.length, bots.length);
                        for (let i = 0; i < n; i++) {
                            if (users[i]) turns.push({ role: 'user',      content: users[i].innerText.trim() });
                            if (bots[i])  turns.push({ role: 'assistant', content: bots[i].innerText.trim() });
                        }
                        return {
                            turns:   turns.filter(t => t.content),
                            sources: sources,
                            title:   document.title.replace(/\\s*[-|]\\s*Grok.*$/i, '').trim(),
                            url:     window.location.href,
                        };
                    }
                """)
                return Conversation(
                    id=cid,
                    title=thread.get("title") or data.get("title") or "Sem título",
                    url=data.get("url", url),
                    created_at=thread.get("created_at", ""),
                    exported_at=datetime.now(UTC).isoformat().replace('+00:00', 'Z'),
                    space_id=thread.get("space_id"),
                    space_name=thread.get("space_name"),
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
        break  # só tenta o primeiro URL que funcionou

    logger.error(f"Falha definitiva: {cid}")
    return None


def _parse_conversation_detail(resp: dict | list, thread: ThreadMeta) -> Conversation | None:
    if not isinstance(resp, dict):
        return None
    messages = (
        resp.get("messages")
        or resp.get("turns")
        or (resp.get("conversation", {}).get("messages", []) if isinstance(resp.get("conversation"), dict) else [])
    )
    if not messages:
        return None
    turns = []
    for m in messages:
        role = m.get("role") or ("user" if m.get("sender") == "human" else "assistant")
        content = m.get("content") or m.get("text") or m.get("message", "")
        if isinstance(content, list):
            content = " ".join(c.get("text", "") for c in content if isinstance(c, dict))
        if content:
            turns.append({"role": role, "content": str(content).strip()})
    if not turns:
        return None
    return Conversation(
        id=thread["id"],
        title=resp.get("title") or thread.get("title") or "Sem título",
        url=f"{BASE_URL}/c/{thread['id']}",
        created_at=str(
            resp.get("createTime") or resp.get("created_at") or thread.get("created_at", "")
        ),
        exported_at=datetime.now(UTC).isoformat().replace('+00:00', 'Z'),
        space_id=thread.get("space_id"),
        space_name=thread.get("space_name"),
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
    output_file = output_dir / f"grok_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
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
                "[class*='ConversationList']",
                "[class*='UserMenu']",
                "[class*='AccountMenu']",
                "[data-testid='user-menu']",
                "[data-testid='account-menu']",
                "[class*='NewConversation']",
                "a[href='/i/grok']",
                "a[href*='/conversation/']",
            ],
            timeout_sec=cfg.login_timeout_sec,
        )
        if not ok:
            display.login_timeout()
            await handle.close()
            return
        display.login_success()

        # ── Coleta conversas gerais ───────────────────────────────────────────
        all_threads: list[ThreadMeta] = []
        general = await _fetch_conversation_list(page)
        all_threads.extend(general)

        # ── Coleta projetos e suas conversas ──────────────────────────────────
        projects = await _fetch_projects(page)
        if projects:
            logger.info(f"{len(projects)} projeto(s) encontrado(s)")
            existing_ids = {t["id"] for t in all_threads}
            for project in projects:
                proj_threads = await _fetch_project_conversations(page, project)
                new = [t for t in proj_threads if t["id"] not in existing_ids]
                all_threads.extend(new)
                existing_ids.update(t["id"] for t in new)
                await asyncio.sleep(0.5)

        # Deduplicação final
        seen: set[str] = set()
        unique: list[ThreadMeta] = []
        for t in all_threads:
            if t["id"] and t["id"] not in seen:
                seen.add(t["id"])
                unique.append(t)

        if not unique:
            logger.error("Nenhuma conversa encontrada.")
            await handle.close()
            return

        # ── Incremental: pula IDs já exportados ───────────────────────────────
        prev_exported_ids: set[str] = set()
        if cfg.incremental:
            prev_exported_ids = checkpoint.load_exported_ids(output_dir, PLATFORM)
            display.incremental_notice(len(prev_exported_ids & seen))

        # ── Resumo ────────────────────────────────────────────────────────────
        by_space_count: dict[str, int] = {}
        for t in unique:
            k = t.get("space_name") or "— Geral —"
            by_space_count[k] = by_space_count.get(k, 0) + 1
        display.summary_table(PLATFORM, by_space_count, len(unique))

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
                space_tag = f" [{thread['space_name']}]" if thread.get("space_name") else ""
                progress.update(task, description=f"[cyan]{thread['title'][:45]}{space_tag}")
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
        by_space: dict[str, list[Conversation]] = {}
        for c in conversations:
            k = c.get("space_name") or "__geral__"
            by_space.setdefault(k, []).append(c)

        output = ExportOutput(
            exported_at=datetime.now(UTC).isoformat().replace('+00:00', 'Z'),
            platform=PLATFORM,
            total_exported=len(conversations),
            total_failed=len(failed),
            summary={k: len(v) for k, v in by_space.items()},
            failed_threads=failed,
            conversations=conversations,
            by_space=by_space,
        )
        output_file.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
        if cfg.use_checkpoint:
            checkpoint.delete(checkpoint_file)

        display.final_report(PLATFORM, str(output_file.resolve()), len(conversations), len(failed))
