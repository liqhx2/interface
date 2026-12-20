"""Global HUD hotkey: parse, fallbacks, and Windows RegisterHotKey.

Default is Ctrl+Space. If that combination is already taken, Interface tries
the fallbacks in order and logs which one stuck. ``INTERFACE_HUD_HOTKEY``
overrides the preferred chord (for example ``ctrl+shift+space``).
"""
from __future__ import annotations

import os
import sys
from typing import Callable

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
HOTKEY_ID = 0x1FCE
PROMPT_HOTKEY_ID = 0x1FCF
PROMPT_HOTKEY = "ctrl+d"

DEFAULT_HOTKEY = "ctrl+space"
FALLBACK_HOTKEYS = ("ctrl+shift+space", "ctrl+alt+space", "ctrl+alt+i")

_VK = {
    "space": 0x20,
    "esc": 0x1B,
    "escape": 0x1B,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "right-alt": 0xA5,
    "ralt": 0xA5,
    "rightalt": 0xA5,
    "right-ctrl": 0xA3,
    "rctrl": 0xA3,
    "rightctrl": 0xA3,
    "right-shift": 0xA1,
    "rshift": 0xA1,
}
_PTT_SINGLE = {
    "right-alt": (0xA5, "right-alt"),
    "ralt": (0xA5, "right-alt"),
    "rightalt": (0xA5, "right-alt"),
    "right-ctrl": (0xA3, "right-ctrl"),
    "rctrl": (0xA3, "right-ctrl"),
    "rightctrl": (0xA3, "right-ctrl"),
    "right-shift": (0xA1, "right-shift"),
    "rshift": (0xA1, "right-shift"),
}
DEFAULT_PTT = "right-alt"
for _i, _ch in enumerate("abcdefghijklmnopqrstuvwxyz"):
    _VK[_ch] = 0x41 + _i
for _i in range(1, 13):
    _VK[f"f{_i}"] = 0x70 + _i - 1


class HotkeyError(ValueError):
    pass


def parse_hotkey(text: str) -> tuple[int, int, str]:
    """Return (modifiers, vk, normalized label)."""
    raw = str(text or "").strip().lower().replace(" ", "")
    if not raw:
        raise HotkeyError("hotkey is empty")
    parts = [p for p in raw.replace("-", "+").split("+") if p]
    if len(parts) < 2:
        raise HotkeyError("hotkey needs a modifier and a key, e.g. ctrl+space")
    mods = 0
    key = ""
    for part in parts:
        if part in {"ctrl", "control", "ctl"}:
            mods |= MOD_CONTROL
        elif part in {"shift"}:
            mods |= MOD_SHIFT
        elif part in {"alt", "menu"}:
            mods |= MOD_ALT
        elif part in {"win", "windows", "super"}:
            mods |= MOD_WIN
        elif key:
            raise HotkeyError("hotkey can name only one key")
        else:
            key = part
    if not mods:
        raise HotkeyError("hotkey needs a modifier")
    if key not in _VK:
        raise HotkeyError(f"unknown hotkey key {key!r}")
    label = []
    if mods & MOD_CONTROL:
        label.append("ctrl")
    if mods & MOD_SHIFT:
        label.append("shift")
    if mods & MOD_ALT:
        label.append("alt")
    if mods & MOD_WIN:
        label.append("win")
    label.append(key)
    return mods, _VK[key], "+".join(label)


def parse_ptt_hotkey(text: str) -> tuple[int, int, str]:
    """Return (modifiers, vk, label) for a push-to-talk key or chord.

    Single keys such as ``right-alt`` are allowed. Chords reuse ``parse_hotkey``.
    """
    raw = str(text or "").strip().lower().replace(" ", "")
    if not raw:
        raise HotkeyError("push-to-talk hotkey is empty")
    compact = raw.replace("-", "").replace("+", "")
    if raw in _PTT_SINGLE:
        vk, label = _PTT_SINGLE[raw]
        return 0, vk, label
    if compact in {k.replace("-", "") for k in _PTT_SINGLE}:
        for key, (vk, label) in _PTT_SINGLE.items():
            if key.replace("-", "") == compact:
                return 0, vk, label
    return parse_hotkey(raw)


def preferred_ptt(override: str | None = None) -> str:
    text = (override if override is not None else os.environ.get("INTERFACE_PTT_HOTKEY", "")).strip()
    if text:
        try:
            return parse_ptt_hotkey(text)[2]
        except HotkeyError:
            return DEFAULT_PTT
    return DEFAULT_PTT


def preferred_hotkey(override: str | None = None) -> str:
    text = (override if override is not None else os.environ.get("INTERFACE_HUD_HOTKEY", "")).strip()
    return text or DEFAULT_HOTKEY


def hotkey_candidates(preferred: str | None = None) -> list[str]:
    first = preferred_hotkey(preferred)
    out: list[str] = []
    for item in (first, *FALLBACK_HOTKEYS, DEFAULT_HOTKEY):
        try:
            _mods, _vk, label = parse_hotkey(item)
        except HotkeyError:
            continue
        if label not in out:
            out.append(label)
    return out


class GlobalHotkey:
    """RegisterHotKey on a native HWND. No-op off Windows."""

    def __init__(self) -> None:
        self.hwnd = 0
        self.label = ""
        self.registered = False

    def register(self, hwnd: int, preferred: str | None = None) -> str:
        self.unregister()
        self.hwnd = int(hwnd or 0)
        if sys.platform != "win32" or not self.hwnd:
            self.label = hotkey_candidates(preferred)[0]
            return self.label
        import ctypes

        user32 = ctypes.windll.user32
        last_error = ""
        for label in hotkey_candidates(preferred):
            mods, vk, norm = parse_hotkey(label)
            if user32.RegisterHotKey(self.hwnd, HOTKEY_ID, mods | MOD_NOREPEAT, vk):
                self.label = norm
                self.registered = True
                return norm
            last_error = label
        self.label = ""
        raise HotkeyError(f"could not register a HUD hotkey (last tried {last_error})")

    def unregister(self) -> None:
        if sys.platform == "win32" and self.registered and self.hwnd:
            import ctypes

            ctypes.windll.user32.UnregisterHotKey(self.hwnd, HOTKEY_ID)
        self.registered = False

    def matches(self, message: int, wparam: int) -> bool:
        try:
            mid = int(message)
            wp = int(wparam)
        except Exception:
            return False
        return mid == WM_HOTKEY and wp == HOTKEY_ID


def register_with_fallback(
    hwnd: int,
    preferred: str | None = None,
    *,
    register: Callable[[int, int, int], bool] | None = None,
) -> tuple[str, list[str]]:
    """Try candidates until one registers. ``register`` is injectable for tests.

    Returns (chosen label, tried labels). Raises HotkeyError if none work.
    """
    tried: list[str] = []
    last = ""
    for label in hotkey_candidates(preferred):
        mods, vk, norm = parse_hotkey(label)
        tried.append(norm)
        last = norm
        if register is None:
            if sys.platform != "win32":
                return norm, tried
            import ctypes

            ok = bool(ctypes.windll.user32.RegisterHotKey(int(hwnd), HOTKEY_ID, mods | MOD_NOREPEAT, vk))
        else:
            ok = bool(register(int(hwnd), mods, vk))
        if ok:
            return norm, tried
    raise HotkeyError(f"could not register a HUD hotkey (last tried {last})")
