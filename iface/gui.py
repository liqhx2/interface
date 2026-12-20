"""The Interface window: live log, Pause, a big Kill switch, and approve-each.

While this window is open it writes a heartbeat. interface-cli refuses every
action when the heartbeat is stale, so closing the window turns Grok Bot's
access off. The approve, re-arm, and pause controls take mouse clicks only
(no keyboard focus), and interface-cli refuses clicks on this window and keys
while it is focused, so the assistant cannot approve or re-arm itself.
"""
from __future__ import annotations

import os
import sys
import threading
import time
import uuid

from .dpi import set_process_dpi_aware

set_process_dpi_aware()  # before Qt loads, so capture and clicks share physical pixels

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Qt, QTimer, Signal

from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from . import (
    __version__,
    annotate,
    confirm,
    cursor as agent_cursor,
    direct_agent,
    hello,
    hooks,
    hotkey,
    hud,
    overlay,
    prefs,
    settings,
    speed,
    state,
    usage,
    voice,
)
from .approvals import ApprovalOffice, PipeServer
from .identity import APP_USER_MODEL_ID, acquire_single_instance, windows_mutex

APP_TITLE = "Interface"
VK_PAUSE = 0x13  # Pause/Break = panic key, kills from anywhere

STYLE = """
QWidget { background: #121018; color: #e6e3ef; font-family: 'Segoe UI'; font-size: 13px; }
QFrame#Panel { background: #1b1826; border: 1px solid #2c2840; border-radius: 10px; }
QPlainTextEdit { background: #0d0b12; border: 1px solid #2c2840; border-radius: 8px; font-family: Consolas, monospace; font-size: 12px; }
QPushButton { background: #262238; border: 1px solid #3a3456; border-radius: 8px; padding: 8px 14px; }
QPushButton:hover { background: #302a48; }
QPushButton#Kill { background: #b3202e; border: 2px solid #ff5866; color: white; font-size: 22px; font-weight: 800; padding: 18px; }
QPushButton#Kill:hover { background: #d12a3a; }
QPushButton#Approve { background: #1f6b44; border: 1px solid #39b779; font-weight: 700; }
QPushButton#Deny { background: #6b1f2a; border: 1px solid #b73946; font-weight: 700; }
QLabel#State { font-size: 18px; font-weight: 800; }
QLabel#Dim { color: #8b8c9a; }
QProgressBar#UsageBar { background: #0d0b12; border: 1px solid #2c2840; border-radius: 5px; max-height: 8px; }
QProgressBar#UsageBar::chunk { border-radius: 4px; }
QLabel#UsageCaption { font-size: 12px; }
QLabel#UsageHint { color: #8b8c9a; font-size: 12px; }
"""


def load_app_icon() -> QIcon:
    """Interface's own icon, from the package assets. Empty if it is missing."""
    from .paths import asset

    icon = QIcon()
    try:
        ico = asset("assets", "interface.ico") or asset("interface.ico")
        png = asset("assets", "interface.png") or asset("interface.png")
        if ico:
            icon = QIcon(str(ico))
        if png:
            icon.addFile(str(png))
    except Exception:
        return QIcon()
    return icon


def _hwnd_rect(hwnd: int):
    if sys.platform != "win32" or not hwnd:
        return None
    try:
        from .hands import window_physical_rect

        return window_physical_rect(hwnd)
    except Exception:
        return None


def _pause_key_down() -> bool:
    if sys.platform != "win32":
        return False
    import ctypes

    return bool(ctypes.windll.user32.GetAsyncKeyState(VK_PAUSE) & 0x8000)


def _no_focus(w):
    w.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    return w


def _event_type_bytes(event_type) -> bytes:
    try:
        if isinstance(event_type, bytes):
            return event_type
        if isinstance(event_type, str):
            return event_type.encode("ascii", "replace")
        return bytes(event_type)
    except Exception:
        return b""


def is_windows_msg_type(event_type) -> bool:
    raw = _event_type_bytes(event_type)
    return raw in (b"windows_generic_MSG", b"windows_dispatcher_MSG")


def is_windows_dispatcher_msg(event_type) -> bool:
    return _event_type_bytes(event_type) == b"windows_dispatcher_MSG"


def is_windows_input_event_type(event_type) -> bool:
    """Qt delivers mouse and key messages as windows_generic_MSG.

    qeventdispatcher_win.cpp (6.5 through dev) PeekMessage-loops with
    filterNativeEvent("windows_generic_MSG", &msg) before Translate/Dispatch.
    windows_dispatcher_MSG is only used in qt_internal_proc, the hidden
    timer/posted-event window, which never sees mouse or keyboard input.
    """
    raw = _event_type_bytes(event_type)
    return raw in (b"windows_generic_MSG", b"windows_dispatcher_MSG")


def should_eat_native_input(
    event_type,
    message: int,
    extra: int,
    *,
    bound: bool = False,
) -> bool:
    """Drop tagged synthetic input when the MSG is the thread's last retrieved message."""
    if not is_windows_input_event_type(event_type) or not bound:
        return False
    from . import hands as H

    # ``message`` here is a WM_* id, not a Qt pointer. Still avoid truthiness
    # so a VoidPtr-like object cannot collapse a real id to 0.
    mid = H.native_ptr_address(message) if not isinstance(message, int) else int(message)
    extra_n = int(extra) if extra is not None else 0
    return H.should_ignore_injected(mid, extra_n)


# mid -> (last_log_monotonic, suppressed_since_last). Touched only on the GUI thread.
_EATEN_LOG: dict[int, tuple[float, int]] = {}
_EATEN_LOG_INTERVAL = 1.0


def _reset_eaten_log() -> None:
    _EATEN_LOG.clear()


def _log_eaten_input(message_id: int) -> None:
    """Log at most once per second per message id; include a suppressed count on the next line."""
    try:
        mid = int(message_id) & 0xFFFF
        now = time.monotonic()
        last, suppressed = _EATEN_LOG.get(mid, (0.0, 0))
        if last and (now - last) < _EATEN_LOG_INTERVAL:
            _EATEN_LOG[mid] = (last, suppressed + 1)
            return
        from . import state

        detail = f"ignored tagged injected input (0x{mid:04x})"
        if suppressed:
            detail += f" ×{suppressed}"
        state.log_event("interface", "info", detail)
        _EATEN_LOG[mid] = (now, 0)
    except Exception:
        pass


class _InjectedInputFilter(QAbstractNativeEventFilter):
    """Ignore interface-cli input that lands on this window (title bar included).

    Every path must return a (bool, int) tuple; a bare False is an invalid
    result for the Qt binding. Mouse and key messages arrive as windows_generic_MSG.
    The filter eats a tagged message only when msg.time/pt match GetMessageTime
    and GetMessagePos, so a stale GetMessageExtraInfo cannot eat a real click.
    """

    def nativeEventFilter(self, eventType, message):
        try:
            if not is_windows_input_event_type(eventType):
                return False, 0
            from . import hands as H

            mid, wparam, msg_time, msg_pt = H.native_message_record(message)
            if not H.is_current_retrieved_message(msg_time, msg_pt, H.message_time(), H.message_pos()):
                return False, 0
            extra = H.injected_extra_for_message(mid, wparam)
            if H.should_ignore_injected(mid, extra):
                _log_eaten_input(mid)
                return True, 0
        except Exception:
            return False, 0
        return False, 0


_INJECTED_FILTER = None
_HOTKEY_FILTER = None


def install_injected_input_filter(app) -> None:
    """Install once on the QApplication. Kept alive in _INJECTED_FILTER."""
    global _INJECTED_FILTER
    if not sys.platform.startswith("win") or app is None or _INJECTED_FILTER is not None:
        return
    filt = _InjectedInputFilter()
    app.installNativeEventFilter(filt)
    _INJECTED_FILTER = filt


class _HotkeyFilter(QAbstractNativeEventFilter):
    """Ctrl+Space (or the fallback chord) toggles the compact HUD."""

    def __init__(self, host) -> None:
        super().__init__()
        self.host = host

    def nativeEventFilter(self, eventType, message):
        try:
            if not is_windows_msg_type(eventType):
                return False, 0
            from . import hands as H

            mid, wparam, _msg_time, _msg_pt = H.native_message_record(message)
            if self.host._hotkey.matches(mid, wparam):
                self.host.toggle_hud()
                return True, 0
            if int(mid) == hotkey.WM_HOTKEY and int(wparam) == hotkey.PROMPT_HOTKEY_ID:
                self.host.toggle_prompt()
                return True, 0
        except Exception:
            return False, 0
        return False, 0


def install_hotkey_filter(app, host) -> None:
    global _HOTKEY_FILTER
    if app is None or host is None or _HOTKEY_FILTER is not None:
        return
    filt = _HotkeyFilter(host)
    app.installNativeEventFilter(filt)
    _HOTKEY_FILTER = filt


class _HelloSignal(QObject):
    """Hop from the Hello worker back onto the Qt thread. No sleeping here."""

    finished = Signal(int, str, str, str)


class InterfaceWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.setMinimumSize(560, 640)
        self._icon = load_app_icon()
        if not self._icon.isNull():
            self.setWindowIcon(self._icon)
        self.control = state.Control.load()
        # A fresh window starts un-killed and un-paused. Restarting Interface
        # clears a previous Kill. That is intended: opening the window is the
        # user's act, and control.json cannot keep the kill or pause.
        # Approve-each is restored from the GUI-only DPAPI preference. A
        # missing or unverifiable value, or any file the CLI can write, is ON.
        loaded = prefs.load_pref()
        self.approve_each = loaded.approve_each
        self._saved_approve_each_off = not loaded.approve_each
        self._saved_off_at = None if loaded.approve_each else loaded.saved_at
        self._pref_warning = ""
        self._pending_off_token = ""
        self.killed = False
        self.paused = False
        self.pause_reason = ""
        self.compact = False
        self.mouse_takeover = True
        self.active_action = ""
        self._overlay_in_capture = False
        self.speed = speed.load()
        self.pending_confirm = None
        self.prompt_open = False
        self.prompt_reply = ""
        self._prompt_rid = ""
        loaded_settings = settings.load_settings()
        self.routing = loaded_settings.get("routing") or "bridge"
        self.voice_phase = ""
        self.voice_seconds = 0.0
        self.voice_level = 0.0
        self.heard_text = ""
        self._direct_status = ""
        self._direct_reply = None
        self._direct_error = ""
        self._direct_cancel = False
        self._ptt_busy = False
        self._heard_until = 0.0
        self._hello_nonce = ""
        self.control.approve_each = self.approve_each
        self.control.killed = False
        self.control.paused = False
        self.control.save()
        self._hello_opt_out = False
        self._epoch = 0
        self._closing = False
        self.log_offset = 0
        self.current: dict | None = None  # approval being shown, held in memory
        self.office = ApprovalOffice()
        self.office.approve_each = self.approve_each
        self.office.killed = False
        self.office.paused = False
        self._hello_bus = _HelloSignal(self)
        self._hello_bus.finished.connect(self._on_hello_finished)
        self._pipe: PipeServer | None = None
        if sys.platform.startswith("win"):
            try:
                self._pipe = PipeServer(self.office)
                self._pipe.start()
            except Exception as exc:
                state.log_event("interface", "error", f"approval pipe did not start: {exc}")

        root = QWidget()
        lay = QVBoxLayout(root)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)

        head = QHBoxLayout()
        if not self._icon.isNull():
            mark = QLabel()
            mark.setPixmap(self._icon.pixmap(22, 22))
            head.addWidget(mark)
        brand = QLabel(f"Interface  ·  v{__version__}")
        brand.setObjectName("Brand")
        brand.setStyleSheet("font-weight: 700; font-size: 15px;")
        head.addWidget(brand)
        head.addStretch()
        self.state_lab = QLabel()
        self.state_lab.setObjectName("State")
        head.addWidget(self.state_lab)
        lay.addLayout(head)

        self.kill_btn = _no_focus(QPushButton("KILL  —  stop all access"))
        self.kill_btn.setObjectName("Kill")
        self.kill_btn.clicked.connect(self.kill)
        lay.addWidget(self.kill_btn)
        self.hello_lab = QLabel("")
        self.hello_lab.setWordWrap(True)
        self.hello_lab.setStyleSheet("color: #f5c97a;")
        self.hello_lab.hide()
        lay.addWidget(self.hello_lab)
        self.hello_opt = _no_focus(QPushButton("Continue this session without Windows Hello"))
        self.hello_opt.clicked.connect(self._opt_out_hello)
        self.hello_opt.hide()
        lay.addWidget(self.hello_opt)
        self.pipe_lab = QLabel("")
        self.pipe_lab.setWordWrap(True)
        self.pipe_lab.setStyleSheet("color: #ff5866;")
        self.pipe_lab.hide()
        lay.addWidget(self.pipe_lab)
        self.pref_lab = QLabel("")
        self.pref_lab.setObjectName("ApproveEachPref")
        self.pref_lab.setWordWrap(True)
        self.pref_lab.setStyleSheet("color: #f5c97a; font-weight: 700;")
        self.pref_lab.hide()
        lay.addWidget(self.pref_lab)

        row = QHBoxLayout()
        self.pause_btn = _no_focus(QPushButton("Pause"))
        self.pause_btn.clicked.connect(self.toggle_pause)
        row.addWidget(self.pause_btn)
        self.rearm_btn = _no_focus(QPushButton("Re-arm"))
        self.rearm_btn.clicked.connect(self.rearm)
        row.addWidget(self.rearm_btn)
        self.approve_box = _no_focus(QCheckBox("Approve each action"))
        self.approve_box.setChecked(self.approve_each)
        self.approve_box.toggled.connect(self.set_approve_each)
        row.addWidget(self.approve_box)
        self.top_box = _no_focus(QCheckBox("Always on top"))
        self.top_box.toggled.connect(self.set_on_top)
        row.addWidget(self.top_box)
        self.mouse_box = _no_focus(QCheckBox("Pause on mouse move"))
        self.mouse_box.setChecked(True)
        self.mouse_box.toggled.connect(self.set_mouse_takeover)
        row.addWidget(self.mouse_box)
        self.compact_btn = _no_focus(QPushButton("Compact HUD"))
        self.compact_btn.clicked.connect(self.show_compact_hud)
        row.addWidget(self.compact_btn)
        self.settings_btn = _no_focus(QPushButton("Settings"))
        self.settings_btn.clicked.connect(self.open_settings)
        row.addWidget(self.settings_btn)
        self.routing_box = _no_focus(QComboBox())
        self.routing_box.addItems(["bridge", "direct"])
        self.routing_box.setCurrentText(self.routing)
        self.routing_box.currentTextChanged.connect(self.set_routing)
        row.addWidget(self.routing_box)
        self.speed_box = _no_focus(QComboBox())
        self.speed_box.addItems(["deliberate", "balanced", "fast"])
        self.speed_box.setCurrentText(self.speed)
        self.speed_box.currentTextChanged.connect(self.set_speed)
        row.addWidget(self.speed_box)
        row.addStretch()
        lay.addLayout(row)

        self.confirm_panel = QFrame()
        self.confirm_panel.setObjectName("Panel")
        cp = QVBoxLayout(self.confirm_panel)
        self.confirm_lab = QLabel("")
        self.confirm_lab.setWordWrap(True)
        self.confirm_lab.setStyleSheet("font-weight: 700; color: #f5c97a;")
        cp.addWidget(self.confirm_lab)
        cr = QHBoxLayout()
        self.continue_btn = _no_focus(QPushButton("Continue"))
        self.continue_btn.setObjectName("Approve")
        self.continue_btn.clicked.connect(lambda: self.answer_confirm(True))
        self.cancel_confirm_btn = _no_focus(QPushButton("Cancel"))
        self.cancel_confirm_btn.setObjectName("Deny")
        self.cancel_confirm_btn.clicked.connect(lambda: self.answer_confirm(False))
        cr.addWidget(self.continue_btn)
        cr.addWidget(self.cancel_confirm_btn)
        cr.addStretch()
        cp.addLayout(cr)
        self.confirm_panel.hide()
        lay.addWidget(self.confirm_panel)

        prompt_row = QHBoxLayout()
        self.prompt_edit = QLineEdit()
        self.prompt_edit.setPlaceholderText("Ask Grok Bot…  (Ctrl+D)")
        self.prompt_edit.returnPressed.connect(self.submit_prompt)
        self.voice_btn = _no_focus(QPushButton("Mic"))
        self.voice_btn.clicked.connect(self.start_voice)
        self.send_btn = _no_focus(QPushButton("Send"))
        self.send_btn.clicked.connect(self.submit_prompt)
        prompt_row.addWidget(self.prompt_edit, 1)
        prompt_row.addWidget(self.voice_btn)
        prompt_row.addWidget(self.send_btn)
        lay.addLayout(prompt_row)
        self.prompt_reply_lab = QLabel("")
        self.prompt_reply_lab.setObjectName("Dim")
        self.prompt_reply_lab.setWordWrap(True)
        self.prompt_reply_lab.hide()
        lay.addWidget(self.prompt_reply_lab)

        self.usage_panel = QWidget()
        self.usage_panel.setObjectName("UsagePanel")
        usage_lay = QVBoxLayout(self.usage_panel)
        usage_lay.setContentsMargins(0, 0, 0, 0)
        usage_lay.setSpacing(4)
        self.usage_bar = QProgressBar()
        self.usage_bar.setObjectName("UsageBar")
        self.usage_bar.setRange(0, 100)
        self.usage_bar.setTextVisible(False)
        self.usage_bar.setFixedHeight(8)
        usage_lay.addWidget(self.usage_bar)
        usage_row = QHBoxLayout()
        usage_row.setContentsMargins(0, 0, 0, 0)
        self.usage_caption = QLabel()
        self.usage_caption.setObjectName("UsageCaption")
        self.usage_caption.setTextFormat(Qt.TextFormat.PlainText)
        self.usage_hint = QLabel()
        self.usage_hint.setObjectName("UsageHint")
        self.usage_hint.setTextFormat(Qt.TextFormat.PlainText)
        usage_row.addWidget(self.usage_caption, 1)
        usage_row.addWidget(self.usage_hint, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        usage_lay.addLayout(usage_row)
        self.usage_panel.hide()
        lay.addWidget(self.usage_panel)

        self.ask_panel = QFrame()
        self.ask_panel.setObjectName("Panel")
        ap = QVBoxLayout(self.ask_panel)
        self.ask_title = QLabel("Grok Bot wants to:")
        self.ask_title.setStyleSheet("font-weight: 700; color: #f5c97a;")
        ap.addWidget(self.ask_title)
        self.ask_text = QLabel()
        self.ask_text.setWordWrap(True)
        self.ask_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        ap.addWidget(self.ask_text)
        ar = QHBoxLayout()
        self.approve_btn = _no_focus(QPushButton("Approve"))
        self.approve_btn.setObjectName("Approve")
        self.approve_btn.clicked.connect(lambda: self.answer(True))
        self.deny_btn = _no_focus(QPushButton("Deny"))
        self.deny_btn.setObjectName("Deny")
        self.deny_btn.clicked.connect(lambda: self.answer(False))
        ar.addWidget(self.approve_btn)
        ar.addWidget(self.deny_btn)
        ar.addStretch()
        self.queue_lab = QLabel()
        self.queue_lab.setObjectName("Dim")
        ar.addWidget(self.queue_lab)
        ap.addLayout(ar)
        lay.addWidget(self.ask_panel)

        mid = QHBoxLayout()
        self.shot_lab = QLabel("no screenshot yet")
        self.shot_lab.setObjectName("Dim")
        self.shot_lab.setFixedSize(240, 150)
        self.shot_lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.shot_lab.setStyleSheet("border: 1px solid #2c2840; border-radius: 8px;")
        mid.addWidget(self.shot_lab)
        info = QVBoxLayout()
        self.bridge_lab = QLabel()
        self.bridge_lab.setWordWrap(True)
        info.addWidget(self.bridge_lab)
        hint = QLabel(
            "Closing this window turns access off.\n"
            "Compact HUD keeps access on while the full window is hidden.\n"
            "Pause/Break or Esc Esc = KILL from anywhere.\n"
            "Ctrl+Space toggles the HUD (falls back if that chord is taken).\n"
            "F12 stops typing mid-string.\n"
            "Hold the push-to-talk key to speak. Settings chooses Bridge or Direct API.\n"
            "No network listener. A Direct API key is stored with Windows DPAPI."
        )
        hint.setObjectName("Dim")
        info.addWidget(hint)
        info.addStretch()
        mid.addLayout(info)
        lay.addLayout(mid)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(2000)
        self.log_view.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        lay.addWidget(self.log_view, 1)
        self.setCentralWidget(root)

        self._shot_path = ""
        self.hud = hud.build_hud_window(self)
        self.overlay = overlay.build_overlay_window()
        self._annotate_seq = -1
        self._hotkey = hotkey.GlobalHotkey()
        self._prompt_hotkey_ok = False
        self._tray()
        self._clear_stale()
        self._log_line(time.time(), "interface", "open", "window opened; access follows the switches above")
        if self._saved_approve_each_off:
            state.log_event("interface", "setting", prefs.off_banner_text(self._saved_off_at))

        self.beat_timer = QTimer(self)
        self.beat_timer.timeout.connect(self.heartbeat)
        self.beat_timer.start(1000)
        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self.poll)
        self.poll_timer.start(250)
        self.panic_timer = QTimer(self)
        self.panic_timer.timeout.connect(self.check_panic)
        self.panic_timer.start(60)
        self.refresh_state()
        self.refresh_usage()
        self.heartbeat()

    # --- tray ----------------------------------------------------------------

    def _tray(self) -> None:
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        if self._icon.isNull():
            pm = QPixmap(32, 32)
            pm.fill(QColor("#2dd4bf"))
            tray_icon = QIcon(pm)
        else:
            tray_icon = self._icon
        self.tray = QSystemTrayIcon(tray_icon, self)
        self.tray.setToolTip(APP_TITLE)
        menu = QMenu()
        show = QAction("Show Interface", self)
        show.triggered.connect(self.show_full_window)
        menu.addAction(show)
        compact = QAction("Compact HUD", self)
        compact.triggered.connect(self.show_compact_hud)
        menu.addAction(compact)
        self.tray_pause = QAction("Pause", self)
        self.tray_pause.triggered.connect(self.toggle_pause)
        menu.addAction(self.tray_pause)
        kill = QAction("KILL", self)
        kill.triggered.connect(self.kill)
        menu.addAction(kill)
        menu.addSeparator()
        quit_ = QAction("Quit (turns access off)", self)
        quit_.triggered.connect(self.close)
        menu.addAction(quit_)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda *_: self.show_full_window())
        self.tray.show()
        self._tray_menu = menu

    def bring_up(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def show_full_window(self) -> None:
        self.compact = False
        if self.hud is not None:
            self.hud.hide()
        self.bring_up()
        self.refresh_state()

    def show_compact_hud(self) -> None:
        self.compact = True
        self.hide()
        self._place_hud()
        self.hud.show()
        self.hud.raise_()
        self.hud.refresh()
        self.refresh_state()

    def toggle_hud(self) -> None:
        if self.compact:
            self.show_full_window()
        else:
            self.show_compact_hud()

    def snap_hud(self) -> None:
        screen = self._primary_screen_rect()
        geo = self.hud.geometry()
        self.hud.anchor = hud.nearest_anchor(screen, (geo.x(), geo.y(), geo.width(), geo.height()))
        self._place_hud()

    def _primary_screen_rect(self) -> tuple[int, int, int, int]:
        screen = QApplication.primaryScreen()
        if screen is None:
            return 0, 0, 1920, 1080
        geo = screen.geometry()
        return int(geo.x()), int(geo.y()), int(geo.width()), int(geo.height())

    def _place_hud(self) -> None:
        if self.hud is None:
            return
        self.hud.adjustSize()
        size = (max(self.hud.width(), 500), hud.HUD_HEIGHT)
        x, y = hud.hud_position(self._primary_screen_rect(), size, self.hud.anchor)
        self.hud.move(x, y)

    def set_mouse_takeover(self, on: bool) -> None:
        self.mouse_takeover = bool(on)
        if hasattr(self, "mouse_box"):
            self.mouse_box.blockSignals(True)
            self.mouse_box.setChecked(self.mouse_takeover)
            self.mouse_box.blockSignals(False)

    def watching_mouse(self) -> bool:
        executing = (state.home() / "cli.lock").exists()
        return hooks.should_watch_mouse(
            enabled=self.mouse_takeover,
            killed=self.killed,
            paused=self.paused,
            approve_each=self.approve_each,
            executing=executing,
        )

    def set_speed(self, name: str) -> None:
        try:
            self.speed = speed.save(name)
        except speed.SpeedError:
            return
        if hasattr(self, "speed_box"):
            self.speed_box.blockSignals(True)
            self.speed_box.setCurrentText(self.speed)
            self.speed_box.blockSignals(False)

    def answer_confirm(self, continued: bool) -> None:
        if not self.pending_confirm:
            return
        if continued:
            confirm.decide("continued", "continued by the user")
        else:
            confirm.decide("canceled", "canceled by the user")
        self.pending_confirm = None
        self.confirm_panel.hide()
        if self.hud is not None:
            self.hud.refresh()

    def toggle_prompt(self) -> None:
        self.prompt_open = not self.prompt_open
        if self.hud is not None:
            self.hud.set_prompt_open(self.prompt_open)
        if self.prompt_open:
            if self.compact and self.hud is not None:
                self.hud.prompt_edit.setFocus()
            else:
                self.prompt_edit.setFocus()

    def submit_prompt(self) -> None:
        text = ""
        if self.compact and self.hud is not None and self.hud.prompt_open:
            text = self.hud.prompt_edit.text()
        else:
            text = self.prompt_edit.text()
        self.submit_prompt_text(text)

    def submit_prompt_text(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        if self.routing == "direct":
            self._start_direct(text)
        else:
            from .bridge_client import submit_user_prompt

            try:
                self._prompt_rid = submit_user_prompt(text)
            except Exception as exc:
                self.prompt_reply = f"could not send prompt: {exc}"
                self._show_prompt_reply()
                return
            self.prompt_reply = "waiting for Grok Bot…"
            self._show_prompt_reply()
        if self.hud is not None:
            self.hud.prompt_edit.clear()
        self.prompt_edit.clear()
        state.log_event("interface", "prompt", text)

    def set_routing(self, name: str) -> None:
        mode = settings.normalize_routing(name)
        self.routing = mode
        try:
            settings.save_settings(routing=mode)
        except Exception:
            pass
        if hasattr(self, "routing_box"):
            self.routing_box.blockSignals(True)
            self.routing_box.setCurrentText(self.routing)
            self.routing_box.blockSignals(False)
        if self.hud is not None:
            self.hud.refresh()

    def toggle_routing(self) -> None:
        self.set_routing("direct" if self.routing != "direct" else "bridge")

    def open_settings(self) -> None:
        dlg = SettingsDialog(self)
        dlg.exec()
        loaded = settings.load_settings()
        self.set_routing(loaded.get("routing") or "bridge")
        session = hooks.current_hooks()
        if session is not None:
            try:
                session.set_ptt_hotkey(loaded.get("ptt_hotkey") or hotkey.DEFAULT_PTT)
            except Exception:
                pass

    def start_voice(self) -> None:
        self.prompt_reply = "listening…"
        self._show_prompt_reply()

        def worker() -> None:
            try:
                heard = voice.dictate()
                self._voice_text = heard
            except voice.VoiceError as exc:
                self._voice_text = ""
                self.prompt_reply = str(exc)
            except Exception as exc:
                self._voice_text = ""
                self.prompt_reply = f"voice input unavailable: {exc}"

        self._voice_text = None
        threading.Thread(target=worker, name="interface-voice", daemon=True).start()

    def ptt_start(self) -> None:
        if self.killed or self._ptt_busy or self.voice_phase:
            return
        if not self.compact:
            self.show_compact_hud()
        elif self.hud is not None:
            self.hud.show()
            self.hud.raise_()
        try:
            voice.start_recording()
        except Exception as exc:
            self.voice_phase = ""
            self.prompt_reply = f"voice input unavailable: {exc}"
            self._show_prompt_reply()
            return
        self.voice_phase = "listening"
        self.voice_seconds = 0.0
        self.voice_level = 0.0
        self.heard_text = ""
        self.prompt_reply = "LISTENING..."
        self._show_prompt_reply()

    def ptt_stop(self) -> None:
        if self.voice_phase != "listening":
            return
        self.voice_phase = "transcribing"
        self.prompt_reply = "TRANSCRIBING..."
        self._ptt_busy = True
        self._show_prompt_reply()

        def worker() -> None:
            try:
                heard = voice.stop_recording_and_transcribe()
                self._ptt_text = heard
            except voice.VoiceError as exc:
                self._ptt_text = ""
                self.prompt_reply = str(exc)
            except Exception as exc:
                self._ptt_text = ""
                self.prompt_reply = f"voice input unavailable: {exc}"

        self._ptt_text = None
        threading.Thread(target=worker, name="interface-ptt", daemon=True).start()

    def ptt_cancel(self) -> None:
        voice.cancel_recording()
        self.voice_phase = ""
        self._ptt_busy = False
        self._ptt_text = None
        if self.prompt_reply in {"LISTENING...", "TRANSCRIBING..."}:
            self.prompt_reply = ""
        self._show_prompt_reply()

    def _start_direct(self, text: str) -> None:
        self._direct_cancel = False
        self._direct_reply = None
        self._direct_error = ""
        self._direct_status = "Direct API…"
        self.prompt_reply = "Direct API…"
        self._show_prompt_reply()

        def on_status(msg: str) -> None:
            self._direct_status = str(msg or "")

        def worker() -> None:
            try:
                reply = direct_agent.run_prompt(
                    text,
                    should_cancel=lambda: self._direct_cancel or self.killed or self.paused,
                    on_status=on_status,
                )
                self._direct_reply = reply
            except Exception as exc:
                self._direct_error = settings.redact(str(exc))
                self._direct_reply = ""

        threading.Thread(target=worker, name="interface-direct", daemon=True).start()

    def _show_prompt_reply(self) -> None:
        if self.prompt_reply:
            self.prompt_reply_lab.setText(self.prompt_reply)
            self.prompt_reply_lab.show()
        else:
            self.prompt_reply_lab.hide()
        if self.hud is not None:
            self.hud.refresh()

    def pause_from_mouse(self) -> None:
        if self.killed or self.paused or not self.mouse_takeover:
            return
        if self.pending_confirm:
            confirm.decide("canceled", "canceled by mouse takeover")
            self.pending_confirm = None
        self.pause_reason = "mouse"
        self.paused = True
        self._direct_cancel = True
        self.ptt_cancel()
        self.office.paused = True
        self.office.cancel_all("refused: Interface is paused by the user")
        self.current = None
        self._save()
        state.log_event("interface", "paused", "paused by mouse takeover")
        if self.tray:
            self.tray.showMessage(APP_TITLE, "Paused: mouse moved. Resume when you are ready.")

    # --- switches ------------------------------------------------------------

    def _save(self) -> None:
        self.control.killed = self.killed
        self.control.paused = self.paused
        self.control.approve_each = self.approve_each
        self.control.save()
        self.refresh_state()

    def kill(self) -> None:
        self._epoch += 1
        self._pending_off_token = ""
        self.killed = True
        self.pause_reason = ""
        if self.pending_confirm:
            confirm.decide("canceled", "canceled by KILL")
            self.pending_confirm = None
        self.office.killed = True
        # Persist ON so a restart cannot resume unattended mode without Hello.
        self._apply_approve_each(True, persist=True)
        self.office.cancel_all("refused: killed")
        self.current = None
        self._direct_cancel = True
        self.ptt_cancel()
        state.log_event("interface", "killed", "kill switch pressed")
        if self.tray:
            self.tray.showMessage(APP_TITLE, "Killed. Grok Bot has no access until you re-arm.")

    def rearm(self) -> None:
        if self._hello_opt_out:
            self._rearm_now()
            return
        self._start_hello("rearm", "re-arm Interface and allow actions again")

    def _rearm_now(self) -> None:
        self.killed = False
        self.paused = False
        self.pause_reason = ""
        self.office.killed = False
        self.office.paused = False
        self._save()
        state.log_event("interface", "armed", "re-armed by the user")

    def toggle_pause(self) -> None:
        self.paused = not self.paused
        self.office.paused = self.paused
        self.pause_reason = "user" if self.paused else ""
        if self.paused and self.pending_confirm:
            confirm.decide("canceled", "canceled by Pause")
            self.pending_confirm = None
        self._save()
        if self.paused:
            # Drop the waiter now. Otherwise the server sits until the 90s
            # expiry and then writes to a CLI that already closed.
            self.office.cancel_all("refused: Interface is paused by the user")
            self.current = None
            self._direct_cancel = True
            self.ptt_cancel()
        state.log_event("interface", "paused" if self.paused else "resumed", "")

    def set_approve_each(self, on: bool) -> None:
        if on:
            # Turning it on needs no PIN and is saved right away.
            self._pending_off_token = ""
            self._apply_approve_each(True, persist=True)
            return
        if self._hello_opt_out:
            # Session opt-out can turn it off for this window only.
            # Saving "off" still requires a successful Hello prompt.
            self._pending_off_token = ""
            self._apply_approve_each(False, persist=False)
            return
        token = uuid.uuid4().hex
        self._pending_off_token = token
        self._start_hello(f"approve_each:{token}", "turn off approve-each so actions run without a click")

    def _apply_approve_each(self, on: bool, persist: bool = True) -> None:
        self.approve_each = bool(on)
        self.office.approve_each = bool(on)
        if persist:
            written = prefs.save_approve_each(bool(on))
            if written:
                self._saved_approve_each_off = not bool(on)
                self._saved_off_at = time.time() if not on else None
                self._pref_warning = ""
                state.log_event("interface", "setting", f"approve each action {'on' if on else 'off'}")
            elif on:
                # A failed save of ON tries to delete the file. If a verified
                # OFF is still on disk, say so and keep the saved-off flag.
                if not prefs.load_approve_each():
                    self._saved_approve_each_off = True
                    self._pref_warning = "could not clear saved OFF; the next launch will be OFF"
                    state.log_event("interface", "error", self._pref_warning)
                else:
                    self._saved_approve_each_off = False
                    self._saved_off_at = None
                    self._pref_warning = ""
                    state.log_event("interface", "setting", "approve each action on")
            else:
                self._pref_warning = "approve each action off (not saved: the next launch will be ON)"
                state.log_event("interface", "setting", self._pref_warning)
        else:
            state.log_event("interface", "setting", "approve each action off (this session only)")
        self._save()

    def _approve_each_action(self, action: str) -> str:
        """Return the pending-off token from a Hello action, or ''."""
        if action == "approve_each" or action.startswith("approve_each:"):
            return action.split(":", 1)[1] if ":" in action else ""
        return ""

    def _revert_approve_box(self) -> None:
        self.approve_box.blockSignals(True)
        self.approve_box.setChecked(self.approve_each)
        self.approve_box.blockSignals(False)

    def _clear_pending_off(self, action: str) -> None:
        token = self._approve_each_action(action)
        if not token or token == self._pending_off_token:
            self._pending_off_token = ""

    def set_on_top(self, on: bool) -> None:
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, bool(on))
        self.show()

    def refresh_state(self) -> None:
        if self.office.pipe_down:
            text, color = "NO PIPE", "#ff5866"
        elif self.killed:
            text, color = "KILLED", "#ff5866"
        elif self.paused:
            text, color = "PAUSED", "#f5c97a"
        else:
            text, color = "ARMED", "#8fd4a8"
        self.state_lab.setText(text)
        self.state_lab.setStyleSheet(f"color: {color};")
        self.rearm_btn.setVisible(self.killed)
        self.pause_btn.setEnabled(not self.killed)
        self.pause_btn.setText("Resume" if self.paused else "Pause")
        if self.office.pipe_down:
            self.pipe_lab.setText(self.office.pipe_down)
            self.pipe_lab.show()
        else:
            self.pipe_lab.hide()
        if self.paused and self.pause_reason == "mouse":
            self.state_lab.setText("PAUSED · mouse")
        if self.tray:
            self.tray_pause.setText("Resume" if self.paused else "Pause")
            self.tray.setToolTip(f"{APP_TITLE} · {text}")
        if getattr(self, "hud", None) is not None:
            self.hud.refresh()
        self.approve_box.blockSignals(True)
        # Keep the box unticked while Hello is pending so the 250 ms refresh
        # cannot re-tick it and the user can see that off is in progress.
        self.approve_box.setChecked(False if self._pending_off_token else self.approve_each)
        self.approve_box.blockSignals(False)
        if self._pref_warning:
            self.pref_lab.setText(self._pref_warning)
            self.pref_lab.show()
        elif not self.approve_each and self._saved_approve_each_off:
            self.pref_lab.setText(prefs.off_banner_text(self._saved_off_at))
            self.pref_lab.show()
        else:
            self.pref_lab.hide()

    # --- approval ------------------------------------------------------------

    def answer(self, approved: bool) -> None:
        if not self.current or self._hello_nonce:
            return
        nonce = str(self.current.get("nonce") or "")
        kind = str(self.current.get("kind") or "")
        summary = str(self.current.get("summary") or kind)
        self.current = None
        if not approved:
            self.office.decide(nonce, False, "denied by the user")
            self.poll()
            return
        if hello.needs_hello(kind) and not self._hello_opt_out:
            self._hello_nonce = nonce
            self.poll()
            self._start_hello(f"grant:{nonce}", summary)
            return
        self._grant(nonce)
        self.poll()

    def _grant(self, nonce: str) -> None:
        from .approvals import session_block

        why = session_block(self.office)
        if why or self._closing:
            self.office.decide(nonce, False, why or "refused: Interface closed")
            return
        self.office.decide(nonce, True, "approved")

    def _opt_out_hello(self) -> None:
        """One-time, this window only. Not stored in control.json."""
        self._hello_opt_out = True
        self.office.hello_opt_out = True
        self.hello_opt.hide()
        self.hello_lab.setText("Windows Hello is off for this session. Restart Interface to turn it back on.")
        self.hello_lab.show()
        state.log_event("interface", "setting", "Windows Hello opt-out for this session")

    def _show_hello_gap(self, message: str) -> None:
        self.office.hello_note = message
        self.hello_lab.setText(message)
        self.hello_lab.show()
        if not self._hello_opt_out:
            self.hello_opt.show()

    def _start_hello(self, action: str, summary: str) -> None:
        epoch = self._epoch
        hwnd = int(self.winId())
        self.office.hwnd = hwnd

        def worker() -> None:
            try:
                hello.confirm_for_window(hwnd, summary)
                status, message = "ok", ""
            except hello.HelloAPIError as exc:
                status, message = "api", str(exc)
            except hello.HelloUnavailable as exc:
                status, message = "unavailable", str(exc)
            except hello.HelloError as exc:
                status, message = "denied", str(exc)
            self._hello_bus.finished.emit(epoch, status, message, action)

        threading.Thread(target=worker, name="interface-hello", daemon=True).start()

    def _on_hello_finished(self, epoch: int, status: str, message: str, action: str) -> None:
        nonce = action.split(":", 1)[1] if action.startswith("grant:") else ""
        if nonce:
            self._hello_nonce = ""
        if self._closing or epoch != self._epoch:
            if nonce:
                self.office.decide(nonce, False, "refused: Interface changed during Windows Hello")
            return
        if status in ("unavailable", "api"):
            self._show_hello_gap(message)
            state.log_event("interface", "error", message)
            if nonce:
                self.office.decide(nonce, False, f"refused: {message}")
            if self._approve_each_action(action) or action.startswith("approve_each"):
                self._clear_pending_off(action)
                self._revert_approve_box()
            return
        if status != "ok":
            state.log_event("interface", "error", message)
            if nonce:
                self.office.decide(nonce, False, f"refused: {message}")
            if self._approve_each_action(action) or action.startswith("approve_each") or action == "approve_each":
                self._clear_pending_off(action)
                self._revert_approve_box()
            return
        if nonce:
            self._grant(nonce)
            return
        if action == "rearm":
            self._rearm_now()
            return
        if action == "approve_each" or action.startswith("approve_each:"):
            token = self._approve_each_action(action)
            if not token or token != self._pending_off_token:
                self._clear_pending_off(action)
                self._revert_approve_box()
                return
            self._pending_off_token = ""
            self._apply_approve_each(False)

    # --- timers --------------------------------------------------------------

    def heartbeat(self) -> None:
        hwnd = int(self.hud.winId()) if self.compact and self.hud is not None else int(self.winId())
        self.office.hwnd = hwnd
        overlay_hwnd = int(self.overlay.native_hwnd()) if self.overlay is not None and self.overlay.isVisible() else 0
        hud_hwnd = int(self.hud.winId()) if self.hud is not None and self.hud.isVisible() else 0
        rect_hwnd = int(self.winId()) if not self.compact else hwnd
        state.Heartbeat(
            pid=os.getpid(),
            ts=time.time(),
            hwnd=hwnd,
            rect=_hwnd_rect(rect_hwnd),
            hud_hwnd=hud_hwnd,
            overlay_hwnd=overlay_hwnd,
            compact=self.compact,
            pause_reason=self.pause_reason if self.paused else "",
            overlay_in_capture=self._overlay_in_capture,
        ).save()

    def check_panic(self) -> None:
        if _pause_key_down() and not self.killed:
            self.kill()
            return
        session = hooks.current_hooks()
        if session is not None:
            if session.consume_kill() and not self.killed:
                self.kill()
                return
            if session.consume_pause():
                self.pause_from_mouse()
            if session.consume_esc() and self.pending_confirm:
                confirm.decide("canceled", "canceled by Esc")
                self.pending_confirm = None
            event = session.consume_ptt()
            if event == "start":
                self.ptt_start()
            elif event == "stop":
                self.ptt_stop()
            elif event == "cancel":
                self.ptt_cancel()
        if self.voice_phase == "listening":
            self.voice_seconds = voice.recording_seconds()
            self.voice_level = voice.audio_level()
            if self.hud is not None:
                self.hud.refresh()

    def _clear_stale(self) -> None:
        self.office.cancel_all("refused: Interface restarted")

    def _log_line(self, ts: float, kind: str, status: str, detail: str) -> None:
        stamp = time.strftime("%H:%M:%S", time.localtime(ts))
        self.log_view.appendPlainText(f"{stamp}  {status:<8} {kind:<12} {detail}")

    def refresh_usage(self, now: float | None = None) -> None:
        """Show or hide the plan-usage bar from usage.json."""
        rec = usage.load()
        if rec is None:
            self.usage_panel.hide()
            return
        view = usage.present(rec, now)
        self.usage_bar.setValue(view.percent)
        self.usage_bar.setStyleSheet(
            "QProgressBar#UsageBar { background: #0d0b12; border: 1px solid #2c2840;"
            " border-radius: 5px; max-height: 8px; }"
            f"QProgressBar#UsageBar::chunk {{ background: {view.color}; border-radius: 4px; }}"
        )
        self.usage_caption.setText(view.caption)
        self.usage_caption.setStyleSheet(f"color: {view.text_color}; font-size: 12px;")
        self.usage_hint.setText(view.hint)
        self.usage_panel.show()

    def poll(self) -> None:
        # Do not copy killed, paused, or approve_each back from control.json.
        self.refresh_state()
        self.refresh_usage()
        entries, self.log_offset = state.read_log(self.log_offset)
        for e in entries:
            self._log_line(float(e.get("ts") or time.time()), str(e.get("kind")), str(e.get("status")), str(e.get("detail") or ""))
            status = str(e.get("status") or "")
            kind = str(e.get("kind") or "")
            if status in {"asking", "done", "denied", "refused", "error"} and kind not in {"interface", "usage"}:
                if status == "asking":
                    self.active_action = str(e.get("detail") or kind)
                elif status in {"done", "denied", "refused", "error"}:
                    self.active_action = ""
        queue = [
            item for item in self.office.pending()
            if item.get("nonce") != self._hello_nonce
        ]
        if self.current and not any(r["id"] == self.current["id"] for r in queue):
            self.current = None
        if not self.current and queue:
            self.current = queue[0]
            if self.compact:
                self.hud.show()
                self.hud.raise_()
                QApplication.alert(self.hud, 0)
            else:
                if self.isMinimized() or not self.isVisible():
                    self.bring_up()
                QApplication.alert(self, 0)
        if self.current:
            self.ask_panel.show()
            self.ask_text.setText(str(self.current.get("summary") or self.current.get("kind")))
            self.queue_lab.setText(f"{len(queue)} waiting")
        else:
            self.ask_panel.hide()
        shot = state.load_last_shot()
        path = str((shot or {}).get("path") or "")
        if path and path != self._shot_path and os.path.isfile(path):
            pm = QPixmap(path)
            if not pm.isNull():
                self.shot_lab.setPixmap(pm.scaled(self.shot_lab.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
                self._shot_path = path
        try:
            from .bridge_client import pending as bridge_pending

            open_reqs = bridge_pending()
        except Exception:
            open_reqs = []
        if open_reqs:
            kinds = ", ".join(sorted({str(r.get("kind")) for r in open_reqs}))
            self.bridge_lab.setText(f"bridge: {len(open_reqs)} request(s) waiting for Grok Bot ({kinds})")
        else:
            self.bridge_lab.setText("bridge: idle")
        self._poll_overlay()
        self._poll_confirm()
        self._poll_prompt()
        if self.compact and self.hud is not None:
            self.hud.refresh()

    def _poll_overlay(self) -> None:
        try:
            raw = annotate.load_store()
            store = annotate.prune(raw)
            if len(store.get("items") or []) != len(raw.get("items") or []):
                annotate.save_store(store)
        except Exception:
            store = {"seq": 0, "monitor": None, "items": []}
        include = annotate.overlay_capture_requested()
        if include != self._overlay_in_capture:
            self._overlay_in_capture = include
            if self.overlay is not None:
                self.overlay.set_capture_exclusion(not include)
        items = list(store.get("items") or [])
        if self.overlay is None:
            return
        pointer = agent_cursor.load()
        if items or pointer:
            try:
                monitors = []
                virtual = None
                if sys.platform == "win32":
                    from .hands import list_monitors, virtual_screen

                    monitors = list_monitors()
                    virtual = virtual_screen()
                rect = annotate.overlay_rect(
                    monitor=store.get("monitor"),
                    monitors=monitors or None,
                    virtual=virtual,
                    shot=state.load_last_shot(),
                )
            except Exception:
                rect = self._primary_screen_rect()
            self.overlay.cover(*rect)
            self.overlay.set_items(items)
            self.overlay.set_agent_cursor(pointer)
        else:
            self.overlay.set_items([])
            self.overlay.set_agent_cursor(None)
        self._annotate_seq = int(store.get("seq") or 0)

    def _poll_confirm(self) -> None:
        record = confirm.pending()
        self.pending_confirm = record
        if record:
            extra = ""
            if record.get("mode") == "countdown":
                extra = f" ({int(float(record.get('seconds') or 0))}s countdown)"
            self.confirm_lab.setText(str(record.get("message") or "") + extra)
            self.confirm_panel.show()
            if self.compact and self.hud is not None:
                self.hud.show()
        else:
            self.confirm_panel.hide()

    def _poll_prompt(self) -> None:
        heard = getattr(self, "_voice_text", None)
        if heard:
            self._voice_text = None
            if self.compact and self.hud is not None and self.hud.prompt_open:
                self.hud.prompt_edit.setText(heard)
            else:
                self.prompt_edit.setText(heard)
            self.prompt_reply = ""
            self._show_prompt_reply()
        elif heard == "":
            self._voice_text = None
            self._show_prompt_reply()
        ptt = getattr(self, "_ptt_text", None)
        if ptt:
            self._ptt_text = None
            self._ptt_busy = False
            self.voice_phase = ""
            self.heard_text = ptt
            self._heard_until = time.time() + 2.5
            self.prompt_reply = ptt
            self._show_prompt_reply()
            self.submit_prompt_text(ptt)
        elif ptt == "":
            self._ptt_text = None
            self._ptt_busy = False
            self.voice_phase = ""
            self._show_prompt_reply()
        if self.heard_text and time.time() >= self._heard_until:
            self.heard_text = ""
        status = getattr(self, "_direct_status", "")
        if status and self._direct_reply is None and not self._direct_error:
            if self.prompt_reply != status:
                self.prompt_reply = status
                self._show_prompt_reply()
        if self._direct_reply is not None:
            reply = self._direct_reply
            err = self._direct_error
            self._direct_reply = None
            self._direct_error = ""
            self._direct_status = ""
            snippet = (err or reply or "Done.")
            if len(snippet) > 180:
                snippet = snippet[:179] + "…"
            self.prompt_reply = snippet
            self._show_prompt_reply()
            if reply and not err:
                try:
                    annotate.apply(
                        annotate.validate("label", {"x": 40, "y": 80, "text": snippet[:80], "ttl": 4, "screen": True})
                    )
                except Exception:
                    pass
        if self._prompt_rid:
            from .bridge_client import read_reply

            reply = read_reply(self._prompt_rid)
            if reply is not None:
                snippet = reply if len(reply) <= 180 else reply[:179] + "…"
                self.prompt_reply = snippet or "Grok Bot replied."
                self._prompt_rid = ""
                self._show_prompt_reply()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._closing = True
        self._epoch += 1
        for t in (self.beat_timer, self.poll_timer, self.panic_timer):
            t.stop()
        self._direct_cancel = True
        voice.cancel_recording()
        self.office.cancel_all("refused: Interface closed")
        if self._pipe is not None:
            self._pipe.stop()
        try:
            self._hotkey.unregister()
        except Exception:
            pass
        if self._prompt_hotkey_ok:
            try:
                import ctypes

                ctypes.windll.user32.UnregisterHotKey(int(self.winId()), hotkey.PROMPT_HOTKEY_ID)
            except Exception:
                pass
        if self.pending_confirm:
            confirm.decide("canceled", "refused: Interface closed")
        hooks.stop_hooks()
        if self.hud is not None:
            self.hud.hide()
            self.hud.close()
        if self.overlay is not None:
            self.overlay.hide()
            self.overlay.close()
        try:
            annotate.apply({"op": "clear"})
        except Exception:
            pass
        state.clear_heartbeat()
        state.log_event("interface", "closed", "window closed; access is off")
        if self.tray:
            self.tray.hide()
        super().closeEvent(event)
        QApplication.quit()


class SettingsDialog(QDialog):
    """Routing, push-to-talk, Whisper model, and Direct API connection."""

    def __init__(self, host) -> None:
        super().__init__(host)
        self.host = host
        self.setWindowTitle("Interface Settings")
        self.setMinimumWidth(460)
        loaded = settings.public_settings()
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.routing = QComboBox()
        self.routing.addItems(["bridge", "direct"])
        self.routing.setCurrentText(str(loaded.get("routing") or "bridge"))
        form.addRow("Prompt routing", self.routing)
        self.ptt = QLineEdit(str(loaded.get("ptt_hotkey") or hotkey.DEFAULT_PTT))
        form.addRow("Push-to-talk", self.ptt)
        self.whisper = QComboBox()
        self.whisper.addItems(list(voice.WHISPER_MODELS))
        self.whisper.setCurrentText(str(loaded.get("whisper_model") or voice.DEFAULT_WHISPER_MODEL))
        form.addRow("Whisper model", self.whisper)
        self.base_url = QLineEdit(str(loaded.get("direct_base_url") or settings.DEFAULT_BASE_URL))
        form.addRow("Direct API URL", self.base_url)
        self.model = QLineEdit(str(loaded.get("direct_model") or settings.DEFAULT_MODEL))
        form.addRow("Direct API model", self.model)
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key.setPlaceholderText("saved" if loaded.get("has_api_key") else "API key (optional for local Ollama)")
        form.addRow("Direct API key", self.api_key)
        self.screenshot = QCheckBox("Send a screenshot with Direct API prompts")
        self.screenshot.setChecked(bool(loaded.get("direct_screenshot", True)))
        form.addRow("", self.screenshot)
        lay.addLayout(form)
        self.status = QLabel("")
        self.status.setObjectName("Dim")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        row = QHBoxLayout()
        test_btn = _no_focus(QPushButton("Test Connection"))
        test_btn.clicked.connect(self.test_connection)
        save_btn = _no_focus(QPushButton("Save"))
        save_btn.clicked.connect(self.save)
        close_btn = _no_focus(QPushButton("Close"))
        close_btn.clicked.connect(self.reject)
        row.addWidget(test_btn)
        row.addStretch()
        row.addWidget(save_btn)
        row.addWidget(close_btn)
        lay.addLayout(row)

    def _apply_fields(self) -> None:
        settings.save_settings(
            routing=self.routing.currentText(),
            ptt_hotkey=self.ptt.text(),
            whisper_model=self.whisper.currentText(),
            direct_base_url=self.base_url.text(),
            direct_model=self.model.text(),
            direct_screenshot=self.screenshot.isChecked(),
        )
        typed = self.api_key.text().strip()
        if typed:
            settings.save_api_key(typed)
            self.api_key.clear()
            self.api_key.setPlaceholderText("saved")

    def save(self) -> None:
        try:
            self._apply_fields()
        except Exception as exc:
            self.status.setText(str(exc))
            return
        self.status.setText("Saved.")
        self.accept()

    def test_connection(self) -> None:
        try:
            self._apply_fields()
        except Exception as exc:
            self.status.setText(str(exc))
            return
        self.status.setText("Testing…")

        def worker() -> None:
            try:
                msg = direct_agent.test_connection(
                    base_url=self.base_url.text(),
                    model=self.model.text(),
                )
                self._test_result = msg
            except Exception as exc:
                self._test_result = settings.redact(str(exc))

        self._test_result = None
        threading.Thread(target=worker, name="interface-direct-test", daemon=True).start()

        def poll() -> None:
            result = getattr(self, "_test_result", None)
            if result is None:
                QTimer.singleShot(100, poll)
                return
            self.status.setText(str(result))

        QTimer.singleShot(100, poll)


# Handles kept alive so the named mutexes stay held until this process exits.
_INSTANCE_HANDLES: list = []


def claim_single_instance() -> bool:
    """True when this process may open the window.

    On Windows, an Interface that is already open returns False and tells the user.
    Other platforms have no single-instance mutex.
    """
    if not sys.platform.startswith("win"):
        return True
    import ctypes

    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        pass
    status, handles = acquire_single_instance(windows_mutex)
    if status != "ok":
        if status == "running":
            text = "Interface is already open."
        else:
            text = "Interface could not take its single-instance lock and will not start."
        ctypes.windll.user32.MessageBoxW(None, text, APP_TITLE, 0x40)
        return False
    _INSTANCE_HANDLES.extend(handles)
    return True


def main() -> int:
    if not claim_single_instance():
        return 0
    try:
        state.home()
    except state.StateError as exc:
        if sys.platform.startswith("win"):
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, str(exc), APP_TITLE, 0x10)
        return 1
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(STYLE)
    app.setFont(QFont("Segoe UI", 10))
    icon = load_app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)
    install_injected_input_filter(app)
    win = InterfaceWindow()
    win.show()
    try:
        label = win._hotkey.register(int(win.winId()))
        state.log_event("interface", "info", f"HUD hotkey {label}")
    except hotkey.HotkeyError as exc:
        state.log_event("interface", "error", str(exc))
    if sys.platform.startswith("win"):
        try:
            import ctypes

            mods, vk, _label = hotkey.parse_hotkey(hotkey.PROMPT_HOTKEY)
            if ctypes.windll.user32.RegisterHotKey(int(win.winId()), hotkey.PROMPT_HOTKEY_ID, mods | hotkey.MOD_NOREPEAT, vk):
                win._prompt_hotkey_ok = True
                state.log_event("interface", "info", "prompt hotkey ctrl+d")
        except Exception as exc:
            state.log_event("interface", "error", f"prompt hotkey: {exc}")
    ptt = settings.load_settings().get("ptt_hotkey") or hotkey.DEFAULT_PTT
    hooked = hooks.install_hooks(watch_mouse=win.watching_mouse, ptt_hotkey=ptt)
    if hooked is False:
        state.log_event(
            "interface",
            "warning",
            "low-level keyboard/mouse hooks did not start; Esc-Esc, mouse takeover, and push-to-talk are inactive",
        )
    else:
        state.log_event("interface", "info", f"push-to-talk {ptt}")
    install_hotkey_filter(app, win)
    return app.exec()
