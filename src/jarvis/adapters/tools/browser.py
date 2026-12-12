"""Structured browser control with Playwright (JARVIS-C04).

DOM and accessibility first: elements are addressed by role, label or visible text, never by pixels. The
browser is the Edge or Chrome already installed (``channel``), so nothing is downloaded, running on a profile
of Jarvis's own (``<data>/browser-profile``): sign-ins made there persist, the owner's everyday profile is
never opened, and no remote-debugging port is exposed. Cookies, passwords and tokens never appear in a result.

Everything read from a page is *untrusted data*: results carry ``untrusted: True``, and a step planned from
them reaches the gateway as an agent call (never trusted, critical operations always confirmed).
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any, Mapping, Optional

from jarvis.adapters.memory.store import looks_secret
from jarvis.core.contracts import TurnContext

from .desktop import DesktopTool, _norm
from .gateway import Risk, Tool, ToolResult
from .uia import _CRITICAL

CHANNELS = ("msedge", "chrome")
_URL = re.compile(r"^(?:https?://|file:///|about:blank$)", re.IGNORECASE)


class BrowserSession:
    """One persistent browser context, started on first use and reused until closed."""

    def __init__(self, profile_dir: Path, *, channel: str = "", headless: bool = False) -> None:
        self.profile_dir, self.channel, self.headless = profile_dir, channel, headless
        self._playwright: Any = None
        self._context: Any = None
        self._page: Any = None
        self._lock = asyncio.Lock()

    @staticmethod
    def available() -> tuple[bool, str]:
        try:
            import playwright  # noqa: F401, PLC0415
        except ImportError:
            return False, "playwright no está instalado"
        return True, ""

    @property
    def running(self) -> bool:
        return self._context is not None

    async def page(self) -> Any:
        async with self._lock:
            if self._context is None:
                from playwright.async_api import async_playwright  # noqa: PLC0415

                self._playwright = await async_playwright().start()
                last: Optional[Exception] = None
                for channel in ([self.channel] if self.channel else CHANNELS):
                    try:
                        self._context = await self._playwright.chromium.launch_persistent_context(
                            str(self.profile_dir), channel=channel, headless=self.headless, no_viewport=not self.headless)
                        self.channel = channel
                        break
                    except Exception as error:  # noqa: BLE001 - that browser is not installed: try the next
                        last = error
                if self._context is None:
                    await self._playwright.stop()
                    self._playwright = None
                    raise RuntimeError(f"no encuentro Edge ni Chrome para automatizar: {last}")
                self._context.on("close", lambda *_: self._forget())  # the owner closed the window
            if self._page is None or self._page.is_closed():
                pages = [page for page in self._context.pages if not page.is_closed()]
                self._page = pages[-1] if pages else await self._context.new_page()
            return self._page

    def _forget(self) -> None:
        self._context = self._page = None

    def pages(self) -> list[Any]:
        return [page for page in self._context.pages if not page.is_closed()] if self._context else []

    def select(self, page: Any) -> None:
        self._page = page

    async def close(self) -> None:
        context, playwright = self._context, self._playwright
        self._context = self._page = self._playwright = None
        try:
            if context is not None:
                await context.close()
        finally:
            if playwright is not None:
                await playwright.stop()


class _BrowserTool(DesktopTool):
    provider = "playwright"
    category = "browser"

    def __init__(self, session: BrowserSession, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.session = session

    def available(self) -> tuple[bool, str]:
        return self.session.available()

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        usable, reason = self.session.available()
        if not usable:
            return ToolResult(f"El navegador automatizado no está disponible: {reason}.", ok=False)
        try:
            return await self._run(arguments)
        except Exception as error:  # noqa: BLE001 - Playwright errors are long; the first line says what failed
            return ToolResult(f"El navegador no ha podido: {str(error).splitlines()[0][:200]}", ok=False)

    async def _run(self, arguments: Mapping[str, Any]) -> ToolResult:
        raise NotImplementedError


class BrowserOpenTool(_BrowserTool):
    def __init__(self, session: BrowserSession) -> None:
        super().__init__(session, "browser_open", "Open a URL in the automated browser (optionally in a new tab).", Risk.REVERSIBLE,
                         {"url": {"required": True, "type": "string", "max_length": 2000}, "new_tab": {"type": "boolean"}}, timeout=45.0)

    async def _run(self, arguments: Mapping[str, Any]) -> ToolResult:
        url = arguments["url"].strip()
        if not _URL.match(url):
            url = "https://" + url
        page = await self.session.page()
        if arguments.get("new_tab"):
            page = await page.context.new_page()
            self.session.select(page)
        response = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        status = response.status if response is not None else None
        title = await page.title()
        return ToolResult(f"Abierto: {title or page.url}.", {"url": page.url, "title": title, "status": status},
                          ok=status is None or status < 400, verification={"url": page.url, "status": status})


class BrowserReadTool(_BrowserTool):
    def __init__(self, session: BrowserSession) -> None:
        super().__init__(session, "browser_read", "Read the current page: visible text, or its accessibility structure, or links/headings/tables.",
                         Risk.READ_ONLY, {"what": {"type": "string", "enum": ["text", "structure", "links", "headings", "tables"]},
                                          "max_chars": {"type": "integer", "min": 200, "max": 40000}}, timeout=30.0)

    async def _run(self, arguments: Mapping[str, Any]) -> ToolResult:
        page = await self.session.page()
        what, limit = arguments.get("what") or "text", arguments.get("max_chars") or 6000
        base = {"url": page.url, "title": await page.title(), "untrusted": True}
        if what == "structure":
            content: Any = (await page.locator("body").aria_snapshot())[:limit]
        elif what == "links":
            content = await page.eval_on_selector_all("a[href]", "els => els.slice(0, 200).map(a => ({text: a.innerText.trim().slice(0, 120), href: a.href}))")
        elif what == "headings":
            content, failed = await _headings(page)
            if not content and (failed or "heading" in await page.locator("body").aria_snapshot()):
                # The accessibility tree shows headings (or a frame could not be read): this is a failed read, not an empty page.
                return ToolResult(f"No he podido leer los encabezados de {base['title'] or page.url}.", {**base, "frames_failed": failed}, ok=False)
            if not content:
                return ToolResult(f"La página {base['title'] or page.url} no tiene encabezados.", {**base, "headings": [], "frames_failed": 0},
                                  verification={"aria_headings": 0})
            base["frames_failed"] = failed
        elif what == "tables":
            content = await page.eval_on_selector_all(
                "table", "els => els.slice(0, 10).map(t => [...t.rows].slice(0, 60).map(r => [...r.cells].map(c => c.innerText.trim().slice(0, 120))))")
        else:
            content = (await page.inner_text("body"))[:limit]
        size = len(content)
        say = content[:500] if what == "text" else f"{base['title']}: {size} {'caracteres de estructura' if what == 'structure' else what}."
        return ToolResult(say or f"La página {base['title']} no tiene texto visible.", {**base, what: content}, ok=bool(content))


_HEADING_JS = ("els => els.slice(0, 100).map(h => ({level: Number(h.getAttribute('aria-level')) || Number((/^H([1-6])$/.exec(h.tagName) || [])[1]) || 2,"
               " text: (h.innerText || h.textContent || '').trim().replace(/\\s+/g, ' ').slice(0, 200)})).filter(h => h.text)")


_SETTLE_JS = ("() => new Promise(resolve => { let quiet; const done = () => { observer.disconnect(); clearTimeout(quiet); clearTimeout(cap); resolve(); };"
              " const observer = new MutationObserver(() => { clearTimeout(quiet); quiet = setTimeout(done, 500); });"
              " observer.observe(document, {subtree: true, childList: true}); quiet = setTimeout(done, 500); const cap = setTimeout(done, 2500); })")


async def _headings(page: Any) -> tuple[list[dict[str, Any]], int]:
    """Headings by accessibility role (h1-h6 and role=heading, shadow DOM included) in every frame; (rows, frames that failed)."""
    try:  # a page that renders after load: read once its DOM has been quiet for 500 ms (2.5 s at most)
        await page.evaluate(_SETTLE_JS)
    except Exception:  # noqa: BLE001 - navigation in progress; the frames are still read
        pass
    rows: list[dict[str, Any]] = []
    failed = 0
    for frame in page.frames:
        try:
            found = await frame.get_by_role("heading").evaluate_all(_HEADING_JS)
        except Exception:  # noqa: BLE001 - a detached or blocked frame
            failed += 1
            continue
        rows += [{**row, **({} if frame is page.main_frame else {"frame": frame.url[:200]})} for row in found]
    return rows[:100], failed


def _locator(page: Any, arguments: Mapping[str, Any]) -> Any:
    """Role + accessible name, else label, else placeholder, else visible text: the order a person would describe it."""
    name, role = arguments.get("name") or "", arguments.get("role") or ""
    if role:
        return page.get_by_role(role, name=name or None).first
    return page.get_by_role("button", name=name).or_(page.get_by_role("link", name=name)).or_(page.get_by_label(name)) \
        .or_(page.get_by_placeholder(name)).or_(page.get_by_text(name)).first


class BrowserClickTool(_BrowserTool):
    def __init__(self, session: BrowserSession) -> None:
        super().__init__(session, "browser_click", "Click a button, link or control on the current page, by its accessible name (and role).",
                         Risk.REVERSIBLE, {"name": {"required": True, "type": "string", "max_length": 200},
                                           "role": {"type": "string", "max_length": 30}}, timeout=30.0)

    def risk_for(self, arguments: Mapping[str, Any]) -> Risk:
        return Risk.HIGH_RISK if _CRITICAL.search(_norm(arguments.get("name") or "")) else Risk.REVERSIBLE

    def describe(self, arguments: Mapping[str, Any]) -> str:
        return f"pulsar «{arguments.get('name')}» en la página web abierta"

    async def _run(self, arguments: Mapping[str, Any]) -> ToolResult:
        page = await self.session.page()
        before = page.url
        await _locator(page, arguments).click(timeout=8000)
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=5000)
        except Exception:  # noqa: BLE001 - a click that does not navigate
            pass
        return ToolResult(f"Pulsado {arguments['name']}.", {"url": page.url, "title": await page.title(), "navigated": page.url != before},
                          verification={"navigated": page.url != before})


class BrowserFillTool(_BrowserTool):
    def __init__(self, session: BrowserSession) -> None:
        super().__init__(session, "browser_fill", "Fill a form field on the current page (by label, placeholder or name), optionally submitting.",
                         Risk.REVERSIBLE, {"field": {"required": True, "type": "string", "max_length": 200},
                                           "text": {"required": True, "type": "string", "max_length": 5000}, "submit": {"type": "boolean"}}, timeout=30.0)

    def risk_for(self, arguments: Mapping[str, Any]) -> Risk:
        return Risk.MEDIUM if arguments.get("submit") else Risk.REVERSIBLE  # a submit leaves the machine

    def describe(self, arguments: Mapping[str, Any]) -> str:
        return f"rellenar «{arguments.get('field')}» y enviar el formulario de la página abierta"

    async def _run(self, arguments: Mapping[str, Any]) -> ToolResult:
        if looks_secret(arguments["text"]):
            return ToolResult("Eso parece una credencial, señor. Introdúzcala usted mismo en el navegador.", ok=False)
        page = await self.session.page()
        field = arguments["field"]
        target = page.get_by_label(field).or_(page.get_by_placeholder(field)).or_(page.get_by_role("textbox", name=field)) \
            .or_(page.get_by_role("searchbox", name=field)).or_(page.get_by_role("combobox", name=field)).or_(page.locator(f'[name="{field}"]')).first
        if await target.get_attribute("type", timeout=8000) == "password":
            return ToolResult("Es un campo de contraseña, señor. Ese lo rellena usted.", ok=False)
        await target.fill(arguments["text"], timeout=8000)
        read_back = await target.input_value()
        if arguments.get("submit"):
            await target.press("Enter")
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=8000)
            except Exception:  # noqa: BLE001 - a form that submits without navigating
                pass
        ok = read_back == arguments["text"]
        return ToolResult(f"Campo {field} rellenado." if ok else f"El campo {field} no ha conservado el texto.",
                          {"url": page.url, "submitted": bool(arguments.get("submit"))}, ok=ok, verification={"read_back": ok})


class BrowserTabsTool(_BrowserTool):
    def __init__(self, session: BrowserSession) -> None:
        super().__init__(session, "browser_tabs", "List, switch to or close tabs of the automated browser, or close the browser.", Risk.REVERSIBLE,
                         {"action": {"required": True, "type": "string", "enum": ["list", "switch", "close", "quit"]},
                          "index": {"type": "integer", "min": 1, "max": 50}})

    def risk_for(self, arguments: Mapping[str, Any]) -> Risk:
        return Risk.READ_ONLY if arguments.get("action") == "list" else Risk.REVERSIBLE

    async def _run(self, arguments: Mapping[str, Any]) -> ToolResult:
        action = arguments["action"]
        if action == "quit":
            await self.session.close()
            return ToolResult("Navegador cerrado.")
        if not self.session.running:
            return ToolResult("El navegador automatizado no está abierto.", {"tabs": []}, ok=action == "list")
        pages = self.session.pages()
        if action == "list":
            tabs = [{"index": i, "title": await page.title(), "url": page.url} for i, page in enumerate(pages, start=1)]
            return ToolResult(f"{len(tabs)} pestaña(s): {', '.join(tab['title'][:30] for tab in tabs[:5])}.", {"tabs": tabs})
        index = arguments.get("index") or len(pages)
        if not 1 <= index <= len(pages):
            return ToolResult(f"Solo hay {len(pages)} pestaña(s).", ok=False)
        page = pages[index - 1]
        if action == "switch":
            self.session.select(page)
            await page.bring_to_front()
            return ToolResult(f"En la pestaña {await page.title()}.")
        await page.close()
        return ToolResult("Pestaña cerrada.", {"tabs": len(pages) - 1})


_SESSIONS: dict[str, BrowserSession] = {}


def shared_session(profile_dir: Path) -> BrowserSession:
    """One browser per profile for the whole process: a rebuilt runtime reuses the window that is already open."""
    return _SESSIONS.setdefault(str(profile_dir), BrowserSession(profile_dir))


def build_browser_tools(session: BrowserSession) -> list[Tool]:
    return [BrowserOpenTool(session), BrowserReadTool(session), BrowserClickTool(session), BrowserFillTool(session), BrowserTabsTool(session)]
