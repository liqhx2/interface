"""Per-monitor DPI awareness and physical monitor rectangles.

Screenshot pixels and click points have to be the same physical pixels.
On a 125% or 150% display, or on a monitor whose origin is negative, a
process that is only system-DPI aware captures one space and clicks in
another. Per-monitor v2 (with older fallbacks) makes GetMonitorInfo,
StretchBlt, and SetCursorPos agree.

The saved image is still the usual long-edge cap (1280, so a 16:10 panel
is 1280x800). Mapping multiplies that image onto the physical rectangle
that was captured, including a negative origin.
"""
from __future__ import annotations

import sys
from typing import Any, Callable

# DPI_AWARENESS_CONTEXT sentinels. They are not real pointers.
_PER_MONITOR_V2 = -4
_PER_MONITOR = -3
# PROCESS_PER_MONITOR_DPI_AWARE for SetProcessDpiAwareness.
_SHCORE_PER_MONITOR = 2

_cached: list[str | None] = []


def _context_handle(value: int):
    import ctypes

    bits = ctypes.sizeof(ctypes.c_void_p) * 8
    return ctypes.c_void_p(int(value) & ((1 << bits) - 1))


def choose_dpi_awareness(
    set_context: Callable[[int], bool] | None,
    set_shcore: Callable[[int], int] | None,
    set_system: Callable[[], bool] | None,
) -> str | None:
    """Try per-monitor v2, then older per-monitor modes, then system aware.

    ``set_context`` receives -4 and then -3 and returns a BOOL.
    ``set_shcore`` receives level 2 and returns an HRESULT (0 is success).
    ``set_system`` is SetProcessDPIAware. A missing callable, a false
    return, or an exception tries the next option. The first success wins,
    so a later fallback cannot downgrade a mode that already stuck.
    """
    if set_context is not None:
        for label, value in (("per_monitor_v2", _PER_MONITOR_V2), ("per_monitor", _PER_MONITOR)):
            try:
                if set_context(value):
                    return label
            except Exception:
                break
    if set_shcore is not None:
        try:
            hr = set_shcore(_SHCORE_PER_MONITOR)
        except Exception:
            hr = None
        # bool is a subclass of int and False == 0, so reject bools.
        if isinstance(hr, int) and not isinstance(hr, bool) and hr == 0:
            return "per_monitor_shcore"
    if set_system is not None:
        try:
            if set_system():
                return "system"
        except Exception:
            pass
    return None


def _enable_per_monitor_dpi() -> str | None:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32

    def set_context(value: int) -> bool:
        fn = user32.SetProcessDpiAwarenessContext
        fn.argtypes = [ctypes.c_void_p]
        fn.restype = wintypes.BOOL
        return bool(fn(_context_handle(value)))

    def set_shcore(level: int) -> int:
        shcore = ctypes.windll.shcore
        fn = shcore.SetProcessDpiAwareness
        fn.argtypes = [ctypes.c_int]
        fn.restype = ctypes.c_long
        return int(fn(int(level)))

    def set_system() -> bool:
        fn = user32.SetProcessDPIAware
        fn.argtypes = []
        fn.restype = wintypes.BOOL
        return bool(fn())

    return choose_dpi_awareness(set_context, set_shcore, set_system)


def set_process_dpi_aware() -> str | None:
    """Make this process per-monitor DPI aware. No-op off Windows.

    Returns the mode that was set (``per_monitor_v2`` and so on), or None
    when the platform is not Windows or awareness was already chosen.
    Call it before Qt, before a screen capture, and before SetCursorPos.
    """
    if sys.platform != "win32":
        return None
    if _cached:
        return _cached[0]
    try:
        mode = _enable_per_monitor_dpi()
    except Exception:
        mode = None
    _cached.append(mode)
    return mode


def _usable(monitors: list[dict]) -> list[dict]:
    usable = []
    for raw in monitors:
        try:
            left, top = int(raw["left"]), int(raw["top"])
            width, height = int(raw["width"]), int(raw["height"])
        except (KeyError, TypeError, ValueError):
            continue
        if width <= 0 or height <= 0:
            continue
        usable.append(
            {
                "left": left,
                "top": top,
                "width": width,
                "height": height,
                "primary": bool(raw.get("primary")),
                "dpi": int(raw.get("dpi") or 0),
                "device": str(raw.get("device") or ""),
            }
        )
    return usable


def order_monitors(monitors: list[dict]) -> list[dict]:
    """Left to right, then top to bottom. Index 1 is the leftmost.

    A primary monitor wins when two panels share an origin (mirroring).
    Degenerate rectangles are dropped.
    """
    usable = _usable(monitors)
    usable.sort(key=lambda m: (m["left"], m["top"], 0 if m["primary"] else 1, m["device"]))
    for index, monitor in enumerate(usable, start=1):
        monitor["index"] = index
    return usable


def virtual_bounds(monitors: list[dict]) -> tuple[int, int, int, int]:
    """Union of monitor rectangles as (left, top, width, height).

    The origin is negative when a monitor sits left of or above the primary.
    Width and height cover that union, including gaps between panels.
    """
    usable = _usable(monitors)
    if not usable:
        raise ValueError("no monitors")
    left = min(m["left"] for m in usable)
    top = min(m["top"] for m in usable)
    right = max(m["left"] + m["width"] for m in usable)
    bottom = max(m["top"] + m["height"] for m in usable)
    return left, top, right - left, bottom - top


def describe_monitors(monitors: list[dict]) -> str:
    ordered = order_monitors(monitors)
    if not ordered:
        return "no monitors"
    parts = []
    for monitor in ordered:
        flags = []
        if monitor["primary"]:
            flags.append("primary")
        if monitor["dpi"]:
            flags.append(f"{monitor['dpi'] * 100 // 96}%")
        extra = f", {', '.join(flags)}" if flags else ""
        parts.append(
            f"{monitor['index']}: {monitor['width']}x{monitor['height']} "
            f"at ({monitor['left']},{monitor['top']}){extra}"
        )
    return "; ".join(parts)


def select_monitor(monitors: list[dict], which: Any) -> dict:
    """Pick one ordered monitor. ``which`` is 1-based or ``primary``."""
    ordered = order_monitors(monitors)
    shown = describe_monitors(ordered)
    if not ordered:
        raise ValueError("no monitors")
    if isinstance(which, str) and which.strip().lower() in {"primary", "main"}:
        for monitor in ordered:
            if monitor["primary"]:
                return monitor
        raise ValueError(f"no primary monitor ({shown})")
    if isinstance(which, bool) or which is None:
        raise ValueError("--monitor must be 'primary' or a number from 1")
    try:
        index = int(which)
    except (TypeError, ValueError):
        raise ValueError("--monitor must be 'primary' or a number from 1") from None
    if index < 1 or index > len(ordered):
        raise ValueError(f"--monitor {index} is not on this PC ({shown})")
    return ordered[index - 1]


def monitor_rect(monitor: dict) -> tuple[int, int, int, int]:
    """(left, top, width, height) in physical pixels."""
    return int(monitor["left"]), int(monitor["top"]), int(monitor["width"]), int(monitor["height"])
