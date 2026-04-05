"""Browser factory e helper de login — suporte completo a 2FA."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path

from loguru import logger
from playwright.async_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
)
from playwright.async_api import (
    TimeoutError as PWTimeout,
)

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

# Caminhos padrão do perfil Chromium/Chrome no Linux
_LINUX_PROFILE_CANDIDATES = [
    Path.home() / ".config/chromium",
    Path.home() / ".config/google-chrome",
    Path.home() / ".config/chromium-browser",
    Path.home() / "snap/chromium/common/chromium",
]


def detect_chromium_profile() -> Path | None:
    """Detecta automaticamente o diretório de perfil do Chromium no Linux."""
    for p in _LINUX_PROFILE_CANDIDATES:
        if (p / "Default").exists():
            return p
    return None


@dataclass
class BrowserHandle:
    """
    Encapsula browser + context independente do modo de lançamento.

    Modos suportados:
    - Normal:      launch() padrão do Playwright
    - Perfil:      launch_persistent_context() com perfil existente
    - CDP:         connect_over_cdp() com browser já rodando
    """

    context: BrowserContext
    _browser: Browser | None = field(default=None, repr=False)

    async def close(self) -> None:
        """Fecha o browser/context corretamente para cada modo."""
        try:
            if self._browser:
                await self._browser.close()
            else:
                await self.context.close()
        except Exception as e:
            logger.debug(f"Erro ao fechar browser: {e}")


async def launch(
    playwright: Playwright,
    headless: bool = False,
    profile_dir: str | None = None,
    cdp_url: str | None = None,
) -> BrowserHandle:
    """
    Lança ou conecta ao Chromium e retorna um BrowserHandle.

    Modos (em ordem de prioridade):
    1. cdp_url     → conecta ao Chromium já rodando (sem fechar nada)
    2. profile_dir → usa perfil existente (Chromium deve estar fechado)
    3. padrão      → lança browser limpo (sem sessão salva)

    Para usar o perfil do seu Chromium:
        Feche o Chromium e passe --profile-dir ~/.config/chromium
        ou use --profile-dir auto para detecção automática.

    Para conectar ao Chromium rodando:
        Inicie o Chromium com:
            chromium --remote-debugging-port=9222
        e passe --cdp-url http://localhost:9222
    """
    if cdp_url:
        return await _launch_cdp(playwright, cdp_url)

    if profile_dir:
        resolved = (
            detect_chromium_profile()
            if profile_dir == "auto"
            else Path(profile_dir).expanduser()
        )
        if resolved is None:
            logger.warning("Perfil Chromium não encontrado automaticamente. Usando browser limpo.")
        else:
            return await _launch_persistent(playwright, resolved, headless)

    return await _launch_fresh(playwright, headless)


async def _launch_fresh(playwright: Playwright, headless: bool) -> BrowserHandle:
    """Browser limpo sem sessão."""
    browser = await playwright.chromium.launch(headless=headless, slow_mo=40)
    ctx = await browser.new_context(
        viewport={"width": 1280, "height": 900},
        user_agent=_USER_AGENT,
    )
    logger.debug("Browser Chromium iniciado (sessão limpa)")
    return BrowserHandle(context=ctx, _browser=browser)


async def _launch_persistent(playwright: Playwright, profile_dir: Path, headless: bool) -> BrowserHandle:
    """
    Usa o perfil existente do Chromium.
    ATENÇÃO: o Chromium precisa estar fechado antes de usar este modo,
    pois o perfil é bloqueado pelo processo que o usa.
    """
    logger.info(f"Usando perfil Chromium: {profile_dir}")
    ctx = await playwright.chromium.launch_persistent_context(
        user_data_dir=str(profile_dir),
        headless=headless,
        slow_mo=40,
        viewport={"width": 1280, "height": 900},
        args=["--no-first-run", "--no-default-browser-check"],
    )
    logger.debug("Browser Chromium iniciado com perfil existente")
    # Não há objeto Browser separado; fechar context encerra o processo
    return BrowserHandle(context=ctx, _browser=None)


async def _launch_cdp(playwright: Playwright, cdp_url: str) -> BrowserHandle:
    """
    Conecta ao Chromium já rodando via Chrome DevTools Protocol.

    O Chromium deve ter sido iniciado com:
        chromium --remote-debugging-port=9222
    """
    logger.info(f"Conectando ao Chromium via CDP: {cdp_url}")
    browser = await playwright.chromium.connect_over_cdp(cdp_url)
    contexts = browser.contexts
    if contexts:
        ctx = contexts[0]
        logger.debug("Usando context existente do browser conectado via CDP")
    else:
        ctx = await browser.new_context(
            viewport={"width": 1280, "height": 900},
            user_agent=_USER_AGENT,
        )
        logger.debug("Criado novo context no browser conectado via CDP")
    return BrowserHandle(context=ctx, _browser=browser)


# Seletores genéricos que indicam tela de login (presentes em QUALQUER plataforma)
_LOGIN_PAGE_SELECTORS = ", ".join([
    "input[type='password']",
    "input[name='password']",
    "button:has-text('Sign in')",
    "button:has-text('Log in')",
    "button:has-text('Login')",
    "a:has-text('Sign in')",
    "a:has-text('Log in')",
    "[data-testid='login-button']",
    "[data-testid='loginButton']",
    "[href*='/login']",
    "[href*='/signin']",
    "[href*='/auth/login']",
])


async def wait_for_login(
    page: Page,
    selectors: list[str],
    timeout_sec: int = 180,
) -> bool:
    """
    Detecta se o usuário está (ou já estava) autenticado.

    Fluxo em três fases:

    Fase 1 — verificação rápida (5 s):
        Procura pelos seletores pós-login. Se encontrar, sessão já ativa.

    Fase 2 — detecção por negação (3 s):
        Se a fase 1 falhou, verifica se há elementos de tela de login visíveis
        (campo de senha, botão "Sign in", etc.).
        Se NÃO houver, a sessão está ativa mas os seletores específicos não
        bateram — considera autenticado e prossegue.
        Se houver, o usuário precisa logar manualmente → fase 3.

    Fase 3 — aguarda login manual (timeout_sec):
        Exibe o browser para o usuário e aguarda os seletores pós-login.

    Returns:
        True  — autenticado (qualquer fase)
        False — timeout atingido na fase 3
    """
    selector_str = ", ".join(selectors)

    # ── Fase 1: já autenticado? (rápido) ─────────────────────────────────────
    try:
        await page.wait_for_selector(selector_str, timeout=5_000, state="visible")
        await page.wait_for_timeout(1_000)
        logger.info("Sessão já autenticada (fase 1)")
        return True
    except PWTimeout:
        pass

    # ── Fase 2: há tela de login visível? ────────────────────────────────────
    try:
        await page.wait_for_selector(_LOGIN_PAGE_SELECTORS, timeout=3_000, state="visible")
        # Tela de login detectada → precisa de autenticação manual (fase 3)
        logger.info("Tela de login detectada. Aguardando autenticação manual...")
    except PWTimeout:
        # Nenhum indicador de login → provavelmente já autenticado
        # (seletores específicos da fase 1 não bateram, mas sem tela de login)
        logger.info("Sessão autenticada (nenhum indicador de login encontrado — fase 2)")
        await page.wait_for_timeout(1_500)
        return True

    # ── Fase 3: aguarda login manual ─────────────────────────────────────────
    try:
        await page.wait_for_selector(selector_str, timeout=timeout_sec * 1_000, state="visible")
        await page.wait_for_timeout(2_000)
        logger.info("Login detectado com sucesso")
        return True
    except PWTimeout:
        logger.error(f"Timeout de {timeout_sec}s atingido sem detectar login")
        return False


def normalize_api_response(resp) -> list:
    """Normaliza diferentes formatos de resposta de APIs internas."""
    if isinstance(resp, list):
        return resp
    if isinstance(resp, dict):
        for key in ("conversations", "threads", "items", "data", "results", "chats", "collections"):
            if resp.get(key):
                return resp[key]
    return []


async def api_fetch(
    page: Page,
    url: str,
    label: str = "",
) -> list | dict | None:
    """Executa um fetch autenticado no contexto do browser."""
    try:
        resp = await page.evaluate(f"""
            async () => {{
                const r = await fetch('{url}', {{
                    credentials: 'include',
                    headers: {{ 'Accept': 'application/json' }},
                }});
                if (!r.ok) return null;
                return r.json();
            }}
        """)
        if label and resp:
            logger.debug(f"API {label}: OK ({url})")
        return resp
    except Exception as e:
        logger.debug(f"API {label} falhou ({url}): {e}")
        return None


async def paginated_fetch(
    page: Page,
    base_url: str,
    label: str,
    limit: int = 50,
) -> list:
    """
    Faz fetch paginado de uma API interna que usa limit/offset.
    Retorna todos os itens concatenados.
    """
    items, offset = [], 0
    while True:
        sep = "&" if "?" in base_url else "?"
        url = f"{base_url}{sep}limit={limit}&offset={offset}"
        resp = await api_fetch(page, url, label)
        if not resp:
            break
        batch = normalize_api_response(resp)
        if not batch:
            break
        items.extend(batch)
        logger.debug(f"{label}: {len(items)} itens (offset={offset})")
        if len(batch) < limit:
            break
        offset += limit
        await asyncio.sleep(0.4)
    return items
