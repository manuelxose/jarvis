"""Visual tier: where a text is on screen, when two captures differ, what is never looked at, what needs approval."""

import unittest

try:  # Pillow is a Windows-tier dependency: without it only the capture comparison is skipped
    from PIL import Image, ImageDraw
except ImportError:
    Image = None

from jarvis.adapters.tools.gateway import Risk
from jarvis.adapters.tools.vision import ScreenClickTool, ScreenTypeTool, _excluded, change_ratio, locate


def _line(*words: tuple[str, int]) -> dict:
    boxes = [{"text": text, "box": [x, 10, 40, 12]} for text, x in words]
    return {"text": " ".join(text for text, _ in words), "box": [0, 10, 400, 12], "words": boxes}


class VisionLogicTest(unittest.TestCase):
    def test_locate_joins_words_and_reports_every_place(self) -> None:
        lines = [_line(("Guardar", 0), ("como", 50)), _line(("No", 0), ("guardar", 50))]
        self.assertEqual(locate(lines, "guardar como"), [[0, 10, 90, 12]])
        self.assertEqual(len(locate(lines, "Guardar")), 2)  # ambiguous: the tool refuses to guess
        self.assertEqual(locate(lines, "uarda"), [[0, 10, 40, 12], [50, 10, 40, 12]])  # only as a last resort
        self.assertEqual(locate(lines, "Eliminar"), [])
        self.assertEqual(locate(lines, ""), [])

    @unittest.skipIf(Image is None, "Pillow is not installed")
    def test_change_ratio_separates_noise_from_a_real_change(self) -> None:
        before = Image.new("RGB", (200, 100), "white")
        after = before.copy()
        self.assertEqual(change_ratio(before, after), 0.0)
        ImageDraw.Draw(after).rectangle([10, 10, 60, 40], fill="black")
        self.assertGreater(change_ratio(before, after), 0.05)
        self.assertEqual(change_ratio(before, Image.new("RGB", (300, 100))), 1.0)

    def test_password_managers_are_never_observed(self) -> None:
        self.assertTrue(_excluded("Bóveda - Bitwarden", "Bitwarden.exe", ()))
        self.assertTrue(_excluded("Mi banco", "chrome.exe", ("banco",)))
        self.assertFalse(_excluded("Bloc de notas", "notepad.exe", ()))

    def test_a_bare_token_is_a_secret_even_without_a_label(self) -> None:
        from jarvis.adapters.memory.store import looks_secret

        for token in ("sk-ant-api03-" + "A" * 40, "ghp_" + "a1B2" * 9, "AKIA" + "ABCDEFGH12345678", "xoxb-1234567890-abcdef"):
            self.assertTrue(looks_secret(f"pega esto {token}"), token)
        self.assertFalse(looks_secret("el sketch-book de la tarea skate"))

    def test_risk_follows_what_the_click_would_do(self) -> None:
        click, typing = ScreenClickTool(), ScreenTypeTool()
        self.assertIs(click.risk_for({"target": "x", "text": "Aceptar"}), Risk.REVERSIBLE)
        self.assertIs(click.risk_for({"target": "x", "text": "Eliminar todo"}), Risk.HIGH_RISK)
        self.assertIs(click.risk_for({"target": "x", "x": 10, "y": 10}), Risk.MEDIUM)  # no label to judge
        self.assertIs(typing.risk_for({"target": "x", "text": "hola", "submit": True}), Risk.MEDIUM)


if __name__ == "__main__":
    unittest.main()
