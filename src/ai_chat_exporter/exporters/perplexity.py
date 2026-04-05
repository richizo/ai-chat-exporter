"""Exportador de conversas do Perplexity AI (inclui Spaces)."""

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

PLATFORM = "Perplexity"
BASE_URL = "https://www.perplexity.ai"


# ─────────────────────────────────────────────────────────────────────────────
# Helpers de extração de itens de respostas JSON
# ─────────────────────────────────────────────────────────────────────────────

_THREAD_URL_HINTS = ("thread", "search", "conversation", "chat")
_SPACE_URL_HINTS  = ("collection", "space", "folder", "library")

# Chaves que identificam um item como thread (não space)
_THREAD_KEYS = ("query", "answer_markdown", "is_incognito", "backend_uuid")
# Chaves que identificam um item como space/collection
_SPACE_KEYS  = ("description", "is_public", "collection_type", "member_count", "instructions")


def _items_from_response(data) -> list[dict]:
    """Extrai lista de itens de qualquer formato de resposta JSON."""
    if isinstance(data, list):
        return [i for i in data if isinstance(i, dict)]
    if isinstance(data, dict):
        for key in ("threads", "items", "data", "results", "conversations",
                    "collections", "spaces", "searches"):
            val = data.get(key)
            if isinstance(val, list) and val:
                return [i for i in val if isinstance(i, dict)]
    return []


def _parse_thread(item: dict, space_id=None, space_name=None) -> ThreadMeta | None:
    tid = item.get("uuid") or item.get("id") or item.get("slug") or item.get("backend_uuid")
    if not tid:
        return None
    title = item.get("title") or item.get("query") or item.get("text") or "Sem título"
    ts    = item.get("created_at") or item.get("createdAt") or item.get("timestamp", "")
    return ThreadMeta(id=tid, title=title, created_at=str(ts),
                      space_id=space_id, space_name=space_name)


def _parse_space(item: dict) -> dict | None:
    sid = (item.get("uuid") or item.get("id")
           or item.get("slug") or item.get("collection_id"))
    if not sid:
        return None
    name = (item.get("title") or item.get("name")
            or item.get("collection_name") or "Space")
    return {"id": sid, "name": name}


# ─────────────────────────────────────────────────────────────────────────────
# Coleta por interceptação de respostas (principal)
# ─────────────────────────────────────────────────────────────────────────────


_THREAD_URL_PATS_JS = [
    r"/search/([a-zA-Z0-9_.-]{4,})",
    r"/c/([a-zA-Z0-9_.-]{4,})",
]

# JS snippet que coleta links de threads visíveis no DOM neste momento
_DOM_COLLECT_JS = r"""
    () => {
        const res = [], seen = new Set();
        const pats = [
            /\/search\/([a-zA-Z0-9_.\-]{4,})/,
            /\/c\/([a-zA-Z0-9_.\-]{4,})/,
        ];
        for (const a of document.querySelectorAll('a[href]')) {
            for (const p of pats) {
                const m = a.href.match(p);
                if (m && !seen.has(m[1])) {
                    seen.add(m[1]);
                    res.push({
                        id: m[1],
                        title: a.innerText?.trim() || a.textContent?.trim() || 'Sem título',
                    });
                }
            }
        }
        return res;
    }
"""



async def _real_scroll(page: Page) -> None:
    """
    Simula scroll real do usuário para disparar IntersectionObserver / scroll events
    que ativam o carregamento infinito do Perplexity.

    Usa três mecanismos em sequência:
    1. page.mouse.wheel() — mais compatível com infinite scroll loaders
    2. page.keyboard.press("End") — salta direto ao fim da página
    3. JS scrollTo como fallback (para elementos com overflow próprio)
    """
    viewport = page.viewport_size or {"width": 1280, "height": 900}
    cx, cy = viewport["width"] // 2, viewport["height"] // 2

    await page.mouse.move(cx, cy)
    await page.mouse.wheel(0, 15_000)   # scroll grande para garantir o fim
    await page.keyboard.press("End")

    # Fallback JS: encontra o container scrollável mais profundo e vai ao fundo
    await page.evaluate("""
        () => {
            window.scrollTo(0, document.body.scrollHeight);
            // Percorre todos os elementos buscando o scrollável mais profundo
            let deepest = null;
            const walk = (el) => {
                const s = getComputedStyle(el);
                if ((s.overflowY === 'scroll' || s.overflowY === 'auto')
                        && el.scrollHeight > el.clientHeight + 20) {
                    deepest = el;
                }
                for (const c of el.children) walk(c);
            };
            walk(document.body);
            if (deepest) deepest.scrollTop = deepest.scrollHeight;
        }
    """)


async def _collect_dom_threads(page: Page, threads: dict, space_id=None, space_name=None) -> None:
    """Lê links de threads visíveis no DOM e adiciona ao dict."""
    items = await page.evaluate(_DOM_COLLECT_JS)
    for item in items:
        if item["id"] not in threads:
            threads[item["id"]] = ThreadMeta(
                id=item["id"],
                title=item["title"] or "Sem título",
                created_at="",
                space_id=space_id,
                space_name=space_name,
            )


async def _fetch_via_interception(page: Page) -> tuple[dict[str, ThreadMeta], dict[str, dict]]:
    """
    Coleta threads e spaces do Perplexity usando três estratégias combinadas:

    1. Interceptação de respostas de rede (JSON da API)
    2. Extração do __NEXT_DATA__ embutido no HTML (Next.js)
    3. Coleta de links do DOM a cada passo do scroll
       (necessário para listas virtualizadas e para quando respostas vêm
        do service worker cache, que não é capturado por page.on("response"))

    Deregistra service workers antes de navegar para forçar requisições de rede.
    """
    threads: dict[str, ThreadMeta] = {}
    spaces:  dict[str, dict]       = {}

    async def _on_response(response) -> None:
        # Ignora assets estáticos
        url = response.url
        if any(url.endswith(ext) for ext in (".js", ".css", ".png", ".jpg", ".svg", ".ico", ".woff", ".woff2")):
            return
        if "perplexity.ai" not in url:
            return
        try:
            data = await response.json()
        except Exception:
            return
        if not data:
            return

        url_lower = url.lower()
        hint_thread = any(h in url_lower for h in _THREAD_URL_HINTS)
        hint_space  = any(h in url_lower for h in _SPACE_URL_HINTS)

        for item in _items_from_response(data):
            is_space  = hint_space  or any(k in item for k in _SPACE_KEYS)
            is_thread = hint_thread or any(k in item for k in _THREAD_KEYS)
            if is_space and not is_thread:
                sp = _parse_space(item)
                if sp and sp["id"] not in spaces:
                    spaces[sp["id"]] = sp
                    logger.debug(f"Space (API): {sp['name']}")
            else:
                sp_id = item.get("collection_uuid") or item.get("space_id")
                th = _parse_thread(item, space_id=sp_id)
                if th and th["id"] not in threads:
                    threads[th["id"]] = th
                    logger.debug(f"Thread (API): {th['title'][:50]}")

    page.on("response", _on_response)

    try:
        # ── 1. Deregistra service workers para forçar requisições de rede ────
        await page.evaluate("""
            async () => {
                if ('serviceWorker' in navigator) {
                    const regs = await navigator.serviceWorker.getRegistrations();
                    await Promise.all(regs.map(r => r.unregister()));
                }
            }
        """)

        # ── 2. Navega pelas páginas principais ────────────────────────────────
        for target in (f"{BASE_URL}/library", BASE_URL):
            try:
                # "load" espera JS terminar (não só DOMContentLoaded)
                await page.goto(target, wait_until="load", timeout=45_000)
                await page.wait_for_timeout(4_000)  # aguarda chamadas API assíncronas

                # ── 3. __NEXT_DATA__ ──────────────────────────────────────────
                next_data = await page.evaluate("""
                    () => {
                        try {
                            return JSON.parse(
                                document.getElementById('__NEXT_DATA__')?.textContent || 'null'
                            );
                        } catch { return null; }
                    }
                """)
                if next_data:
                    _mine_next_data(next_data, threads, spaces)

                # ── 4. Scroll infinito + coleta DOM em cada passo ────────────
                # Para em MAX_STABLE rodadas consecutivas sem novos threads.
                # Espera 2.5 s por rodada para dar tempo ao conteúdo carregar.
                MAX_STABLE  = 5    # rodadas sem novidade antes de parar
                WAIT_MS     = 2_500
                prev_count  = 0
                stable_rounds = 0

                while stable_rounds < MAX_STABLE:
                    await _collect_dom_threads(page, threads)  # captura visíveis agora
                    await _real_scroll(page)                   # scroll real (mouse + teclado + JS)
                    await page.wait_for_timeout(WAIT_MS)       # aguarda scroll infinito carregar

                    if len(threads) > prev_count:
                        logger.info(
                            f"Perplexity /library — {len(threads)} threads encontrados..."
                        )
                        prev_count    = len(threads)
                        stable_rounds = 0
                    else:
                        stable_rounds += 1

                await _collect_dom_threads(page, threads)  # coleta final

                if threads:
                    break  # Encontrou — não precisa tentar o próximo URL
            except Exception as e:
                logger.debug(f"_fetch_via_interception ({target}): {e}")

    finally:
        page.remove_listener("response", _on_response)

    return threads, spaces


def _mine_next_data(data, threads: dict, spaces: dict) -> None:
    """Extrai threads/spaces do __NEXT_DATA__ do Next.js recursivamente."""
    if isinstance(data, dict):
        for item in _items_from_response(data):
            sp = _parse_space(item) if any(k in item for k in _SPACE_KEYS) else None
            if sp and sp["id"] not in spaces:
                spaces[sp["id"]] = sp
            th = _parse_thread(item)
            if th and th["id"] not in threads:
                threads[th["id"]] = th
        for v in data.values():
            _mine_next_data(v, threads, spaces)
    elif isinstance(data, list):
        for v in data:
            _mine_next_data(v, threads, spaces)


# ─────────────────────────────────────────────────────────────────────────────
# Coleta de threads dentro de um Space (com interceptação)
# ─────────────────────────────────────────────────────────────────────────────


async def _fetch_space_threads(page: Page, space: dict) -> list[ThreadMeta]:
    sid, sname = space["id"], space["name"]
    logger.info(f"Space '{sname}': buscando threads...")
    captured: dict[str, ThreadMeta] = {}

    async def _on_response(response) -> None:
        if response.status != 200:
            return
        ct = response.headers.get("content-type", "")
        if "json" not in ct:
            return
        try:
            data = await response.json()
        except Exception:
            return
        for item in _items_from_response(data):
            th = _parse_thread(item, space_id=sid, space_name=sname)
            if th and th["id"] not in captured:
                captured[th["id"]] = th

    page.on("response", _on_response)
    try:
        for path in (f"/collections/{sid}", f"/spaces/{sid}", f"/c/{sid}"):
            try:
                await page.goto(f"{BASE_URL}{path}", wait_until="domcontentloaded", timeout=20_000)
                await page.wait_for_timeout(2_000)

                prev_count = 0
                stable_rounds = 0
                while stable_rounds < 3:
                    await page.evaluate("""
                        () => {
                            const el = document.querySelector('main, [class*="feed"], [class*="Feed"]');
                            for (let i = 0; i < 5; i++) {
                                (el || document.documentElement).scrollBy(0, 2000);
                            }
                        }
                    """)
                    await page.wait_for_timeout(1_200)

                    if len(captured) > prev_count:
                        prev_count = len(captured)
                        stable_rounds = 0
                    else:
                        stable_rounds += 1

                if captured:
                    break
            except Exception as e:
                logger.debug(f"Space nav {path}: {e}")

        # Fallback DOM: procura links de threads na página do space
        if not captured:
            dom_threads = await page.evaluate(f"""
                () => {{
                    const seen = new Set(), res = [];
                    const pats = [
                        /\\/search\\/([a-zA-Z0-9_.\\-]{{8,}})/,
                        /\\/c\\/([a-zA-Z0-9_.\\-]{{8,}})/,
                    ];
                    for (const a of document.querySelectorAll('a[href]')) {{
                        for (const p of pats) {{
                            const m = a.href.match(p);
                            if (m && !seen.has(m[1])) {{
                                seen.add(m[1]);
                                res.push({{
                                    id: m[1],
                                    title: a.innerText.trim() || 'Sem título',
                                    created_at: '',
                                    space_id: '{sid}',
                                    space_name: '{sname}',
                                }});
                            }}
                        }}
                    }}
                    return res;
                }}
            """)
            for t in dom_threads:
                if t["id"] not in captured:
                    captured[t["id"]] = ThreadMeta(**t)
    finally:
        page.remove_listener("response", _on_response)

    result = list(captured.values())
    if result:
        logger.success(f"Space '{sname}': {len(result)} thread(s)")
    else:
        logger.warning(f"Space '{sname}': nenhuma thread encontrada")
    return result


# ─────────────────────────────────────────────────────────────────────────────
# Extração de conteúdo
# ─────────────────────────────────────────────────────────────────────────────


async def _extract(
    page: Page, thread: ThreadMeta, delay_ms: int, max_retries: int
) -> Conversation | None:
    url = f"{BASE_URL}/search/{thread['id']}"
    for attempt in range(1, max_retries + 1):
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            await page.wait_for_timeout(delay_ms)

            # Detecta redirecionamento para página inválida (404, home, etc.)
            if "/search/" not in page.url:
                logger.warning(f"Thread {thread['id']}: redirecionou para {page.url} — ignorando")
                return None

            # Aguarda qualquer parágrafo de conteúdo (amplo, sem depender de class names)
            with contextlib.suppress(PWTimeout):
                await page.wait_for_selector(
                    "main p, article p, section p, [role='main'] p",
                    timeout=12_000,
                    state="visible",
                )  # Tenta extrair o que houver mesmo assim

            data = await page.evaluate(r"""
                () => {
                    // ── Camada 1: seletores específicos conhecidos ──────────────
                    const uSels = [
                        '[class*="UserMessage"]', '[class*="userMessage"]',
                        '[class*="query-text"]',  '[class*="QueryText"]',
                        '[data-testid*="user-message"]', '[class*="HumanTurn"]',
                        '[class*="human-turn"]',  '[class*="user-query"]',
                    ].join(',');
                    const aSels = [
                        '[class*="prose"]',           '[class*="answer-text"]',
                        '[data-testid*="answer"]',    '[class*="AnswerBody"]',
                        '[class*="AssistantMessage"]','[class*="BotMessage"]',
                        '[class*="AIMessage"]',       '[class*="response-text"]',
                        '[class*="markdown"]',        '[class*="Markdown"]',
                        '[class*="response"]',        '[class*="answer"]',
                    ].join(',');

                    const queries = [...document.querySelectorAll(uSels)]
                        .filter(e => e.innerText?.trim());
                    const answers = [...document.querySelectorAll(aSels)]
                        .filter(e => e.innerText?.trim());

                    const turns = [];
                    const n = Math.max(queries.length, answers.length);
                    for (let i = 0; i < n; i++) {
                        if (queries[i]) turns.push({ role: 'user',      content: queries[i].innerText.trim() });
                        if (answers[i]) turns.push({ role: 'assistant', content: answers[i].innerText.trim() });
                    }

                    // ── Camada 2: estrutura semântica HTML ──────────────────────
                    if (!turns.length) {
                        const blocks = [...document.querySelectorAll('article, section')]
                            .filter(e => e.innerText?.trim().length > 30);
                        blocks.forEach((b, i) => {
                            turns.push({
                                role: i % 2 === 0 ? 'user' : 'assistant',
                                content: b.innerText.trim(),
                            });
                        });
                    }

                    // ── Camada 3: conteúdo de <main> como último recurso ────────
                    if (!turns.length) {
                        const txt = document.querySelector('main')?.innerText?.trim();
                        if (txt && txt.length > 50) {
                            turns.push({ role: 'assistant', content: txt });
                        }
                    }

                    // ── Fontes (exclui links internos do Perplexity) ────────────
                    const seen = new Set();
                    const sources = [...document.querySelectorAll(
                        '[class*="source"] a, [class*="citation"] a, [class*="Source"] a, a[data-source]'
                    )]
                        .filter(a => a.href?.startsWith('http') && !a.href.includes('perplexity.ai'))
                        .filter(a => !seen.has(a.href) && seen.add(a.href))
                        .map(a => ({ url: a.href, title: a.innerText.trim() || a.href }))
                        .slice(0, 50);

                    return {
                        turns:   turns.filter(t => t.content),
                        sources,
                        title:   document.title.replace(/\s*[-|]\s*Perplexity.*$/i, '').trim(),
                        url:     window.location.href,
                    };
                }
            """)

            if not data.get("turns"):
                logger.warning(f"Sem conteúdo na tentativa {attempt}/{max_retries} — {thread['id']}")
                if attempt < max_retries:
                    await page.wait_for_timeout(2_000 * attempt)
                continue

            return Conversation(
                id=thread["id"],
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
            logger.warning(f"Timeout (tentativa {attempt}/{max_retries}) — {thread['id']}")
            if attempt < max_retries:
                await page.wait_for_timeout(3_000 * attempt)
        except Exception as e:
            logger.warning(f"Erro (tentativa {attempt}/{max_retries}): {e}")
            if attempt < max_retries:
                await page.wait_for_timeout(2_000 * attempt)
    logger.error(f"Falha definitiva: {thread['id']}")
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Entry-point
# ─────────────────────────────────────────────────────────────────────────────


async def run(cfg: ExportConfig) -> None:
    from playwright.async_api import async_playwright

    output_dir = Path(cfg.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    output_file = output_dir / f"perplexity_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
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
                "[class*='UserAvatar']",
                "[class*='UserMenu']",
                "[class*='ProfileDropdown']",
                "[data-testid*='user-menu']",
                "[data-testid*='profile']",
                "[href*='/profile']",
                # Botão de nova conversa (só aparece logado)
                "[class*='NewThread']",
                "a[href='/new']",
                # Avatar/foto do usuário
                "img[alt*='avatar' i]",
                "img[alt*='profile' i]",
            ],
            timeout_sec=cfg.login_timeout_sec,
        )
        if not ok:
            display.login_timeout()
            await handle.close()
            return
        display.login_success()

        # ── Coleta threads e spaces via /library (interceptação + DOM) ──────────
        # O /library do Perplexity contém TODAS as conversas: gerais + de spaces.
        # Não é necessário navegar por cada space individualmente.
        threads_map, spaces_map = await _fetch_via_interception(page)

        logger.success(
            f"Coleta: {len(threads_map)} thread(s), {len(spaces_map)} space(s)"
        )

        all_threads: list[ThreadMeta] = list(threads_map.values())

        # Preenche space_name nos threads que têm space_id mas sem space_name
        space_name_map = {s["id"]: s["name"] for s in spaces_map.values()}
        for t in all_threads:
            if t.get("space_id") and not t.get("space_name"):
                t["space_name"] = space_name_map.get(t["space_id"])

        # Deduplicação final
        seen: set[str] = set()
        unique: list[ThreadMeta] = []
        for t in all_threads:
            if t["id"] and t["id"] not in seen:
                seen.add(t["id"])
                unique.append(t)

        if not unique:
            logger.error("Nenhuma conversa encontrada. Verifique o login.")
            await handle.close()
            return

        # ── Incremental: pula IDs já exportados ───────────────────────────────
        prev_exported_ids: set[str] = set()
        if cfg.incremental:
            prev_exported_ids = checkpoint.load_exported_ids(output_dir, PLATFORM)
            display.incremental_notice(len(prev_exported_ids & {t["id"] for t in unique}))

        # Resumo antes de exportar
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

        # ── Loop de extração com progress bar ─────────────────────────────────
        with display.make_progress() as progress:
            task = progress.add_task(
                f"Exportando {PLATFORM}...",
                total=len(pending),
            )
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
