"""A throwaway native window for computer-use tests: one text field, one button, one status label.

Run it, drive it through the ui_* tools, and nothing of the owner's is ever touched:

    python scripts/ui_fixture.py [title]

Pressing the button copies the field into the label ("OK: <text>"), so a test can verify a click and a typed
value by reading the window back. Win32 controls, so UI Automation sees them without any setup.
"""

from __future__ import annotations

import sys

import win32api
import win32con
import win32gui

EDIT_ID, BUTTON_ID, LABEL_ID = 101, 102, 103
PAINTED = (200, 60, 340, 90)  # client rectangle of the painted, inaccessible «Confirmar»


def main(title: str = "JARVIS UI Fixture") -> None:
    instance = win32api.GetModuleHandle(None)
    controls: dict[int, int] = {}

    def on_message(hwnd: int, message: int, wparam: int, lparam: int) -> int:
        if message == win32con.WM_COMMAND and win32api.LOWORD(wparam) == BUTTON_ID:
            win32gui.SetWindowText(controls[LABEL_ID], "OK: " + win32gui.GetWindowText(controls[EDIT_ID]))
            return 0
        # A «button» that is only pixels: no child window, no accessible name. Only the visual tier can find it.
        if message == win32con.WM_PAINT:
            dc, paint = win32gui.BeginPaint(hwnd)
            win32gui.DrawText(dc, "Confirmar", -1, PAINTED, win32con.DT_CENTER | win32con.DT_VCENTER | win32con.DT_SINGLELINE)
            win32gui.EndPaint(hwnd, paint)
            return 0
        if message == win32con.WM_LBUTTONDOWN:
            x, y = win32api.LOWORD(lparam), win32api.HIWORD(lparam)
            if PAINTED[0] <= x < PAINTED[2] and PAINTED[1] <= y < PAINTED[3]:
                win32gui.SetWindowText(controls[LABEL_ID], "PINTADO: " + win32gui.GetWindowText(controls[EDIT_ID]))
            return 0
        if message == win32con.WM_DESTROY:
            win32gui.PostQuitMessage(0)
            return 0
        return win32gui.DefWindowProc(hwnd, message, wparam, lparam)

    window_class = win32gui.WNDCLASS()
    window_class.lpfnWndProc = on_message
    window_class.hInstance = instance
    window_class.lpszClassName = "JarvisUiFixture"
    window_class.hbrBackground = win32con.COLOR_WINDOW + 1
    window_class.hCursor = win32gui.LoadCursor(0, win32con.IDC_ARROW)
    win32gui.RegisterClass(window_class)
    hwnd = win32gui.CreateWindow("JarvisUiFixture", title, win32con.WS_OVERLAPPEDWINDOW, 200, 200, 460, 200, 0, 0, instance, None)
    # Shown without activation: a test can then prove that driving it never took the foreground.
    win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)
    child = win32con.WS_CHILD | win32con.WS_VISIBLE
    controls[EDIT_ID] = win32gui.CreateWindowEx(win32con.WS_EX_CLIENTEDGE, "EDIT", "", child | win32con.WS_TABSTOP | win32con.ES_AUTOHSCROLL,
                                                20, 20, 400, 26, hwnd, EDIT_ID, instance, None)
    controls[BUTTON_ID] = win32gui.CreateWindow("BUTTON", "Aplicar", child | win32con.WS_TABSTOP, 20, 60, 120, 30, hwnd, BUTTON_ID, instance, None)
    controls[LABEL_ID] = win32gui.CreateWindow("STATIC", "Sin aplicar", child, 20, 105, 400, 24, hwnd, LABEL_ID, instance, None)
    win32gui.PumpMessages()


if __name__ == "__main__":
    main(*sys.argv[1:2])
