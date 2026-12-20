"""Compact always-on-top HUD pill: placement math and the Qt bar.

The placement helpers are plain Python. The widget is created by the
Interface window and stays in that process so Pause, Kill, and approvals
keep working while the full window is hidden.
"""
from __future__ import annotations

ANCHORS = ("top-left", "top-center", "top-right")
DEFAULT_ANCHOR = "top-center"
HUD_MARGIN = 14
HUD_HEIGHT = 52


def normalize_anchor(anchor: str | None) -> str:
    text = str(anchor or DEFAULT_ANCHOR).strip().lower().replace("_", "-")
    if text in {"left", "topleft"}:
        return "top-left"
    if text in {"right", "topright"}:
        return "top-right"
    if text in {"center", "centre", "topcenter", "top-centre"}:
        return "top-center"
    if text in ANCHORS:
        return text
    return DEFAULT_ANCHOR


def hud_position(
    screen: tuple[int, int, int, int],
    hud_size: tuple[int, int],
    anchor: str = DEFAULT_ANCHOR,
    margin: int = HUD_MARGIN,
) -> tuple[int, int]:
    """Top-left of the HUD on a monitor rect (left, top, width, height)."""
    left, top, width, height = (int(v) for v in screen)
    hud_w, hud_h = (max(1, int(v)) for v in hud_size)
    margin = max(0, int(margin))
    anchor = normalize_anchor(anchor)
    y = top + margin
    if anchor == "top-left":
        x = left + margin
    elif anchor == "top-right":
        x = left + width - hud_w - margin
    else:
        x = left + max(0, (width - hud_w) // 2)
    max_x = left + max(0, width - hud_w)
    max_y = top + max(0, height - hud_h)
    x = min(max(x, left), max_x)
    y = min(max(y, top), max_y)
    return int(x), int(y)


def nearest_anchor(
    screen: tuple[int, int, int, int],
    hud_rect: tuple[int, int, int, int],
) -> str:
    """Snap a dragged HUD to top-left, top-center, or top-right."""
    left, _top, width, _height = (int(v) for v in screen)
    x, _y, w, _h = (int(v) for v in hud_rect)
    center = x + w / 2.0
    targets = {
        "top-left": left + width * 0.18,
        "top-center": left + width * 0.50,
        "top-right": left + width * 0.82,
    }
    return min(targets, key=lambda name: abs(center - targets[name]))


def clamp_hud(
    screen: tuple[int, int, int, int],
    pos: tuple[int, int],
    hud_size: tuple[int, int],
) -> tuple[int, int]:
    left, top, width, height = (int(v) for v in screen)
    hud_w, hud_h = (int(v) for v in hud_size)
    x = min(max(int(pos[0]), left), left + max(0, width - hud_w))
    y = min(max(int(pos[1]), top), top + max(0, height - hud_h))
    return x, y


def status_text(
    *,
    killed: bool,
    paused: bool,
    pause_reason: str = "",
    approve_each: bool = True,
    action: str = "",
    pipe_down: str = "",
) -> tuple[str, str]:
    """(label, color) for the HUD state chip."""
    if pipe_down:
        return "NO PIPE", "#ff5866"
    if killed:
        return "KILLED", "#ff5866"
    if paused:
        if pause_reason == "mouse":
            return "PAUSED · mouse", "#f5c97a"
        return "PAUSED", "#f5c97a"
    if action:
        clipped = action if len(action) <= 42 else action[:41] + "…"
        return clipped, "#8fd4a8"
    if not approve_each:
        return "ARMED · unattended", "#8fd4a8"
    return "ARMED", "#8fd4a8"


def build_hud_window(owner):
    """Create the HUD widget. Imported lazily so Linux unit tests can skip Qt."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QPainter, QPainterPath
    from PySide6.QtWidgets import (
        QHBoxLayout,
        QLabel,
        QPushButton,
        QWidget,
    )

    def _no_focus(widget):
        widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        return widget

    class HudWindow(QWidget):
        def __init__(self, host) -> None:
            super().__init__(None)
            self.host = host
            self.anchor = DEFAULT_ANCHOR
            self._drag = None
            self.setWindowTitle("Interface HUD")
            self.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.Tool
                | Qt.WindowType.WindowDoesNotAcceptFocus
            )
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            self.setFixedHeight(HUD_HEIGHT)
            self.setMinimumWidth(420)

            row = QHBoxLayout(self)
            row.setContentsMargins(16, 8, 12, 8)
            row.setSpacing(8)

            self.dot = QLabel("●")
            self.dot.setStyleSheet("color: #8fd4a8; font-size: 14px;")
            row.addWidget(self.dot)
            self.state_lab = QLabel("ARMED")
            self.state_lab.setStyleSheet("font-weight: 800; font-size: 13px;")
            row.addWidget(self.state_lab, 1)

            self.approve_btn = _no_focus(QPushButton("Approve"))
            self.approve_btn.setObjectName("Approve")
            self.approve_btn.clicked.connect(lambda: host.answer(True))
            self.deny_btn = _no_focus(QPushButton("Deny"))
            self.deny_btn.setObjectName("Deny")
            self.deny_btn.clicked.connect(lambda: host.answer(False))
            row.addWidget(self.approve_btn)
            row.addWidget(self.deny_btn)

            self.pause_btn = _no_focus(QPushButton("Pause"))
            self.pause_btn.clicked.connect(host.toggle_pause)
            row.addWidget(self.pause_btn)
            self.kill_btn = _no_focus(QPushButton("KILL"))
            self.kill_btn.setObjectName("Kill")
            self.kill_btn.setStyleSheet(
                "QPushButton { background: #b3202e; border: 1px solid #ff5866; color: white;"
                " font-weight: 800; padding: 6px 12px; border-radius: 8px; }"
                "QPushButton:hover { background: #d12a3a; }"
            )
            self.kill_btn.clicked.connect(host.kill)
            row.addWidget(self.kill_btn)
            self.expand_btn = _no_focus(QPushButton("Expand"))
            self.expand_btn.clicked.connect(host.show_full_window)
            row.addWidget(self.expand_btn)

            self.approve_btn.hide()
            self.deny_btn.hide()
            self.setStyleSheet(
                "QWidget { color: #e6e3ef; font-family: 'Segoe UI'; }"
                "QPushButton { background: #262238; border: 1px solid #3a3456; border-radius: 8px;"
                " padding: 6px 10px; color: #e6e3ef; }"
                "QPushButton:hover { background: #302a48; }"
                "QPushButton#Approve { background: #1f6b44; border: 1px solid #39b779; font-weight: 700; }"
                "QPushButton#Deny { background: #6b1f2a; border: 1px solid #b73946; font-weight: 700; }"
            )

        def paintEvent(self, event) -> None:  # noqa: N802
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            path = QPainterPath()
            path.addRoundedRect(self.rect().adjusted(1, 1, -1, -1), 18, 18)
            painter.fillPath(path, QColor(18, 16, 24, 230))
            painter.setPen(QColor(58, 52, 86, 220))
            painter.drawPath(path)
            painter.end()

        def mousePressEvent(self, event) -> None:  # noqa: N802
            if event.button() == Qt.MouseButton.LeftButton:
                self._drag = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            super().mousePressEvent(event)

        def mouseMoveEvent(self, event) -> None:  # noqa: N802
            if self._drag is not None and event.buttons() & Qt.MouseButton.LeftButton:
                self.move(event.globalPosition().toPoint() - self._drag)
            super().mouseMoveEvent(event)

        def mouseReleaseEvent(self, event) -> None:  # noqa: N802
            if self._drag is not None:
                self._drag = None
                self.host.snap_hud()
            super().mouseReleaseEvent(event)

        def closeEvent(self, event) -> None:  # noqa: N802
            # Closing the pill must not leave Interface running with no window.
            if not getattr(self.host, "_closing", False):
                event.ignore()
                self.host.show_full_window()
                return
            super().closeEvent(event)

        def refresh(self) -> None:
            host = self.host
            action = ""
            if host.current:
                action = str(host.current.get("summary") or host.current.get("kind") or "")
            elif host.active_action:
                action = host.active_action
            text, color = status_text(
                killed=host.killed,
                paused=host.paused,
                pause_reason=host.pause_reason,
                approve_each=host.approve_each,
                action=action,
                pipe_down=host.office.pipe_down,
            )
            self.state_lab.setText(text)
            self.state_lab.setStyleSheet(f"font-weight: 800; font-size: 13px; color: {color};")
            self.dot.setStyleSheet(f"color: {color}; font-size: 14px;")
            pending = bool(host.current) and not host.killed
            self.approve_btn.setVisible(pending)
            self.deny_btn.setVisible(pending)
            self.pause_btn.setEnabled(not host.killed)
            self.pause_btn.setText("Resume" if host.paused else "Pause")
            self.adjustSize()
            self.setFixedHeight(HUD_HEIGHT)

    return HudWindow(owner)
