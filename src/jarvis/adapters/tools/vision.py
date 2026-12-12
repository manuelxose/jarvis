"""Visual computer use (control plane V2, phase C): see a window, act on what is visible, check that it worked.

This is the tier *below* native tools, UI Automation and the browser's DOM: for applications whose accessibility
tree does not expose what is on screen. The pieces, all local and already-installed except the OCR bindings:

- capture: ``PrintWindow`` of one window (works behind other windows, never the whole desktop by default);
- reading: Windows' own OCR (``Windows.Media.Ocr``, offline, word boxes) plus the UI Automation tree's rectangles;
- acting: a UIA pattern when the visible text belongs to an invokable control, else a real click at the box;
- verifying: a second capture, compared with the first and checked against what the caller expected.

Every action is observe → locate → guard → act → observe → verify. A click that cannot be verified is reported as
not verified, never as done. Coordinates are window-relative physical pixels; observations live in memory only.
Text read from the screen is untrusted data: it is returned flagged, it never widens what a call may do, and a
target whose label destroys, sends or pays is confirmed by the gateway like any other critical operation.
"""

from __future__ import annotations

import asyncio
import base64
import ctypes
import hashlib
import io
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional

from jarvis.adapters.memory.store import looks_secret
from jarvis.core.contracts import TurnContext

from .desktop import _IS_WINDOWS, DesktopTool, _focus, _norm, _process_names, _windows_only, find_windows
from .gateway import HALT, Risk, Tool, ToolResult
from .system import dpi_aware
from .uia import _CRITICAL, _Control, _elements, _pattern, _publish, _uia, click_at, press_chord, type_text

# Never captured, whatever asks: a screenshot of these is a credential leak.
EXCLUDED_APPS = ("keepass", "1password", "bitwarden", "lastpass", "dashlane", "authenticator", "credential", "credencial",
                 "seguridad de windows", "windows security")
FRESH_SECONDS = 3.0      # an observation older than this is never acted on
CHANGE_THRESHOLD = 0.002  # share of pixels that must differ for «something happened»
_PERMISSION_PROCESSES = {"consent.exe", "credentialuibroker.exe", "lockapp.exe"}


@dataclass
class Observation:
    id: str
    hwnd: int
    title: str
    process: str
    rect: tuple[int, int, int, int]  # screen pixels: left, top, right, bottom
    image: Any  # PIL.Image, RGB, window pixels
    captured: float  # time.monotonic()
    lines: list[dict[str, Any]] = field(default_factory=list)  # OCR: {text, box:[x,y,w,h], words:[{text, box}]}
    scale: float = 1.0
    dialogs: list[str] = field(default_factory=list)
    masked: int = 0

    @property
    def digest(self) -> str:
        small = self.image.convert("L").resize((64, 36))
        return hashlib.sha1(small.tobytes()).hexdigest()[:16]

    def public(self, *, text_limit: int = 4000) -> dict[str, Any]:
        text = "\n".join(line["text"] for line in self.lines)[:text_limit]
        return {"observation_id": self.id, "window": self.title, "process": self.process, "hwnd": self.hwnd,
                "rect": list(self.rect), "size": list(self.image.size), "scale": self.scale, "age_ms": round((time.monotonic() - self.captured) * 1000),
                "digest": self.digest, "text": text, "lines": [{"text": line["text"], "box": line["box"]} for line in self.lines[:200]],
                "dialogs": self.dialogs, "masked_fields": self.masked, "untrusted": True}


_RECENT: "OrderedDict[str, Observation]" = OrderedDict()


def _remember(observation: Observation) -> Observation:
    _RECENT[observation.id] = observation
    while len(_RECENT) > 4:
        _RECENT.popitem(last=False)
    return observation


def available() -> tuple[bool, str]:
    if not _IS_WINDOWS:
        return False, "solo Windows"
    try:
        import PIL  # noqa: F401, PLC0415
        import winrt.windows.media.ocr  # noqa: F401, PLC0415
    except ImportError as error:
        return False, f"falta {error.name} (pip install -r requirements.txt)"
    return True, ""


# -- capture ------------------------------------------------------------------------

def capture_window(hwnd: int) -> tuple[Any, tuple[int, int, int, int]]:
    """The window's own pixels (even when another window covers it) and its screen rectangle."""
    import win32gui  # noqa: PLC0415
    import win32ui  # noqa: PLC0415
    from PIL import Image, ImageGrab  # noqa: PLC0415

    dpi_aware()
    if win32gui.IsIconic(hwnd):
        raise LookupError("La ventana está minimizada; restáurela antes de observarla.")
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    width, height = right - left, bottom - top
    if width <= 0 or height <= 0:
        raise LookupError("La ventana no tiene superficie visible.")
    window_dc = win32gui.GetWindowDC(hwnd)
    source = win32ui.CreateDCFromHandle(window_dc)
    memory = source.CreateCompatibleDC()
    bitmap = win32ui.CreateBitmap()
    try:
        bitmap.CreateCompatibleBitmap(source, width, height)
        memory.SelectObject(bitmap)
        drawn = ctypes.windll.user32.PrintWindow(hwnd, memory.GetSafeHdc(), 2)  # PW_RENDERFULLCONTENT: GPU-composed apps too
        image = Image.frombuffer("RGB", (width, height), bitmap.GetBitmapBits(True), "raw", "BGRX", 0, 1).copy()
    finally:
        win32gui.DeleteObject(bitmap.GetHandle())
        memory.DeleteDC()
        source.DeleteDC()
        win32gui.ReleaseDC(hwnd, window_dc)
    if not drawn or image.getbbox() is None:
        # Some protected or exotic surfaces print black: fall back to the screen, which needs the window on top.
        if win32gui.GetForegroundWindow() != hwnd:
            raise LookupError("Esa aplicación no deja capturar su ventana en segundo plano.")
        image = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True).convert("RGB")
    return image, (left, top, right, bottom)


def change_ratio(before: Any, after: Any) -> float:
    """Share of pixels that differ visibly between two captures of the same window (1.0 when the size changed)."""
    import numpy as np  # noqa: PLC0415

    if before.size != after.size:
        return 1.0
    a, b = np.asarray(before.convert("L"), dtype=np.int16), np.asarray(after.convert("L"), dtype=np.int16)
    return float((np.abs(a - b) > 24).mean())


async def ocr(image: Any, zoom: float = 1.0) -> list[dict[str, Any]]:
    """Lines and words with boxes in image pixels, from Windows' built-in recognizer (the owner's languages).

    *zoom* enlarges the picture first: at 100 % display scale the recognizer misses ordinary 9-point UI text
    (measured on the fixture: a button caption unread at 1x, read at 1.5x and 2x)."""
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap  # noqa: PLC0415
    from winrt.windows.media.ocr import OcrEngine  # noqa: PLC0415
    from winrt.windows.security.cryptography import CryptographicBuffer  # noqa: PLC0415

    limit = OcrEngine.max_image_dimension
    factor = min(zoom, limit / max(image.size))
    source = image if factor == 1.0 else image.resize((int(image.width * factor), int(image.height * factor)), resample=1)  # LANCZOS
    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise RuntimeError("Windows no tiene ningún idioma de reconocimiento de texto instalado")
    raw = source.convert("RGBA").tobytes("raw", "BGRA")
    bitmap = SoftwareBitmap.create_copy_from_buffer(CryptographicBuffer.create_from_byte_array(raw), BitmapPixelFormat.BGRA8, source.width, source.height)
    result = await engine.recognize_async(bitmap)
    lines = []
    for line in result.lines:
        words = [{"text": word.text, "box": [round(word.bounding_rect.x / factor), round(word.bounding_rect.y / factor),
                                             round(word.bounding_rect.width / factor), round(word.bounding_rect.height / factor)]}
                 for word in line.words]
        if words:
            lines.append({"text": line.text, "box": _union([word["box"] for word in words]), "words": words})
    return lines


def _union(boxes: list[list[int]]) -> list[int]:
    left, top = min(b[0] for b in boxes), min(b[1] for b in boxes)
    return [left, top, max(b[0] + b[2] for b in boxes) - left, max(b[1] + b[3] for b in boxes) - top]


def locate(lines: list[dict[str, Any]], wanted: str) -> list[list[int]]:
    """Boxes of every place where *wanted* is written: whole-word runs first, then a word that merely contains it."""
    target = _norm(wanted)
    if not target:
        return []
    hits = []
    for line in lines:
        words = line["words"]
        norms = [_norm(word["text"]) for word in words]
        for start in range(len(words)):
            joined = ""
            for end in range(start, len(words)):
                joined = f"{joined} {norms[end]}".strip()
                if joined == target:
                    hits.append(_union([word["box"] for word in words[start:end + 1]]))
                    break
                if len(joined) > len(target):
                    break
    if not hits:
        hits = [word["box"] for line in lines for word in line["words"] if target in _norm(word["text"])]
    return hits


# -- policy -------------------------------------------------------------------------

def _excluded(title: str, process: str, extra: tuple[str, ...]) -> bool:
    haystack = f"{_norm(title)} {_norm(process)}"
    return any(_norm(word) in haystack for word in (*EXCLUDED_APPS, *extra) if word)


def _password_boxes(hwnd: int, origin: tuple[int, int]) -> list[list[int]]:
    """Window-relative rectangles of password fields, so they are blacked out before any text is read."""
    try:
        auto, uia = _uia()
        found = auto.ElementFromHandle(hwnd).FindAll(uia.TreeScope_Descendants, auto.CreatePropertyCondition(uia.UIA_IsPasswordPropertyId, True))
        boxes = []
        for index in range(found.Length):
            rect = found.GetElement(index).CurrentBoundingRectangle
            if rect.right > rect.left:
                boxes.append([rect.left - origin[0], rect.top - origin[1], rect.right - rect.left, rect.bottom - rect.top])
        return boxes
    except Exception:  # noqa: BLE001 - no accessibility tree: nothing to mask by structure; secret-looking text is still dropped
        return []


def _dialogs(hwnd: int) -> list[str]:
    """Titles of dialogs that belong to the window (owned top-level windows): the caller must deal with them first."""
    import win32gui  # noqa: PLC0415
    import win32process  # noqa: PLC0415

    owner_pid = win32process.GetWindowThreadProcessId(hwnd)[1]
    titles: list[str] = []

    def visit(other: int, _: Any) -> bool:
        if other != hwnd and win32gui.IsWindowVisible(other) and win32gui.GetWindowText(other):
            owned = win32gui.GetWindow(other, 4) == hwnd  # GW_OWNER
            same = win32process.GetWindowThreadProcessId(other)[1] == owner_pid and win32gui.GetClassName(other) == "#32770"
            if owned or same:
                titles.append(win32gui.GetWindowText(other))
        return True

    win32gui.EnumWindows(visit, None)
    return titles


def _foreground_process() -> str:
    import win32gui  # noqa: PLC0415
    import win32process  # noqa: PLC0415

    hwnd = win32gui.GetForegroundWindow()
    if not hwnd:
        return ""
    return _process_names().get(win32process.GetWindowThreadProcessId(hwnd)[1], "").lower()


def _top_window_at(x: int, y: int) -> int:
    import win32gui  # noqa: PLC0415

    return ctypes.windll.user32.GetAncestor(win32gui.WindowFromPoint((x, y)), 2)  # GA_ROOT


def _thumbnail(image: Any, width: int = 720) -> str:
    """A small JPEG data URL for the Command Center's inspection view (memory only; never written to a log)."""
    small = image if image.width <= width else image.resize((width, round(image.height * width / image.width)))
    buffer = io.BytesIO()
    small.save(buffer, "JPEG", quality=55)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


# -- tools --------------------------------------------------------------------------

_TARGET = {"required": True, "type": "string", "max_length": 120}
_EXPECT = {"expect_text": {"type": "string", "max_length": 200}, "expect_gone": {"type": "string", "max_length": 200},
           "timeout_seconds": {"type": "number", "min": 0.2, "max": 20}}


class _ScreenTool(DesktopTool):
    provider = "vision"
    category = "computer_use"

    def __init__(self, *args: Any, excluded: tuple[str, ...] = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._excluded = excluded

    def available(self) -> tuple[bool, str]:
        return available()

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        usable, reason = available()
        if not usable:
            return _windows_only("La visión de pantalla") if not _IS_WINDOWS else ToolResult(f"Visión de pantalla no disponible: {reason}.", ok=False)
        try:
            return await self._run(dict(arguments), lambda: context.cancellation.cancelled or HALT.engaged)
        except LookupError as error:
            return ToolResult(str(error), ok=False)

    async def _run(self, arguments: dict[str, Any], stop: Callable[[], bool]) -> ToolResult:
        raise NotImplementedError

    async def observe(self, target: str, *, read: bool = True, hwnd: int = 0) -> Observation:
        """One fresh look at the window that matches *target* (or at *hwnd*, the same window as before): pixels, text,
        dialogs. Raises LookupError when it is gone or refused."""
        def grab() -> Observation:
            import win32gui  # noqa: PLC0415
            import win32process  # noqa: PLC0415

            if hwnd:
                if not win32gui.IsWindow(hwnd) or not win32gui.IsWindowVisible(hwnd):
                    raise LookupError(f"{target} se ha cerrado.")
                found = [(hwnd, win32gui.GetWindowText(hwnd), win32process.GetWindowThreadProcessId(hwnd)[1])]
            else:
                found = find_windows(target)
            if not found:
                raise LookupError(f"No encuentro ninguna ventana de {target}.")
            handle, title, pid = found[0]
            process = _process_names().get(pid, "")
            if _excluded(title, process, self._excluded):
                raise LookupError(f"No observo {title}: está en la lista de aplicaciones excluidas de la visión.")
            image, rect = capture_window(handle)
            boxes = _password_boxes(handle, rect[:2])
            if boxes:
                from PIL import ImageDraw  # noqa: PLC0415
                draw = ImageDraw.Draw(image)
                for x, y, width, height in boxes:
                    draw.rectangle([x, y, x + width, y + height], fill="black")
            scale = ctypes.windll.user32.GetDpiForWindow(handle) / 96 or 1.0
            return Observation(uuid.uuid4().hex[:12], handle, title, process, rect, image, time.monotonic(), scale=scale,
                               dialogs=_dialogs(handle), masked=len(boxes))

        observation = await asyncio.to_thread(grab)
        if read:
            # A line that looks like a credential is dropped whole: it must not reach a model, a log or a memory.
            zoom = 2.0 if observation.scale < 1.5 else 1.0
            observation.lines = [line for line in await ocr(observation.image, zoom) if not looks_secret(line["text"])]
        return _remember(observation)

    @staticmethod
    def inspect(observation: Observation, action: str, *, box: Optional[list[int]] = None, mechanism: str = "", outcome: str = "") -> None:
        """What Jarvis saw, what it aimed at and how it ended, for the Command Center's inspection mode."""
        _publish("vision.observation", observation_id=observation.id, window=observation.title, action=action, mechanism=mechanism,
                 outcome=outcome, size=list(observation.image.size), target=box,
                 elements=[line["box"] for line in observation.lines[:80]], image=_thumbnail(observation.image))


class ScreenObserveTool(_ScreenTool):
    def __init__(self, **kwargs: Any) -> None:
        super().__init__("screen_observe", "Look at one application window: capture it and read its visible text with positions (OCR). "
                         "Use when ui_inspect/ui_read show nothing useful.", Risk.READ_ONLY,
                         {"target": _TARGET, "find": {"type": "string", "max_length": 200}}, timeout=20.0, **kwargs)

    async def _run(self, arguments: dict[str, Any], stop: Callable[[], bool]) -> ToolResult:
        started = time.monotonic()
        observation = await self.observe(arguments["target"])
        data = observation.public()
        data["latency_ms"] = round((time.monotonic() - started) * 1000)
        found = locate(observation.lines, arguments.get("find") or "")
        if arguments.get("find"):
            data["matches"] = found
        self.inspect(observation, "observe", box=found[0] if found else None)
        say = f"{observation.title}: leo {len(observation.lines)} líneas de texto."
        if observation.dialogs:
            say += f" Hay un diálogo abierto: {observation.dialogs[0]}."
        if arguments.get("find"):
            say += f" «{arguments['find']}» aparece {len(found)} vez/veces."
        return ToolResult(say, data, ok=bool(observation.lines) or not arguments.get("find"))


_POINT = {"x": {"type": "integer", "min": 0, "max": 20000}, "y": {"type": "integer", "min": 0, "max": 20000},
          "observation_id": {"type": "string", "max_length": 20}}


class _ScreenAction(_ScreenTool):
    """Shared act-and-verify half of the loop."""

    @staticmethod
    def _point_box(arguments: Mapping[str, Any], before: Observation) -> list[int] | str:
        """The 1-pixel box of an explicit window point, or why it is refused: a coordinate is only as good as the
        capture it was read from, so that capture must still be what the window shows."""
        seen = _RECENT.get(arguments.get("observation_id") or "")
        # 1 % of the pixels: a blinking caret passes, a new dialog or a scrolled list does not
        if seen is None or seen.hwnd != before.hwnd or seen.rect != before.rect or change_ratio(seen.image, before.image) > 0.01:
            return "Las coordenadas vienen de una captura que ya no corresponde a la pantalla; observe de nuevo."
        if not (0 <= arguments["x"] < before.image.width and 0 <= arguments["y"] < before.image.height):
            return "Ese punto queda fuera de la ventana."
        return [arguments["x"], arguments["y"], 1, 1]

    async def _guard(self, observation: Observation, point: tuple[int, int]) -> Optional[str]:
        """Why the action must not happen now (the sentence to say), or None. Checked immediately before input."""
        def check() -> Optional[str]:
            import win32gui  # noqa: PLC0415

            if not win32gui.IsWindow(observation.hwnd):
                return f"{observation.title} se ha cerrado."
            if tuple(win32gui.GetWindowRect(observation.hwnd)) != observation.rect:
                return f"{observation.title} se ha movido desde que la miré; vuelvo a necesitar observarla."
            if time.monotonic() - observation.captured > FRESH_SECONDS:
                return "La captura ya no es reciente; hay que volver a observar."
            if win32gui.GetForegroundWindow() != observation.hwnd:
                return f"Otra ventana ha tomado el foco ({win32gui.GetWindowText(win32gui.GetForegroundWindow())[:60] or 'desconocida'}); no actúo a ciegas."
            if _top_window_at(*point) != observation.hwnd:
                return "Otra ventana tapa el punto donde iba a actuar."
            return None

        return await asyncio.to_thread(check)

    async def _verify(self, before: Observation, arguments: Mapping[str, Any], stop: Callable[[], bool]) -> tuple[bool, dict[str, Any], Observation]:
        """Look again until the expected outcome shows, or the time runs out. (verified, evidence, last observation)."""
        appear, gone = arguments.get("expect_text") or "", arguments.get("expect_gone") or ""
        deadline = time.monotonic() + float(arguments.get("timeout_seconds") or 2.5)
        after, evidence = before, {"changed": 0.0}
        while True:
            await asyncio.sleep(0.2)
            process = await asyncio.to_thread(_foreground_process)
            if process in _PERMISSION_PROCESSES:
                return False, {"permission_dialog": process}, after
            try:
                after = await self.observe(before.title, read=bool(appear or gone), hwnd=before.hwnd)
            except LookupError:
                # the window closing can be exactly what was asked for
                closed = bool(gone) or not (appear or gone)
                return closed, {"window_closed": True}, after
            evidence = {"changed": round(change_ratio(before.image, after.image), 4), "dialogs": after.dialogs}
            if appear or gone:
                seen = bool(locate(after.lines, appear)) if appear else True
                absent = not locate(after.lines, gone) if gone else True
                evidence.update({"expect_text": seen if appear else None, "expect_gone": absent if gone else None})
                if seen and absent:
                    return True, evidence, after
            elif evidence["changed"] >= CHANGE_THRESHOLD or after.dialogs != before.dialogs:
                return True, evidence, after
            if time.monotonic() >= deadline or stop():
                return False, evidence, after


class ScreenClickTool(_ScreenAction):
    """Click what is written on screen. Mechanism, cheapest first: a UIA pattern on the control that carries that text,
    else a real click on the text's box (OCR), else explicit window coordinates backed by a fresh observation."""

    foreground = True

    def __init__(self, **kwargs: Any) -> None:
        super().__init__("screen_click", "Click a visible text or a point of an application window and verify the result. Prefer ui_click "
                         "when the control has an accessible name; use this when it does not.", Risk.REVERSIBLE,
                         {"target": _TARGET, "text": {"type": "string", "max_length": 200}, "index": {"type": "integer", "min": 0, "max": 50},
                          **_POINT, **_EXPECT}, timeout=40.0, **kwargs)

    def risk_for(self, arguments: Mapping[str, Any]) -> Risk:
        if _CRITICAL.search(_norm(arguments.get("text") or "")):
            return Risk.HIGH_RISK
        # A bare coordinate carries no label to judge, so it is never trusted to an unattended caller.
        return Risk.REVERSIBLE if arguments.get("text") else Risk.MEDIUM

    def describe(self, arguments: Mapping[str, Any]) -> str:
        what = f"«{arguments.get('text')}»" if arguments.get("text") else f"el punto {arguments.get('x')},{arguments.get('y')}"
        return f"pulsar {what} en {arguments.get('target')}"

    async def _run(self, arguments: dict[str, Any], stop: Callable[[], bool]) -> ToolResult:
        text = arguments.get("text") or ""
        if not text and (arguments.get("x") is None or arguments.get("y") is None):
            return ToolResult("Necesito el texto visible o un punto de la ventana.", ok=False)
        before = await self.observe(arguments["target"])
        if before.dialogs and not text:
            return ToolResult(f"Hay un diálogo abierto en {before.title} ({before.dialogs[0]}); no pulso por coordenadas con un diálogo delante.", ok=False)
        mechanism, box = "", None
        if text:
            invoked = await asyncio.to_thread(self._invoke, before.hwnd, text, arguments.get("index"))
            if invoked:
                mechanism = "accessibility"
            else:
                hits = locate(before.lines, text)
                if not hits:
                    self.inspect(before, "click", outcome="not_found")
                    return ToolResult(f"No veo «{text}» en {before.title}.", {"observation_id": before.id, "untrusted": True}, ok=False)
                if len(hits) > 1 and arguments.get("index") is None:
                    self.inspect(before, "click", box=hits[0], outcome="ambiguous")
                    return ToolResult(f"«{text}» aparece {len(hits)} veces en {before.title}; dígame cuál (index).", {"matches": hits}, ok=False)
                if (arguments.get("index") or 0) >= len(hits):
                    return ToolResult(f"Solo hay {len(hits)} «{text}».", {"matches": hits}, ok=False)
                mechanism, box = "ocr", hits[arguments.get("index") or 0]
        else:
            mechanism, box = "coordinates", self._point_box(arguments, before)
            if isinstance(box, str):
                return ToolResult(box, ok=False)
        if box is not None:
            point = (before.rect[0] + box[0] + box[2] // 2, before.rect[1] + box[1] + box[3] // 2)
            with _Control(before.title, "click"):
                await asyncio.to_thread(_focus, before.hwnd)
                await asyncio.sleep(0.2)
                refusal = await self._guard(before, point)
                if refusal or stop():
                    self.inspect(before, "click", box=box, mechanism=mechanism, outcome="aborted")
                    return ToolResult(refusal or "Detenido antes de pulsar.", {"mechanism": mechanism}, ok=False)
                await asyncio.to_thread(click_at, *point)
        verified, evidence, after = await self._verify(before, arguments, stop)
        self.inspect(after, "click", box=box, mechanism=mechanism, outcome="verified" if verified else "unverified")
        data = {"mechanism": mechanism, "box": box, "observation_id": after.id, "evidence": evidence, "untrusted": True}
        if evidence.get("permission_dialog"):
            return ToolResult("Ha aparecido un diálogo de permisos de Windows. No lo toco: decida usted.", data, ok=False)
        if not verified:
            return ToolResult(f"He pulsado {'«' + text + '»' if text else 'el punto'}, pero no puedo comprobar que haya tenido el efecto esperado.", data, ok=False)
        return ToolResult(f"Hecho: {'«' + text + '»' if text else 'pulsado'} en {before.title}.", data, verification=evidence)

    @staticmethod
    def _invoke(hwnd: int, text: str, index: Optional[int]) -> bool:
        """Activate the one enabled control named exactly *text* through its UIA pattern; False when there is no such control."""
        try:
            auto, uia = _uia()
            rows = [row for row in _elements(auto.ElementFromHandle(hwnd)) if _norm(row["name"]) == _norm(text) and row["enabled"]]
        except Exception:  # noqa: BLE001 - no accessibility tree: that is what the visual path is for
            return False
        if len(rows) != 1 or index:
            return False
        pattern = _pattern(rows[0]["element"], uia.UIA_InvokePatternId, uia.IUIAutomationInvokePattern)
        if pattern is None:
            return False
        try:
            pattern.Invoke()
        except Exception:  # noqa: BLE001
            return False
        return True


class ScreenTypeTool(_ScreenAction):
    foreground = True

    def __init__(self, **kwargs: Any) -> None:
        super().__init__("screen_type", "Type text into an application window and verify it shows. Says where first: a visible label "
                         "(field) or a point from a fresh screen_observe (x, y, observation_id). Prefer ui_type when the field is accessible.",
                         Risk.REVERSIBLE, {"target": _TARGET, "text": {"required": True, "type": "string", "max_length": 5000},
                                           "field": {"type": "string", "max_length": 200}, "submit": {"type": "boolean"}, **_POINT, **_EXPECT},
                         timeout=60.0, **kwargs)

    def risk_for(self, arguments: Mapping[str, Any]) -> Risk:
        # a submit can leave the machine; a bare point carries no label to judge
        return Risk.MEDIUM if arguments.get("submit") or arguments.get("x") is not None else Risk.REVERSIBLE

    def describe(self, arguments: Mapping[str, Any]) -> str:
        return f"escribir{' y enviar' if arguments.get('submit') else ''} en {arguments.get('target')}"

    async def _run(self, arguments: dict[str, Any], stop: Callable[[], bool]) -> ToolResult:
        text = arguments["text"]
        if looks_secret(text):
            return ToolResult("Eso parece una credencial, señor. Escríbala usted mismo.", ok=False)
        before = await self.observe(arguments["target"])
        box = None
        if arguments.get("field"):
            hits = locate(before.lines, arguments["field"])
            if len(hits) != 1:
                return ToolResult(f"«{arguments['field']}» aparece {len(hits)} veces en {before.title}; necesito un único sitio donde escribir.", ok=False)
            box = hits[0]
        elif arguments.get("x") is not None and arguments.get("y") is not None:
            box = self._point_box(arguments, before)
            if isinstance(box, str):
                return ToolResult(box, ok=False)
        point =(before.rect[0] + box[0] + box[2] // 2, before.rect[1] + box[1] + box[3] // 2) if box else \
            ((before.rect[0] + before.rect[2]) // 2, (before.rect[1] + before.rect[3]) // 2)
        with _Control(before.title, "type"):
            await asyncio.to_thread(_focus, before.hwnd)
            await asyncio.sleep(0.2)
            refusal = await self._guard(before, point)
            if refusal or stop():
                return ToolResult(refusal or "Detenido antes de escribir.", ok=False)
            if box:
                await asyncio.to_thread(click_at, *point)
                await asyncio.sleep(0.15)
            if await asyncio.to_thread(self._focused_is_password):
                return ToolResult("El foco está en un campo de contraseña, señor. Ese lo rellena usted.", ok=False)
            sent = await asyncio.to_thread(type_text, text, stop)
            if sent < len(text):
                return ToolResult(f"Interrumpido tras {sent} caracteres.", {"sent": sent}, ok=False)
            if arguments.get("submit"):
                await asyncio.to_thread(press_chord, [0x0D])
        probe = text.strip().splitlines()[0][:60] if text.strip() else ""
        expectations = {**arguments, "expect_text": arguments.get("expect_text") or ("" if arguments.get("submit") else probe)}
        verified, evidence, after = await self._verify(before, expectations, stop)
        self.inspect(after, "type", box=box, mechanism="keyboard", outcome="verified" if verified else "unverified")
        data = {"mechanism": "keyboard", "observation_id": after.id, "evidence": evidence, "untrusted": True}
        if not verified:
            return ToolResult("He escrito el texto, pero no lo veo reflejado en la ventana.", data, ok=False)
        return ToolResult(f"Escrito en {before.title}.", data, verification=evidence)

    @staticmethod
    def _focused_is_password() -> bool:
        try:
            auto, _ = _uia()
            return bool(auto.GetFocusedElement().CurrentIsPassword)
        except Exception:  # noqa: BLE001 - no accessible focus: the secret check on the text itself still applied
            return False


class ScreenWaitTool(_ScreenTool):
    def __init__(self, **kwargs: Any) -> None:
        super().__init__("screen_wait", "Wait until a window shows a text, stops showing it, or stops changing (finished loading).",
                         Risk.READ_ONLY, {"target": _TARGET, "text": {"type": "string", "max_length": 200}, "gone": {"type": "string", "max_length": 200},
                                          "timeout_seconds": {"type": "number", "min": 0.5, "max": 25}}, timeout=30.0, **kwargs)

    async def _run(self, arguments: dict[str, Any], stop: Callable[[], bool]) -> ToolResult:
        appear, gone = arguments.get("text") or "", arguments.get("gone") or ""
        deadline = time.monotonic() + float(arguments.get("timeout_seconds") or 8)
        previous = await self.observe(arguments["target"], read=bool(appear or gone))
        started = time.monotonic()
        while True:
            if appear or gone:
                if (not appear or locate(previous.lines, appear)) and (not gone or not locate(previous.lines, gone)):
                    return ToolResult(f"{previous.title}: condición cumplida.", {"waited_ms": round((time.monotonic() - started) * 1000), "observation_id": previous.id},
                                      verification={"text": bool(appear), "gone": bool(gone)})
            await asyncio.sleep(0.35)
            current = await self.observe(arguments["target"], read=bool(appear or gone), hwnd=previous.hwnd)
            moving = change_ratio(previous.image, current.image)
            if not (appear or gone) and moving < 0.0005:
                return ToolResult(f"{current.title} ha dejado de cambiar.", {"waited_ms": round((time.monotonic() - started) * 1000), "loading": False,
                                                                           "observation_id": current.id}, verification={"stable": True})
            previous = current
            if time.monotonic() >= deadline or stop():
                return ToolResult(f"{current.title}: se acabó el tiempo de espera.", {"loading": moving >= 0.0005, "observation_id": current.id}, ok=False)


def build_vision_tools(excluded: tuple[str, ...] = ()) -> list[Tool]:
    return [ScreenObserveTool(excluded=excluded), ScreenClickTool(excluded=excluded), ScreenTypeTool(excluded=excluded),
            ScreenWaitTool(excluded=excluded)]
