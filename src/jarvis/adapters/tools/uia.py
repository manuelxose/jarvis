"""Semantic computer use through Windows UI Automation (JARVIS-C03).

Order of preference for every action, cheapest and most reliable first:

1. a UIA *pattern* (Invoke, Value, Toggle, SelectionItem, ExpandCollapse, Scroll):
   works on the accessibility tree, without the focus, the mouse or the keyboard;
2. foreground input (``SendInput``) aimed at the element's own rectangle or the
   focused window. This takes the interactive mouse/keyboard, so it is announced
   with ``computer.control_started`` / ``computer.control_released`` and reported
   as ``mode: "foreground"`` in the result. It is never presented as background.

Elements are addressed by what they are (name, role, automation id), never by
stored handles or coordinates: each call finds its element again, so a stale
element or a dialog that appeared late is just another lookup, retried for a
bounded time. ``comtypes`` is the only dependency.
"""

from __future__ import annotations

import asyncio
import ctypes
import re
import threading
import time
from typing import Any, Callable, Mapping, Optional

from jarvis.core.contracts import TurnContext

from .desktop import _IS_WINDOWS, DesktopTool, _focus, _norm, _windows_only, find_windows
from .gateway import HALT, Risk, Tool, ToolResult
from .system import dpi_aware

ROLES = {50000: "button", 50002: "checkbox", 50003: "combobox", 50004: "edit", 50005: "link", 50006: "image", 50007: "listitem",
         50008: "list", 50009: "menu", 50010: "menubar", 50011: "menuitem", 50013: "radio", 50014: "scrollbar", 50015: "slider",
         50018: "tab", 50019: "tabitem", 50020: "text", 50021: "toolbar", 50023: "tree", 50024: "treeitem", 50025: "custom",
         50026: "group", 50029: "dataitem", 50030: "document", 50031: "splitbutton", 50032: "window", 50033: "pane",
         50036: "table", 50037: "titlebar"}
INTERACTIVE = {"button", "checkbox", "combobox", "edit", "link", "listitem", "menuitem", "radio", "tabitem", "treeitem",
               "document", "splitbutton", "slider"}
# A control whose name says it destroys, sends or pays is confirmed like any other critical operation.
_CRITICAL = re.compile(r"\b(?:eliminar|borrar|suprimir|delete|remove|formatear|format|desinstalar|uninstall|enviar|send|pagar|pay|comprar|buy|"
                       r"purchase|restablecer|reset|vaciar|empty|descartar|discard|no guardar|don t save)\b")
LOOKUP_SECONDS = 3.0

_local = threading.local()


def _uia() -> tuple[Any, Any]:
    """(IUIAutomation, generated module) for the calling thread; COM is initialised per thread."""
    if getattr(_local, "auto", None) is None:
        import comtypes  # noqa: PLC0415
        import comtypes.client  # noqa: PLC0415

        comtypes.CoInitialize()
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as module  # noqa: PLC0415

        _local.auto = comtypes.client.CreateObject(getattr(module, "CUIAutomation8", module.CUIAutomation), interface=module.IUIAutomation)
        _local.module = module
    dpi_aware()
    return _local.auto, _local.module


def available() -> tuple[bool, str]:
    if not _IS_WINDOWS:
        return False, "solo Windows"
    try:
        import comtypes  # noqa: F401, PLC0415
    except ImportError:
        return False, "comtypes no está instalado"
    return True, ""


def _pattern(element: Any, pattern_id: int, interface: Any) -> Any:
    try:
        raw = element.GetCurrentPattern(pattern_id)
        return raw.QueryInterface(interface) if raw else None
    except Exception:  # noqa: BLE001 - COMError: pattern not supported or element gone
        return None


def _window(target: str) -> tuple[Any, int, str]:
    """(root element, hwnd, title) of the window that matches *target*; raises LookupError."""
    auto, _ = _uia()
    found = find_windows(target)
    if not found:
        raise LookupError(f"No encuentro ninguna ventana de {target}.")
    hwnd, title, _ = found[0]
    return auto.ElementFromHandle(hwnd), hwnd, title


def _elements(root: Any, limit: int = 2000) -> list[dict[str, Any]]:
    """Visible controls under *root*, read in one cross-process call (a cache request)."""
    auto, uia = _uia()
    cache = auto.CreateCacheRequest()
    for prop in (uia.UIA_NamePropertyId, uia.UIA_ControlTypePropertyId, uia.UIA_AutomationIdPropertyId,
                 uia.UIA_BoundingRectanglePropertyId, uia.UIA_IsEnabledPropertyId, uia.UIA_IsOffscreenPropertyId):
        cache.AddProperty(prop)
    found = root.FindAllBuildCache(uia.TreeScope_Descendants, auto.ControlViewCondition, cache)
    rows = []
    for index in range(min(found.Length, limit)):
        element = found.GetElement(index)
        try:
            rect = element.CachedBoundingRectangle
            if element.CachedIsOffscreen or rect.right <= rect.left:
                continue
            rows.append({"element": element, "role": ROLES.get(element.CachedControlType, "other"), "name": element.CachedName or "",
                         "automation_id": element.CachedAutomationId or "", "enabled": bool(element.CachedIsEnabled),
                         "rect": [rect.left, rect.top, rect.right, rect.bottom]})
        except Exception:  # noqa: BLE001 - an element that vanished between the query and the read
            continue
    return rows


def _match(rows: list[dict[str, Any]], name: str, role: str, automation_id: str) -> list[dict[str, Any]]:
    wanted = _norm(name)
    hits = [row for row in rows
            if (not role or row["role"] == role) and (not automation_id or row["automation_id"] == automation_id)
            and (not wanted or wanted in _norm(row["name"]))]
    # Exact name first, then the shortest name that contains it ("Guardar" before "Guardar como...").
    return sorted(hits, key=lambda row: (_norm(row["name"]) != wanted, len(row["name"])))


def _find(target: str, name: str, role: str = "", automation_id: str = "", index: int = 0,
          stop: Callable[[], bool] = lambda: False) -> tuple[dict[str, Any], int, str]:
    """The element, found again on every call and retried while the UI settles (bounded)."""
    deadline = time.monotonic() + LOOKUP_SECONDS
    while True:
        root, hwnd, title = _window(target)
        hits = _match(_elements(root), name, role, automation_id)
        if len(hits) > index:
            return hits[index], hwnd, title
        if time.monotonic() >= deadline or stop():
            what = " ".join(part for part in (role, f"«{name}»" if name else "", automation_id) if part)
            raise LookupError(f"No encuentro {what or 'ese control'} en {title}.")
        time.sleep(0.25)


def _public(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if key != "element"}


# -- foreground input (announced; the last resort) ---------------------------------

class _KeyInput(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort), ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.c_void_p)]


class _Input(ctypes.Structure):
    class _Union(ctypes.Union):
        _fields_ = [("ki", _KeyInput), ("pad", ctypes.c_byte * 32)]  # sized as MOUSEINPUT, the largest member on x64

    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_ulong), ("u", _Union)]


_KEYUP, _UNICODE = 0x2, 0x4
VK = {"ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "enter": 0x0D, "intro": 0x0D, "tab": 0x09, "esc": 0x1B,
      "escape": 0x1B, "space": 0x20, "espacio": 0x20, "backspace": 0x08, "delete": 0x2E, "supr": 0x2E, "home": 0x24, "inicio": 0x24,
      "end": 0x23, "fin": 0x23, "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
      "izquierda": 0x25, "arriba": 0x26, "derecha": 0x27, "abajo": 0x28, **{f"f{n}": 0x6F + n for n in range(1, 13)}}


def _send(inputs: list[_Input]) -> None:
    array = (_Input * len(inputs))(*inputs)
    ctypes.windll.user32.SendInput(len(inputs), array, ctypes.sizeof(_Input))


def _key(vk: int = 0, scan: int = 0, flags: int = 0) -> _Input:
    return _Input(type=1, ki=_KeyInput(vk, scan, flags, 0, None))


def type_text(text: str, stop: Callable[[], bool] = lambda: False) -> int:
    """Type *text* into whatever has the keyboard focus; returns the characters sent before a stop."""
    sent = 0
    for char in text:
        if stop():
            break
        if char == "\n":
            _send([_key(0x0D), _key(0x0D, flags=_KEYUP)])
        else:
            units = char.encode("utf-16-le")  # an emoji is two UTF-16 units, sent as two key events
            for offset in range(0, len(units), 2):
                code = int.from_bytes(units[offset:offset + 2], "little")
                _send([_key(scan=code, flags=_UNICODE), _key(scan=code, flags=_UNICODE | _KEYUP)])
        sent += 1
        if sent % 40 == 0:
            time.sleep(0.01)  # let slow editors keep up, and give a stop a chance
    return sent


def parse_chord(keys: str) -> list[int]:
    """«ctrl+shift+s» -> virtual-key codes; raises ValueError on an unknown key."""
    codes = []
    for part in (p.strip().lower() for p in keys.split("+")):
        if part in VK:
            codes.append(VK[part])
        elif len(part) == 1 and part.isalnum():
            codes.append(ord(part.upper()))
        else:
            raise ValueError(f"tecla desconocida: {part}")
    return codes


def press_chord(codes: list[int]) -> None:
    _send([_key(code) for code in codes] + [_key(code, flags=_KEYUP) for code in reversed(codes)])


def release_modifiers() -> None:
    """Key-up for every modifier: after an interrupted chord nothing stays held down."""
    if _IS_WINDOWS:
        _send([_key(code, flags=_KEYUP) for code in (0x10, 0x11, 0x12, 0x5B)])


def _mouse(flags: int, data: int = 0) -> None:
    ctypes.windll.user32.mouse_event(flags, 0, 0, data, 0)


def _center(rect: list[int]) -> tuple[int, int]:
    return (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2


def click_at(x: int, y: int) -> None:
    ctypes.windll.user32.SetCursorPos(x, y)
    _mouse(0x2)
    _mouse(0x4)


class _Control:
    """Announces exclusive use of the mouse/keyboard for as long as the block runs."""

    def __init__(self, app: str, action: str) -> None:
        self.app, self.action = app, action

    def __enter__(self) -> None:
        _publish("computer.control_started", app=self.app, action=self.action)

    def __exit__(self, *_: Any) -> None:
        release_modifiers()
        _publish("computer.control_released", app=self.app, action=self.action)


def _publish(kind: str, **fields: Any) -> None:
    from jarvis.observability.event_hub import hub  # noqa: PLC0415

    hub.publish(kind, **fields)


# -- tools --------------------------------------------------------------------------

_TARGET = {"required": True, "type": "string", "max_length": 120}
_NAME = {"type": "string", "max_length": 200}
_ROLE = {"type": "string", "enum": sorted(set(ROLES.values()))}
_SELECTOR = {"target": _TARGET, "name": _NAME, "role": _ROLE, "automation_id": {"type": "string", "max_length": 200},
             "index": {"type": "integer", "min": 0, "max": 50}}


class _UiTool(DesktopTool):
    provider = "uia"
    category = "computer_use"

    def available(self) -> tuple[bool, str]:
        return available()

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        usable, reason = available()
        if not usable:
            return _windows_only("El control de interfaces") if not _IS_WINDOWS else ToolResult(f"Control de interfaces no disponible: {reason}.", ok=False)

        def stop() -> bool:
            return context.cancellation.cancelled or HALT.engaged

        try:
            return await asyncio.to_thread(self._run, dict(arguments), stop)
        except LookupError as error:
            return ToolResult(str(error), ok=False)

    def _run(self, arguments: dict[str, Any], stop: Callable[[], bool]) -> ToolResult:
        raise NotImplementedError

    @staticmethod
    def _selector(arguments: Mapping[str, Any]) -> tuple[str, str, str, int]:
        return arguments.get("name") or "", arguments.get("role") or "", arguments.get("automation_id") or "", arguments.get("index") or 0


class UiInspectTool(_UiTool):
    def __init__(self) -> None:
        super().__init__("ui_inspect", "List the controls (buttons, fields, menus...) of an application window from its accessibility tree.",
                         Risk.READ_ONLY, {"target": _TARGET, "name": _NAME, "role": _ROLE, "limit": {"type": "integer", "min": 1, "max": 400}})

    def _run(self, arguments: dict[str, Any], stop: Callable[[], bool]) -> ToolResult:
        root, hwnd, title = _window(arguments["target"])
        rows = _match(_elements(root), arguments.get("name") or "", arguments.get("role") or "", "")
        named = [row for row in rows if row["name"] or row["automation_id"]]
        interactive = [row for row in named if row["role"] in INTERACTIVE]
        shown = (interactive or named)[: arguments.get("limit") or 80]
        sample = ", ".join(f"{row['role']} «{row['name'][:40]}»" for row in shown[:8])
        return ToolResult(f"{title}: {len(interactive)} controles interactivos de {len(rows)}. {sample}.",
                          {"window": title, "hwnd": hwnd, "total": len(rows), "elements": [_public(row) for row in shown]})


class UiReadTool(_UiTool):
    def __init__(self) -> None:
        super().__init__("ui_read", "Read the visible text of an application window (labels, fields, document content).",
                         Risk.READ_ONLY, {"target": _TARGET, "max_chars": {"type": "integer", "min": 100, "max": 20000}})

    def _run(self, arguments: dict[str, Any], stop: Callable[[], bool]) -> ToolResult:
        _, uia = _uia()
        root, _, title = _window(arguments["target"])
        limit, parts = arguments.get("max_chars") or 4000, []
        for row in _elements(root):
            if row["role"] in ("edit", "document"):
                text = element_text(row["element"], uia, limit)
                if text:
                    parts.append(text)
            elif row["role"] in ("text", "link", "listitem", "treeitem", "tabitem", "dataitem") and row["name"]:
                parts.append(row["name"])
        text = "\n".join(dict.fromkeys(parts))[:limit]  # ordered, without the repeats UIA trees are full of
        return ToolResult(text[:600] or f"No leo texto en {title}.", {"window": title, "text": text, "chars": len(text)}, ok=bool(text))


def element_text(element: Any, uia: Any, limit: int = 4000) -> str:
    """Content of an edit/document: the Value pattern, else the Text pattern."""
    value = _pattern(element, uia.UIA_ValuePatternId, uia.IUIAutomationValuePattern)
    if value is not None:
        try:
            return value.CurrentValue or ""
        except Exception:  # noqa: BLE001
            pass
    text = _pattern(element, uia.UIA_TextPatternId, uia.IUIAutomationTextPattern)
    if text is not None:
        try:
            return text.DocumentRange.GetText(limit) or ""
        except Exception:  # noqa: BLE001
            pass
    return ""


class UiClickTool(_UiTool):
    """Activate a control by name. Pattern first (no focus, no mouse); a real click only when the control has no pattern."""

    def __init__(self) -> None:
        super().__init__("ui_click", "Click/activate a button, menu item, tab, checkbox, link or list item of a window, by its name.",
                         Risk.REVERSIBLE, {**_SELECTOR, "name": {**_NAME, "required": True}})

    def risk_for(self, arguments: Mapping[str, Any]) -> Risk:
        return Risk.HIGH_RISK if _CRITICAL.search(_norm(arguments.get("name") or "")) else Risk.REVERSIBLE

    def describe(self, arguments: Mapping[str, Any]) -> str:
        return f"pulsar «{arguments.get('name')}» en {arguments.get('target')}"

    def _run(self, arguments: dict[str, Any], stop: Callable[[], bool]) -> ToolResult:
        _, uia = _uia()
        row, hwnd, title = _find(arguments["target"], *self._selector(arguments), stop=stop)
        if not row["enabled"]:
            return ToolResult(f"«{row['name']}» está deshabilitado en {title}.", _public(row), ok=False)
        element = row["element"]
        for pattern_id, interface, method in (
            (uia.UIA_InvokePatternId, uia.IUIAutomationInvokePattern, "Invoke"),
            (uia.UIA_TogglePatternId, uia.IUIAutomationTogglePattern, "Toggle"),
            (uia.UIA_SelectionItemPatternId, uia.IUIAutomationSelectionItemPattern, "Select"),
            (uia.UIA_ExpandCollapsePatternId, uia.IUIAutomationExpandCollapsePattern, "Expand"),
        ):
            pattern = _pattern(element, pattern_id, interface)
            if pattern is None:
                continue
            try:
                getattr(pattern, method)()
            except Exception:  # noqa: BLE001 - e.g. Expand on an already expanded item: try the next pattern
                continue
            return ToolResult(f"Hecho: {row['name'] or row['role']}.", {**_public(row), "mode": "background_accessibility", "pattern": method},
                              verification={"pattern": method})
        with _Control(title, "click"):
            _focus(hwnd)
            time.sleep(0.15)
            click_at(*_center(row["rect"]))
        return ToolResult(f"Hecho: {row['name'] or row['role']}.", {**_public(row), "mode": "foreground", "pattern": "mouse"})


class UiTypeTool(_UiTool):
    """Put text in a field or document, verified by reading it back.

    A form field takes the Value pattern (background) and is replaced, as a person filling it would. A document
    (Notepad, Word, an editor) is typed into at the caret, in the foreground, and its existing content is only
    replaced with an explicit ``replace`` — that discards what was there, so it is a MEDIUM-risk call.
    """

    def __init__(self) -> None:
        super().__init__("ui_type", "Enter text into a field of a window (by field name/role), or type into its document at the caret.",
                         Risk.REVERSIBLE, {**_SELECTOR, "text": {"required": True, "type": "string", "max_length": 20000},
                                           "append": {"type": "boolean"}, "replace": {"type": "boolean"}, "submit": {"type": "boolean"}})

    def risk_for(self, arguments: Mapping[str, Any]) -> Risk:
        return Risk.MEDIUM if arguments.get("replace") else Risk.REVERSIBLE

    def describe(self, arguments: Mapping[str, Any]) -> str:
        return f"reemplazar todo el contenido del documento de {arguments.get('target')}"

    def _run(self, arguments: dict[str, Any], stop: Callable[[], bool]) -> ToolResult:
        _, uia = _uia()
        name, role, automation_id, index = self._selector(arguments)
        text = arguments["text"]
        if not (name or role or automation_id):
            role = ""  # first editable control of the window
        deadline = time.monotonic() + LOOKUP_SECONDS
        while True:
            root, hwnd, title = _window(arguments["target"])
            rows = [row for row in _match(_elements(root), name, role, automation_id) if row["role"] in ("edit", "document", "combobox")]
            if len(rows) > index or time.monotonic() >= deadline or stop():
                break
            time.sleep(0.25)
        if len(rows) <= index:
            raise LookupError(f"No encuentro un campo de texto{f' «{name}»' if name else ''} en {title}.")
        row = rows[index]
        element = row["element"]
        document = row["role"] == "document"
        value = None if document else _pattern(element, uia.UIA_ValuePatternId, uia.IUIAutomationValuePattern)
        mode = "background_accessibility"
        try:
            if value is None or value.CurrentIsReadOnly:
                raise RuntimeError("no value pattern")
            value.SetValue((value.CurrentValue or "") + text if arguments.get("append") else text)
        except Exception:  # noqa: BLE001 - documents and rich editors take keystrokes, at the caret
            mode = "foreground"
            with _Control(title, "type"):
                _focus(hwnd)
                try:
                    element.SetFocus()
                except Exception:  # noqa: BLE001 - the window focus is enough for a single-editor app
                    pass
                time.sleep(0.15)
                if arguments.get("replace") or (not document and not arguments.get("append")):
                    press_chord([0x11, ord("A")])  # select all, then type over it
                sent = type_text(text, stop)
                if sent < len(text):
                    return ToolResult(f"Interrumpido tras {sent} caracteres.", {"mode": mode, "sent": sent}, ok=False)
        if arguments.get("submit"):
            mode = "foreground"
            with _Control(title, "submit"):
                _focus(hwnd)
                press_chord([0x0D])
        time.sleep(0.1)
        # Verification: read the field back; rich editors normalise line ends, so compare without whitespace.
        read = element_text(element, uia, len(text) + 2000)
        squash = lambda value: "".join(value.split())  # noqa: E731
        verified = squash(text) in squash(read) if not arguments.get("submit") else None
        if verified is False:
            return ToolResult(f"He escrito en {title}, pero al leer el campo no veo el texto.", {"mode": mode, "read": read[:300]}, ok=False)
        return ToolResult(f"Texto introducido en {title}.", {**_public(row), "mode": mode, "chars": len(text)},
                          verification=None if verified is None else {"read_back": True})


class UiKeysTool(_UiTool):
    """Keyboard shortcut to a window: always foreground, always announced."""

    foreground = True

    def __init__(self) -> None:
        super().__init__("ui_keys", "Send a keyboard shortcut (e.g. ctrl+s, alt+f4, enter) to a window.", Risk.REVERSIBLE,
                         {"target": _TARGET, "keys": {"required": True, "type": "string", "max_length": 40}})

    def _run(self, arguments: dict[str, Any], stop: Callable[[], bool]) -> ToolResult:
        try:
            codes = parse_chord(arguments["keys"])
        except ValueError as error:
            return ToolResult(f"No conozco esa combinación: {error}.", ok=False)
        _, hwnd, title = _window(arguments["target"])
        with _Control(title, "keys"):
            _focus(hwnd)
            time.sleep(0.15)
            press_chord(codes)
        return ToolResult(f"{arguments['keys']} enviado a {title}.", {"mode": "foreground", "window": title})


class UiScrollTool(_UiTool):
    def __init__(self) -> None:
        super().__init__("ui_scroll", "Scroll a window's content up or down.", Risk.REVERSIBLE,
                         {"target": _TARGET, "direction": {"required": True, "type": "string", "enum": ["up", "down"]},
                          "pages": {"type": "integer", "min": 1, "max": 20}})

    def _run(self, arguments: dict[str, Any], stop: Callable[[], bool]) -> ToolResult:
        _, uia = _uia()
        root, hwnd, title = _window(arguments["target"])
        pages, down = arguments.get("pages") or 1, arguments["direction"] == "down"
        for row in _elements(root):
            scroll = _pattern(row["element"], uia.UIA_ScrollPatternId, uia.IUIAutomationScrollPattern)
            if scroll is None or not scroll.CurrentVerticallyScrollable:
                continue
            before = scroll.CurrentVerticalScrollPercent
            for _ in range(pages):
                scroll.Scroll(uia.ScrollAmount_NoAmount, uia.ScrollAmount_LargeIncrement if down else uia.ScrollAmount_LargeDecrement)
            after = scroll.CurrentVerticalScrollPercent
            return ToolResult(f"Desplazado en {title}.", {"mode": "background_accessibility", "from": before, "to": after},
                              verification={"moved": before != after})
        with _Control(title, "scroll"):  # no scrollable element exposed: wheel over the window centre
            _focus(hwnd)
            import win32gui  # noqa: PLC0415

            ctypes.windll.user32.SetCursorPos(*_center(list(win32gui.GetWindowRect(hwnd))))
            for _ in range(pages * 5):
                _mouse(0x0800, (-120 if down else 120) & 0xFFFFFFFF)
        return ToolResult(f"Desplazado en {title}.", {"mode": "foreground"})


class UiDragTool(_UiTool):
    """Drag one named element onto another. Coordinates of the elements' own rectangles: the least reliable path."""

    foreground = True

    def __init__(self) -> None:
        super().__init__("ui_drag", "Drag a named element of a window and drop it on another named element.", Risk.MEDIUM,
                         {"target": _TARGET, "source": {**_NAME, "required": True}, "destination": {**_NAME, "required": True}})

    def describe(self, arguments: Mapping[str, Any]) -> str:
        return f"arrastrar «{arguments.get('source')}» sobre «{arguments.get('destination')}» en {arguments.get('target')}"

    def _run(self, arguments: dict[str, Any], stop: Callable[[], bool]) -> ToolResult:
        source, hwnd, title = _find(arguments["target"], arguments["source"], stop=stop)
        destination, _, _ = _find(arguments["target"], arguments["destination"], stop=stop)
        (x0, y0), (x1, y1) = _center(source["rect"]), _center(destination["rect"])
        with _Control(title, "drag"):
            _focus(hwnd)
            time.sleep(0.15)
            ctypes.windll.user32.SetCursorPos(x0, y0)
            _mouse(0x2)
            try:
                for step in range(1, 21):
                    if stop():
                        return ToolResult("Arrastre interrumpido.", {"mode": "foreground"}, ok=False)
                    ctypes.windll.user32.SetCursorPos(x0 + (x1 - x0) * step // 20, y0 + (y1 - y0) * step // 20)
                    time.sleep(0.015)
            finally:
                _mouse(0x4)  # the button is always released, also on a stop
        return ToolResult(f"Arrastrado {source['name']} sobre {destination['name']}.", {"mode": "foreground", "from": source["rect"], "to": destination["rect"]})


def build_ui_tools() -> list[Tool]:
    return [UiInspectTool(), UiReadTool(), UiClickTool(), UiTypeTool(), UiKeysTool(), UiScrollTool(), UiDragTool()]
