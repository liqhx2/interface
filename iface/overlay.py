"""Full-screen click-through annotation overlay.

The overlay is frameless, always on top, and transparent to mouse and
keyboard. On Windows it also sets WS_EX_TRANSPARENT | WS_EX_LAYERED and
WDA_EXCLUDEFROMCAPTURE so ``interface-cli screenshot`` does not photograph
the drawings unless ``--include-overlay`` is passed. Hit-testing skips this
HWND so clicks still land on the window underneath.
"""
from __future__ import annotations

import sys
import time

OVERLAY_TITLE = "Interface Overlay"
WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOPMOST = 0x00000008


def apply_windows_overlay_styles(hwnd: int, *, exclude_from_capture: bool = True) -> None:
    """Click-through + optional capture exclusion. No-op off Windows."""
    if sys.platform != "win32" or not hwnd:
        return
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    hwnd = int(hwnd)
    get_long = getattr(user32, "GetWindowLongPtrW", None) or user32.GetWindowLongW
    set_long = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
    get_long.restype = ctypes.c_ssize_t if hasattr(ctypes, "c_ssize_t") else ctypes.c_long
    style = int(get_long(hwnd, GWL_EXSTYLE) or 0)
    style |= WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST
    set_long(hwnd, GWL_EXSTYLE, style)
    affinity = WDA_EXCLUDEFROMCAPTURE if exclude_from_capture else WDA_NONE
    try:
        user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
        if not user32.SetWindowDisplayAffinity(hwnd, affinity) and exclude_from_capture:
            # Older Windows 10: hide from most capture paths by painting black.
            user32.SetWindowDisplayAffinity(hwnd, 0x00000001)  # WDA_MONITOR
    except Exception:
        pass


def is_overlay_hwnd(hwnd: int, overlay_hwnd: int = 0) -> bool:
    hwnd = int(hwnd or 0)
    if not hwnd:
        return False
    if overlay_hwnd and hwnd == int(overlay_hwnd):
        return True
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW(hwnd, buf, 256)
        return buf.value == OVERLAY_TITLE
    except Exception:
        return False


def window_below_point(x: int, y: int, skip: set[int]) -> int:
    """Top visible non-skipped window whose rect contains (x, y). Windows only."""
    if sys.platform != "win32":
        return 0
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    GW_HWNDNEXT = 2
    skip = {int(h) for h in skip if h}

    class RECT(ctypes.Structure):
        _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                    ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

    hwnd = int(user32.GetTopWindow(0) or 0)
    while hwnd:
        if hwnd not in skip and user32.IsWindowVisible(hwnd):
            rect = RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                if rect.left <= x < rect.right and rect.top <= y < rect.bottom:
                    ex = 0
                    try:
                        get_long = getattr(user32, "GetWindowLongPtrW", None) or user32.GetWindowLongW
                        ex = int(get_long(hwnd, GWL_EXSTYLE) or 0)
                    except Exception:
                        ex = 0
                    if not (ex & WS_EX_TRANSPARENT):
                        return hwnd
        hwnd = int(user32.GetWindow(hwnd, GW_HWNDNEXT) or 0)
    return 0


def build_overlay_window():
    from PySide6.QtCore import QRectF, Qt, QTimer
    from PySide6.QtGui import QColor, QFont, QPainter, QPen
    from PySide6.QtWidgets import QWidget

    class OverlayWindow(QWidget):
        def __init__(self) -> None:
            super().__init__(None)
            self.items: list[dict] = []
            self.agent_cursor: dict | None = None
            self.origin = (0, 0)
            self.exclude_from_capture = True
            self.setWindowTitle(OVERLAY_TITLE)
            self.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.Tool
                | Qt.WindowType.WindowTransparentForInput
                | Qt.WindowType.WindowDoesNotAcceptFocus
            )
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
            self._fade = QTimer(self)
            self._fade.timeout.connect(self.update)
            self._fade.start(50)

        def native_hwnd(self) -> int:
            try:
                return int(self.winId())
            except Exception:
                return 0

        def apply_native(self) -> None:
            apply_windows_overlay_styles(self.native_hwnd(), exclude_from_capture=self.exclude_from_capture)

        def set_capture_exclusion(self, exclude: bool) -> None:
            self.exclude_from_capture = bool(exclude)
            self.apply_native()

        def cover(self, left: int, top: int, width: int, height: int) -> None:
            self.origin = (int(left), int(top))
            self.setGeometry(int(left), int(top), max(1, int(width)), max(1, int(height)))

        def set_agent_cursor(self, cursor: dict | None) -> None:
            self.agent_cursor = dict(cursor) if cursor else None
            self._sync_visible()
            self.update()

        def _sync_visible(self) -> None:
            if self.items or self.agent_cursor:
                if not self.isVisible():
                    self.show()
                    self.apply_native()
            elif self.isVisible():
                self.hide()

        def set_items(self, items: list[dict]) -> None:
            self.items = list(items or [])
            self._sync_visible()
            self.update()

        def paintEvent(self, event) -> None:  # noqa: N802
            if not self.items and not self.agent_cursor:
                return
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            now = time.time()
            ox, oy = self.origin
            for item in self.items:
                opacity = _item_opacity(item, now)
                if opacity <= 0:
                    continue
                color = QColor(str(item.get("color") or "#2dd4bf"))
                color.setAlphaF(max(0.0, min(1.0, opacity)))
                pen = QPen(color, 3)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                kind = item.get("kind")
                x = int(item.get("sx") or 0) - ox
                y = int(item.get("sy") or 0) - oy
                if kind == "circle":
                    r = int(item.get("radius") or 28)
                    painter.drawEllipse(QRectF(x - r, y - r, r * 2, r * 2))
                elif kind == "rect":
                    x2 = int(item.get("sx2") or x) - ox
                    y2 = int(item.get("sy2") or y) - oy
                    painter.drawRect(QRectF(min(x, x2), min(y, y2), abs(x2 - x), abs(y2 - y)))
                elif kind == "arrow":
                    x2 = int(item.get("sx2") or x) - ox
                    y2 = int(item.get("sy2") or y) - oy
                    _draw_arrow(painter, x, y, x2, y2, color)
                elif kind == "point":
                    age = max(0.0, now - float(item.get("created") or now))
                    pulse = 10 + int(10 * abs((age * 2) % 2 - 1))
                    painter.drawEllipse(QRectF(x - pulse, y - pulse, pulse * 2, pulse * 2))
                    painter.setBrush(color)
                    painter.drawEllipse(QRectF(x - 4, y - 4, 8, 8))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                elif kind == "label":
                    text = str(item.get("text") or "")
                    font = QFont("Segoe UI", 11)
                    font.setBold(True)
                    painter.setFont(font)
                    metrics = painter.fontMetrics()
                    w = metrics.horizontalAdvance(text) + 16
                    h = metrics.height() + 10
                    box = QRectF(x + 12, y - h - 8, w, h)
                    fill = QColor(18, 16, 24, int(210 * opacity))
                    painter.setBrush(fill)
                    painter.drawRoundedRect(box, 6, 6)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), text)
            if self.agent_cursor:
                cx = int(self.agent_cursor.get("x") or 0) - ox
                cy = int(self.agent_cursor.get("y") or 0) - oy
                age = max(0.0, now - float(self.agent_cursor.get("ts") or now))
                radius = 10 + int(min(18, age * 16))
                color = QColor("#67e8f9")
                color.setAlphaF(max(0.15, 0.85 - age * 0.4))
                painter.setPen(QPen(color, 2))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QRectF(cx - radius, cy - radius, radius * 2, radius * 2))
                painter.setBrush(color)
                painter.drawEllipse(QRectF(cx - 3, cy - 3, 6, 6))
            painter.end()

    return OverlayWindow()


def _item_opacity(item: dict, now: float) -> float:
    expires = item.get("expires")
    if expires is None:
        return 1.0
    try:
        remaining = float(expires) - now
    except (TypeError, ValueError):
        return 0.0
    if remaining <= 0:
        return 0.0
    if remaining < 0.4:
        return remaining / 0.4
    return 1.0


def _draw_arrow(painter, x1: int, y1: int, x2: int, y2: int, color) -> None:
    from math import atan2, cos, sin

    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QPolygonF

    painter.drawLine(x1, y1, x2, y2)
    angle = atan2(y2 - y1, x2 - x1)
    size = 14
    left = QPointF(x2 - size * cos(angle - 0.4), y2 - size * sin(angle - 0.4))
    right = QPointF(x2 - size * cos(angle + 0.4), y2 - size * sin(angle + 0.4))
    painter.setBrush(color)
    painter.drawPolygon(QPolygonF([QPointF(x2, y2), left, right]))
    painter.setBrush(Qt.BrushStyle.NoBrush)
