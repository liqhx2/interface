"""Global Esc-Esc kill, mouse-takeover, and push-to-talk detection.

The detectors are plain Python so tests can feed them events without a
keyboard, a mouse, or Windows. On Windows the GUI installs WH_KEYBOARD_LL
and WH_MOUSE_LL hooks that call those detectors. Single Esc presses are
never swallowed. Injected Interface input is ignored via the existing
``dwExtraInfo`` marker (and the LL injected flags). Push-to-talk observes
the configured key; chord triggers may swallow the final key so it is not
typed, but Esc and ordinary typing stay untouched.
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
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LMENU = 0xA4
VK_RMENU = 0xA5
_CTRL_VKS = {VK_CONTROL, VK_LCONTROL, VK_RCONTROL}
_SHIFT_VKS = {VK_SHIFT, VK_LSHIFT, VK_RSHIFT}
_ALT_VKS = {VK_MENU, VK_LMENU, VK_RMENU}
_WIN_VKS = {VK_LWIN, VK_RWIN}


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


class PushToTalkDetector:
    """Hold-to-talk state machine: idle -> listening -> idle on release.

    ``start`` fires once on the matching key-down. ``stop`` fires on key-up.
    Key-repeat is ignored. Injected keys never start a session. Esc while
    listening returns ``cancel`` and does not swallow the Esc.
    """

    def __init__(self, spec: str = "right-alt") -> None:
        from .hotkey import parse_ptt_hotkey

        self.set_hotkey(spec)
        self.listening = False
        self._held = False
        self.ctrl = False
        self.shift = False
        self.alt = False
        self.win = False

    def set_hotkey(self, spec: str) -> None:
        from .hotkey import parse_ptt_hotkey

        mods, vk, label = parse_ptt_hotkey(spec)
        self.mods = int(mods)
        self.vk = int(vk)
        self.label = label
        self.chord = bool(mods)

    def reset(self) -> None:
        self.listening = False
        self._held = False

    def _mod_event(self, vk: int, down: bool) -> None:
        if vk in _CTRL_VKS:
            self.ctrl = bool(down)
        elif vk in _SHIFT_VKS:
            self.shift = bool(down)
        elif vk in _ALT_VKS:
            self.alt = bool(down)
        elif vk in _WIN_VKS:
            self.win = bool(down)

    def _mods_match(self) -> bool:
        from .hotkey import MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN

        if (self.mods & MOD_CONTROL) and not self.ctrl:
            return False
        if (self.mods & MOD_SHIFT) and not self.shift:
            return False
        if (self.mods & MOD_ALT) and not self.alt:
            return False
        if (self.mods & MOD_WIN) and not self.win:
            return False
        return True

    def swallows(self, vk: int) -> bool:
        """True when a chord trigger key should not reach the focused app."""
        return bool(self.chord and int(vk) == self.vk and (self.listening or self._mods_match()))

    def on_key(self, vk: int, down: bool, *, injected: bool = False) -> str | None:
        code = int(vk)
        self._mod_event(code, down)
        if injected:
            return None
        if code == VK_ESCAPE and down and self.listening:
            self.reset()
            return "cancel"
        if code != self.vk:
            if self.listening and self.chord and not self._mods_match() and not down:
                self.reset()
                return "stop"
            return None
        if down:
            if self._held:
                return None
            if self.chord and not self._mods_match():
                return None
            self._held = True
            if self.listening:
                return None
            self.listening = True
            return "start"
        self._held = False
        if self.listening:
            self.listening = False
            return "stop"
        return None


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


def bind_hook_apis(user32, kernel32, hook_proc_type) -> None:
    """Declare 64-bit-safe prototypes for the low-level hook APIs.

    ctypes defaults ``restype`` to 32-bit ``c_int``. On Win64 that truncates
    ``HMODULE`` / ``HHOOK`` and ``SetWindowsHookExW`` then fails with a null
    handle. ``CallNextHookEx`` also needs pointer-sized ``WPARAM`` / ``LPARAM``.
    """
    import ctypes
    from ctypes import wintypes

    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    user32.SetWindowsHookExW.argtypes = [
        ctypes.c_int,
        hook_proc_type,
        wintypes.HINSTANCE,
        wintypes.DWORD,
    ]
    user32.SetWindowsHookExW.restype = wintypes.HHOOK
    user32.CallNextHookEx.argtypes = [
        wintypes.HHOOK,
        ctypes.c_int,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.CallNextHookEx.restype = ctypes.c_ssize_t
    user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
    user32.UnhookWindowsHookEx.restype = wintypes.BOOL


def hook_module_handle(kernel32):
    """Return the process ``HMODULE``, or 0 if the handle cannot be read."""
    try:
        module = kernel32.GetModuleHandleW(None)
    except Exception:
        return 0
    if module is None:
        return 0
    try:
        value = int(module)
    except Exception:
        return 0
    return value if value else 0


class HookSession:
    """Low-level keyboard and mouse hooks. No-op off Windows."""

    def __init__(
        self,
        *,
        on_double_esc: Callable[[], None] | None = None,
        on_mouse_takeover: Callable[[], None] | None = None,
        watch_mouse: Callable[[], bool] | None = None,
        on_ptt: Callable[[str], None] | None = None,
        ptt_hotkey: str = "right-alt",
    ) -> None:
        self.on_double_esc = on_double_esc
        self.on_mouse_takeover = on_mouse_takeover
        self.watch_mouse = watch_mouse or (lambda: False)
        self.on_ptt = on_ptt
        self.esc = DoubleEscDetector()
        self.mouse = MouseTakeoverDetector()
        self.ptt = PushToTalkDetector(ptt_hotkey)
        self._kb = None
        self._ms = None
        self._kb_proc = None
        self._ms_proc = None
        self.pending_kill = False
        self.pending_pause = False
        self.pending_esc = False
        self.pending_ptt = ""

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
        bind_hook_apis(user32, kernel32, CMPFUNC)

        def keyboard(ncode, wparam, lparam):
            try:
                if int(ncode) == HC_ACTION:
                    info = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    injected = bool(int(info.flags) & LLKHF_INJECTED) or is_injected_extra(int(info.dwExtraInfo or 0))
                    msg = int(wparam)
                    down = msg in (WM_KEYDOWN, WM_SYSKEYDOWN)
                    up = msg in (WM_KEYUP, WM_SYSKEYUP)
                    vk = int(info.vkCode)
                    if vk == VK_ESCAPE:
                        if down or up:
                            if down and not injected:
                                self.pending_esc = True
                            if self.esc.on_esc(time.monotonic(), down, injected=injected):
                                self.pending_kill = True
                                if self.on_double_esc:
                                    self.on_double_esc()
                    if down or up:
                        event = self.ptt.on_key(vk, down, injected=injected)
                        if event:
                            self.pending_ptt = event
                            if self.on_ptt:
                                self.on_ptt(event)
                        if down and not injected and self.ptt.swallows(vk):
                            return 1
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
        module = hook_module_handle(kernel32)
        self._kb = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._kb_proc, module, 0)
        self._ms = user32.SetWindowsHookExW(WH_MOUSE_LL, self._ms_proc, module, 0)
        if not self._kb or not self._ms:
            self.stop()
            return False
        return True

    def consume_kill(self) -> bool:
        pending = self.pending_kill
        self.pending_kill = False
        return pending

    def consume_esc(self) -> bool:
        pending = self.pending_esc
        self.pending_esc = False
        return pending

    def consume_ptt(self) -> str:
        pending = self.pending_ptt
        self.pending_ptt = ""
        return pending

    def set_ptt_hotkey(self, spec: str) -> None:
        self.ptt.set_hotkey(spec)
        self.ptt.reset()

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
        kernel32 = ctypes.windll.kernel32
        proc_type = type(self._kb_proc) if self._kb_proc is not None else ctypes.c_void_p
        bind_hook_apis(user32, kernel32, proc_type)
        if self._kb:
            user32.UnhookWindowsHookEx(self._kb)
            self._kb = None
        if self._ms:
            user32.UnhookWindowsHookEx(self._ms)
            self._ms = None
        self._kb_proc = None
        self._ms_proc = None


def install_hooks(**kwargs):
    """Install once. Returns the session, or False if Windows hooks did not start.

    Safe to call on Linux: ``start()`` returns False.
    """
    global _HOOKS
    if _HOOKS is not None:
        return _HOOKS
    session = HookSession(**kwargs)
    started = session.start()
    _HOOKS = session
    if not started:
        return False
    return session


def current_hooks() -> HookSession | None:
    return _HOOKS


def stop_hooks() -> None:
    global _HOOKS
    if _HOOKS is not None:
        _HOOKS.stop()
        _HOOKS = None
