"""browser_read headings against a real headless Edge/Chrome: roles, nesting, frames, late rendering, and honest failure."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarvis.adapters.tools import browser  # noqa: E402
from jarvis.adapters.tools.browser import BrowserReadTool, BrowserSession  # noqa: E402
from jarvis.core.contracts import TurnContext  # noqa: E402

PAGE = """<!doctype html><title>Prueba</title>
<h1>Uno</h1><section><h2>Dos <em>anidado</em></h2><div role="heading" aria-level="4">Rol cuatro</div><h5>Cinco</h5></section>
<iframe srcdoc="<h2>Dentro del marco</h2>"></iframe><div id="late"></div>
<script>setTimeout(() => { document.getElementById('late').innerHTML = '<h3>Tardío</h3>'; }, 300);</script>"""


@unittest.skipUnless(BrowserSession.available()[0], "playwright is not installed")
class BrowserHeadingsTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.session = BrowserSession(Path(self.tmp.name) / "profile", headless=True)
        try:
            self.page = await self.session.page()
        except RuntimeError as error:  # neither Edge nor Chrome on this machine
            self.skipTest(str(error))
        self.tool = BrowserReadTool(self.session)

    async def asyncTearDown(self) -> None:
        await self.session.close()
        self.tmp.cleanup()

    async def _read(self, html: str):
        target = Path(self.tmp.name) / "page.html"
        target.write_text(html, encoding="utf-8")
        await self.page.goto(target.as_uri())
        return await self.tool.execute({"what": "headings"}, TurnContext.fresh("t"))

    async def test_semantic_role_nested_framed_and_late_headings_are_all_read(self) -> None:
        result = await self._read(PAGE)
        self.assertTrue(result.ok)
        found = {(row["level"], row["text"]) for row in result.data["headings"]}
        self.assertEqual(found, {(1, "Uno"), (2, "Dos anidado"), (4, "Rol cuatro"), (5, "Cinco"), (2, "Dentro del marco"), (3, "Tardío")})
        self.assertTrue(result.data["untrusted"])

    async def test_a_page_without_headings_says_so_and_a_failed_read_is_not_an_empty_success(self) -> None:
        result = await self._read("<title>Vacía</title><p>sin encabezados</p>")
        self.assertTrue(result.ok)
        self.assertEqual(result.data["headings"], [])
        with mock.patch.object(browser, "_HEADING_JS", "els => { throw new Error('boom') }"):
            failed = await self._read(PAGE)
        self.assertFalse(failed.ok)
        self.assertNotIn("headings", failed.data)


if __name__ == "__main__":
    unittest.main()
