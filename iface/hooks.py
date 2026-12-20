"""Global Esc-Esc kill and human mouse-takeover detection.

The detectors are plain Python so tests can feed them events without a
keyboard, a mouse, or Windows. On Windows the GUI installs WH_KEYBOARD_LL
and WH_MOUSE_LL hooks that call those detectors. Single Esc presses are
never swallowed. Injected Interface input is ignored via the existing
``dwExtraInfo`` marker (and the LL injected flags).
"""
from __future__ import annotations

import sys
import time
from typing import Callable

from .hands import is_injected_extra

VK_ESCAPE = 0x1B
ESC_DOUBLE_SECONDS = 0.50  # 400-600 ms window; 500 ms sits in the middle
MOUSE_MOVE_THRESHOLD = 5  # ignore 1-2 px desk vibration
WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_MOUSEMOVE = 0x0200
LLKHF_INJECTED = 0x00000010
LLMHF_INJECTED = 0x00000001
HC_ACTION = 0


class DoubleEscDetector:
    """True on the second physical Esc down inside ``window_s``.

    Key-repeat (Esc held) does not count as a second tap. Injected Esc is
    ignored so ``interface-cli key esc`` cannot kill the session.
    """

    def __init__(self, window_s: float = ESC_DOUBLE_SECONDS) -> None:
        self.window_s = float(window_s)
        self._last_down = 0.0
        self._held = False

    def reset(self) -> None:
        self._last_down = 0.0
        self._held = False

    def on_esc(self, now: float, down: bool, *, injected: bool = False) -> bool:
        if injected:
            return False
        if not down:
            self._held = False
            return False
        if self._held:
            return False
        self._held = True
        previous = self._last_down
        self._last_down = float(now)
        if previous and (float(now) - previous) <= self.window_s:
            self._last_down = 0.0
            self._held = False
            return True
        return False


class MouseTakeoverDetector:
    """True when a real pointer moves farther than ``threshold`` pixels.

    Injected events (Interface ``dwExtraInfo`` or the LL injected flag)
    update the origin and never pause, so the agent does not fight itself.
    """

    def __init__(self, threshold: int = MOUSE_MOVE_THRESHOLD) -> None:
        self.threshold = max(1, int(threshold))
        self.origin: tuple[int, int] | None = None

    def reset(self, x: int | None = None, y: int | None = None) -> None:
        if x is None or y is None:
            self.origin = None
        else:
            self.origin = (int(x), int(y))

    def on_move(
        self,
        x: int,
        y: int,
        *,
        injected: bool = False,
        extra: int = 0,
    ) -> bool:
        point = (int(x), int(y))
        if injected or is_injected_extra(extra):
            self.origin = point
            return False
        if self.origin is None:
            self.origin = point
            return False
        dx = point[0] - self.origin[0]
        dy = point[1] - self.origin[1]
        limit = self.threshold * self.threshold
        return (dx * dx + dy * dy) >= limit


def should_watch_mouse(
    *,
    enabled: bool,
    killed: bool,
    paused: bool,
    approve_each: bool,
    executing: bool,
) -> bool:
    """Watch physical mouse motion while unattended-armed or an action runs."""
    if not enabled or killed or paused:
        return False
    if executing:
        return True
    return not approve_each


def agent_executing(lock_exists: bool) -> bool:
    return bool(lock_exists)


# --- Windows hooks -----------------------------------------------------------

_HOOKS = None


class HookSession:
    """Low-level keyboard and mouse hooks. No-op off Windows."""

    def __init__(
        self,
        *,
        on_double_esc: Callable[[], None] | None = None,
        on_mouse_takeover: Callable[[], None] | None = None,
        watch_mouse: Callable[[], bool] | None = None,
    ) -> None:
        self.on_double_esc = on_double_esc
        self.on_mouse_takeover = on_mouse_takeover
        self.watch_mouse = watch_mouse or (lambda: False)
        self.esc = DoubleEscDetector()
        self.mouse = MouseTakeoverDetector()
        self._kb = None
        self._ms = None
        self._kb_proc = None
        self._ms_proc = None
        self.pending_kill = False
        self.pending_pause = False
        self.pending_esc = False

    def start(self) -> bool:
        if sys.platform != "win32":
            return False
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        class KBDLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [
                ("vkCode", wintypes.DWORD),
                ("scanCode", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t),
            ]

        class MSLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [
                ("pt", wintypes.POINT),
                ("mouseData", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t),
            ]

        CMPFUNC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

        def keyboard(ncode, wparam, lparam):
            try:
                if int(ncode) == HC_ACTION:
                    info = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    injected = bool(int(info.flags) & LLKHF_INJECTED) or is_injected_extra(int(info.dwExtraInfo or 0))
                    msg = int(wparam)
                    if int(info.vkCode) == VK_ESCAPE:
                        down = msg in (WM_KEYDOWN, WM_SYSKEYDOWN)
                        up = msg in (WM_KEYUP, WM_SYSKEYUP)
                        if down or up:
                            if down and not injected:
                                self.pending_esc = True
                            if self.esc.on_esc(time.monotonic(), down, injected=injected):
                                self.pending_kill = True
                                if self.on_double_esc:
                                    self.on_double_esc()
            except Exception:
                pass
            return user32.CallNextHookEx(self._kb, ncode, wparam, lparam)

        def mouse(ncode, wparam, lparam):
            try:
                if int(ncode) == HC_ACTION and int(wparam) == WM_MOUSEMOVE:
                    info = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                    injected = bool(int(info.flags) & LLMHF_INJECTED) or is_injected_extra(int(info.dwExtraInfo or 0))
                    watching = False
                    try:
                        watching = bool(self.watch_mouse())
                    except Exception:
                        watching = False
                    if not watching:
                        self.mouse.reset(int(info.pt.x), int(info.pt.y))
                    elif self.mouse.on_move(
                        int(info.pt.x),
                        int(info.pt.y),
                        injected=injected,
                        extra=int(info.dwExtraInfo or 0),
                    ):
                        self.pending_pause = True
                        if self.on_mouse_takeover:
                            self.on_mouse_takeover()
            except Exception:
                pass
            return user32.CallNextHookEx(self._ms, ncode, wparam, lparam)

        self._kb_proc = CMPFUNC(keyboard)
        self._ms_proc = CMPFUNC(mouse)
        module = kernel32.GetModuleHandleW(None)
        user32.SetWindowsHookExW.restype = wintypes.HHOOK
        self._kb = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._kb_proc, module, 0)
        self._ms = user32.SetWindowsHookExW(WH_MOUSE_LL, self._ms_proc, module, 0)
        return bool(self._kb) and bool(self._ms)

    def consume_kill(self) -> bool:
        pending = self.pending_kill
        self.pending_kill = False
        return pending

    def consume_esc(self) -> bool:
        pending = self.pending_esc
        self.pending_esc = False
        return pending

    def consume_pause(self) -> bool:
        pending = self.pending_pause
        self.pending_pause = False
        if pending:
            self.mouse.reset()
        return pending

    def stop(self) -> None:
        if sys.platform != "win32":
            return
        import ctypes

        user32 = ctypes.windll.user32
        if self._kb:
            user32.UnhookWindowsHookEx(self._kb)
            self._kb = None
        if self._ms:
            user32.UnhookWindowsHookEx(self._ms)
            self._ms = None
        self._kb_proc = None
        self._ms_proc = None


def install_hooks(**kwargs) -> HookSession:
    """Install once. Safe to call on Linux: start() returns False."""
    global _HOOKS
    if _HOOKS is not None:
        return _HOOKS
    session = HookSession(**kwargs)
    session.start()
    _HOOKS = session
    return session


def current_hooks() -> HookSession | None:
    return _HOOKS


def stop_hooks() -> None:
    global _HOOKS
    if _HOOKS is not None:
        _HOOKS.stop()
        _HOOKS = None
