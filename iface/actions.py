"""Validate and run one Interface action with the desktop primitives in iface/hands.py.

Validation is pure Python and runs anywhere. Running an action needs Windows,
because capture and input come straight from iface/hands.py (GDI StretchBlt,
SetCursorPos, mouse_event, keybd_event, SendInput, the clipboard paste).
"""
from __future__ import annotations

import shutil
import sys
import time
from pathlib import Path
from typing import Any, Callable

from . import state

INPUT_KINDS = {"click", "move", "drag", "scroll", "type", "paste", "key", "focus"}
READ_KINDS = {"screenshot", "windows"}
GATED_KINDS = INPUT_KINDS | READ_KINDS
BUTTONS = ("left", "right", "middle")
TYPE_CAP = 2000  # same cap as hands.py
MIN_SHOT_EDGE = 64
MAX_SHOT_EDGE = 8192


class ActionError(ValueError):
    pass


def _int(value: Any, name: str) -> int:
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        raise ActionError(f"{name} must be a number") from None


def validate(kind: str, args: dict) -> dict:
    """Return a cleaned copy of args, or raise ActionError. No side effects."""
    kind = (kind or "").strip().lower()
    a = dict(args or {})
    if kind not in GATED_KINDS:
        raise ActionError(f"unknown action {kind!r}")
    if kind in ("click", "move", "drag"):
        a["x"], a["y"] = _int(a.get("x"), "x"), _int(a.get("y"), "y")
    if kind == "drag":
        a["x2"], a["y2"] = _int(a.get("x2"), "x2"), _int(a.get("y2"), "y2")
    if kind == "click":
        button = str(a.get("button") or "left").lower()
        if button not in BUTTONS:
            raise ActionError(f"button must be one of {', '.join(BUTTONS)}")
        a["button"] = button
        a["clicks"] = 2 if a.get("double") else max(1, min(3, _int(a.get("clicks", 1), "clicks")))
        a.pop("double", None)
    if kind == "scroll":
        dy = _int(a.get("dy", -3), "dy")
        a["dy"] = max(-10, min(10, dy))
        if (a.get("x") is None) != (a.get("y") is None):
            raise ActionError("scroll needs both x and y, or neither")
        if a.get("x") is not None:
            a["x"], a["y"] = _int(a["x"], "x"), _int(a["y"], "y")
    if kind in ("type", "paste"):
        text = a.get("text")
        if not isinstance(text, str) or text == "":
            raise ActionError(f"{kind} needs text")
        if len(text) > TYPE_CAP:
            raise ActionError(f"{kind} text is over {TYPE_CAP} characters")
        a["text"] = text
    if kind == "key":
        from .hands import parse_keys  # pure helper

        try:
            keys = parse_keys(str(a.get("keys") or ""))
        except ValueError as e:
            raise ActionError(str(e)) from None
        a["keys"] = "+".join(keys)
    if kind == "focus":
        title = str(a.get("title") or "").strip()
        if not title:
            raise ActionError("focus needs a window title")
        a["title"] = title
    if kind == "screenshot":
        mw = a.get("max_width")
        sc = a.get("scale")
        if mw not in (None, 0, ""):
            mw = _int(mw, "max_width")
            if not (MIN_SHOT_EDGE <= mw <= MAX_SHOT_EDGE):
                raise ActionError(f"--max-width must be {MIN_SHOT_EDGE}..{MAX_SHOT_EDGE}")
            a["max_width"] = mw
        else:
            a.pop("max_width", None)
        if sc not in (None, 0, ""):
            try:
                sc = float(sc)
            except (TypeError, ValueError):
                raise ActionError("--scale must be a number") from None
            if not (0.05 <= sc <= 4.0):
                raise ActionError("--scale must be 0.05..4")
            a["scale"] = sc
        else:
            a.pop("scale", None)
        window = str(a.get("window") or "").strip()
        if "window" in a:
            a["window"] = window
        monitor = a.get("monitor")
        if monitor not in (None, "", 0):
            a["monitor"] = parse_monitor(monitor)
        else:
            a.pop("monitor", None)
        if a.get("window") and a.get("monitor"):
            raise ActionError("use either --window or --monitor, not both")
        a["include_overlay"] = bool(a.get("include_overlay"))
    a["screen"] = bool(a.get("screen"))
    space = a.get("space")
    if space not in (None, ""):
        if a["screen"]:
            raise ActionError("use either --screen or --space, not both")
        a["space"] = list(parse_space(space))
    else:
        a.pop("space", None)
    return a


def parse_monitor(monitor: Any) -> int | str:
    """'primary' or a 1-based index. 1 is the leftmost monitor."""
    if isinstance(monitor, bool) or monitor is None:
        raise ActionError("--monitor must be 'primary' or a number from 1")
    if isinstance(monitor, int):
        number = monitor
    else:
        text = str(monitor).strip().lower()
        if text in {"primary", "main"}:
            return "primary"
        if not text.isdigit():
            raise ActionError("--monitor must be 'primary' or a number from 1")
        number = int(text)
    if not 1 <= number <= 32:
        raise ActionError("--monitor must be from 1 to 32")
    return number


def parse_space(space: Any) -> tuple[int, int]:
    """'1024x576' (or [1024, 576]) -> (1024, 576)."""
    if isinstance(space, (list, tuple)) and len(space) == 2:
        w, h = space
    else:
        text = str(space).strip().lower().replace("\u00d7", "x").replace("*", "x")
        parts = text.split("x")
        if len(parts) != 2:
            raise ActionError("--space must look like WIDTHxHEIGHT, e.g. 1024x576")
        w, h = parts
    w, h = _int(w, "space width"), _int(h, "space height")
    if not (1 <= w <= 20000 and 1 <= h <= 20000):
        raise ActionError("--space width and height must be 1..20000")
    return w, h


def shot_size(vw: int, vh: int, *, max_width: int | None = None, scale: float | None = None) -> tuple[int, int]:
    """Output image size for a capture of vw x vh physical pixels.

    default      long edge capped at MAX_EDGE (1280), like hands_on
    max_width N  width is exactly min(N, vw); height keeps the aspect ratio
    scale F      F times the default size (0.8 turns 1280x720 into 1024x576)
    Never larger than the physical capture. Both given: the smaller result wins.
    """
    from .hands import MAX_EDGE

    vw, vh = max(1, int(vw)), max(1, int(vh))
    base = min(1.0, MAX_EDGE / float(max(vw, vh)))
    factors = []
    if max_width:
        factors.append(min(int(max_width), vw) / float(vw))
    if scale:
        factors.append(base * float(scale))
    f = min(factors) if factors else base
    f = min(f, 1.0)
    if max_width and f == min(int(max_width), vw) / float(vw):
        iw = min(int(max_width), vw)
    else:
        iw = int(round(vw * f))
    ih = int(round(vh * f))
    return max(1, min(iw, vw)), max(1, min(ih, vh))


def summarize(kind: str, a: dict) -> str:
    """One readable line for the log and the approval panel."""
    space = "screen" if a.get("screen") else (f"{a['space'][0]}x{a['space'][1]}" if a.get("space") else "image")
    if kind == "click":
        what = {1: "click", 2: "double-click", 3: "triple-click"}.get(a.get("clicks", 1), "click")
        prefix = "" if a.get("button") == "left" else f"{a.get('button')} "
        return f"{prefix}{what} at {space} ({a['x']},{a['y']})"
    if kind == "move":
        return f"move pointer to {space} ({a['x']},{a['y']})"
    if kind == "drag":
        return f"drag {space} ({a['x']},{a['y']}) -> ({a['x2']},{a['y2']})"
    if kind == "scroll":
        where = f" at {space} ({a['x']},{a['y']})" if a.get("x") is not None else " at the pointer"
        return f"scroll {a['dy']} notches{where}"
    if kind == "type":
        return f"type {len(a['text'])} chars: {state.clip_text(a['text'], 120)!r}"
    if kind == "paste":
        return f"paste {len(a['text'])} chars: {state.clip_text(a['text'], 120)!r}"
    if kind == "key":
        return f"key {a['keys']}"
    if kind == "focus":
        return f"focus window matching {a['title']!r}"
    if kind == "screenshot":
        if a.get("monitor"):
            target = f"monitor {a['monitor']}"
        elif a.get("window"):
            target = f"window {a['window']!r}"
        else:
            target = "whole desktop"
        size = ""
        if a.get("max_width"):
            size += f", max width {a['max_width']}"
        if a.get("scale"):
            size += f", scale {a['scale']:g}"
        if a.get("include_overlay"):
            size += ", with overlay"
        return f"screenshot of {target}{size}"
    if kind == "windows":
        return "list open window titles"
    return kind


ASPECT_TOLERANCE = 0.03


def to_screen(
    x: float, y: float, *, screen: bool, shot: dict | None, space: Any = None
) -> tuple[int, int]:
    """Coordinates -> physical screen pixels.

    screen=True     x,y are already physical screen pixels
    space=(W, H)    x,y are pixels of the last screenshot shown at W x H (e.g. a viewer that
                    downscaled it); they are rescaled to the saved image's iw x ih first
    otherwise       x,y are pixels of the saved last screenshot (iw x ih, as in last_shot.json)
    """
    if screen:
        return int(x), int(y)
    if not shot:
        raise ActionError("no screenshot yet: run `screenshot` first, or pass --screen for raw screen pixels")
    from .hands import image_to_screen

    iw, ih = int(shot["iw"]), int(shot["ih"])
    if space:
        sw, sh = parse_space(space)
        if abs((sw / sh) / (iw / ih) - 1.0) > ASPECT_TOLERANCE:
            raise ActionError(
                f"--space {sw}x{sh} does not have the aspect ratio of the last screenshot ({iw}x{ih})"
            )
        if not (0 <= x < sw and 0 <= y < sh):
            raise ActionError(f"({x:g},{y:g}) is outside the {sw}x{sh} space")
        fx, fy = float(x) * iw / sw, float(y) * ih / sh
    else:
        ix, iy = int(x), int(y)
        if not (0 <= ix < iw and 0 <= iy < ih):
            raise ActionError(f"({ix},{iy}) is outside the last screenshot ({iw}x{ih})")
        fx, fy = ix, iy
    return image_to_screen(fx, fy, vx=shot["vx"], vy=shot["vy"], vw=shot["vw"], vh=shot["vh"], iw=iw, ih=ih)


def points_of(kind: str, a: dict, shot: dict | None) -> list[tuple[int, int]]:
    pts: list[tuple[int, int]] = []
    sp = a.get("space")
    if kind in ("click", "move", "drag") or (kind == "scroll" and a.get("x") is not None):
        pts.append(to_screen(a["x"], a["y"], screen=a["screen"], shot=shot, space=sp))
    if kind == "drag":
        pts.append(to_screen(a["x2"], a["y2"], screen=a["screen"], shot=shot, space=sp))
    return pts


def _is_interface_hwnd(hwnd: int, beat: state.Heartbeat) -> bool:
    """True when hwnd is Interface, a root it owns, or any window in its process.

    The click-through annotation overlay belongs to the Interface process but
    must not count as a hit: mouse events pass through it to the real window.
    """
    hwnd = int(hwnd or 0)
    if not hwnd:
        return False
    overlay = int(getattr(beat, "overlay_hwnd", 0) or 0)
    if overlay and hwnd == overlay:
        return False
    if beat.hwnd and hwnd == int(beat.hwnd):
        return True
    from . import hands as H

    root = int(H.root_hwnd(hwnd) or 0) or hwnd
    iface = int(H.root_hwnd(int(beat.hwnd)) or 0) if beat.hwnd else 0
    if iface and (root == iface or hwnd == iface):
        return True
    if beat.hwnd and root == int(beat.hwnd):
        return True
    if overlay and (root == overlay or hwnd == overlay):
        return False
    if beat.pid and int(H.window_process_id(root) or H.window_process_id(hwnd) or 0) == int(beat.pid):
        return True
    return False


def _hwnd_is_credential(hwnd: int) -> bool:
    from . import hands as H

    hwnd = int(hwnd or 0)
    if not hwnd:
        return False
    if H.is_credential_ui(hwnd):
        return True
    root = int(H.root_hwnd(hwnd) or 0)
    return bool(root and root != hwnd and H.is_credential_ui(root))


def _hits_interface(x: int, y: int, beat: state.Heartbeat) -> bool:
    """True when the window under (x, y) is Interface, or the hit-test fails.

    Uses WindowFromPoint and GetAncestor(GA_ROOT). Refuses if that root is
    Interface's HWND or belongs to Interface's process. Any exception or a
    missing hit fails closed (True).
    """
    try:
        from . import hands as H

        root = int(H.window_root_at_point(int(x), int(y)) or 0)
        if not root:
            return True
        return _is_interface_hwnd(root, beat)
    except Exception:
        return True


def _hits_credential(x: int, y: int) -> bool:
    """True when the window under (x, y) is a Hello / credential prompt.

    Raises InspectError when the window cannot be inspected (N4).
    """
    from . import hands as H

    try:
        root = int(H.window_root_at_point(int(x), int(y)) or 0)
        if not root:
            raise H.InspectError("no window at point")
        return _hwnd_is_credential(root)
    except H.InspectError:
        raise
    except Exception as exc:
        raise H.InspectError(str(exc) or "could not inspect the window") from exc


def _point_blocked(x: int, y: int, beat: state.Heartbeat) -> str | None:
    from . import hands as H

    if _hits_interface(x, y, beat):
        return "refused: that point is on the Interface window"
    try:
        if _hits_credential(x, y):
            return "refused: that point is on the Windows Hello prompt"
    except H.InspectError:
        return "refused: could not inspect the window"
    return None


def _focus_blocked(kind: str, foreground: int, beat: state.Heartbeat) -> str | None:
    if kind not in ("type", "paste", "key", "scroll"):
        return None
    hwnd = int(foreground or 0)
    if not hwnd:
        time.sleep(0.05)
        hwnd = int(foreground_hwnd() or 0)
    if not hwnd:
        return "refused: no foreground window"
    from . import hands as H

    try:
        if _is_interface_hwnd(hwnd, beat):
            return "refused: the Interface window has keyboard focus"
        if _hwnd_is_credential(hwnd):
            return "refused: the Windows Hello prompt has keyboard focus"
        return None
    except H.InspectError:
        return "refused: could not inspect the window"
    except Exception:
        return "refused: could not inspect the window"


def _cursor_point() -> tuple[int, int]:
    from . import hands as H

    return H.cursor_pos()


def _recheck_point(x: int, y: int) -> None:
    """Hit-test again immediately before a button-down or a drag release."""
    try:
        beat = state.Heartbeat.load()
        reason = _point_blocked(int(x), int(y), beat)
    except ActionError:
        raise
    except Exception:
        reason = "refused: that point is on the Interface window"
    if reason:
        raise ActionError(reason)


def _recheck_focus(kind: str) -> None:
    """Re-run the keyboard guard before each character, chord, or paste."""
    try:
        beat = state.Heartbeat.load()
        reason = _focus_blocked(kind, foreground_hwnd(), beat)
    except ActionError:
        raise
    except Exception:
        reason = "refused: no foreground window"
    if reason:
        raise ActionError(reason)


def guard_self(kind: str, points: list[tuple[int, int]], beat: state.Heartbeat, foreground: int) -> None:
    """The assistant may never operate the Interface window or a Hello prompt."""
    pts = list(points)
    if kind == "scroll" and not pts:
        try:
            pts = [_cursor_point()]
        except Exception as exc:
            raise ActionError("refused: that point is on the Interface window") from exc
    for x, y in pts:
        reason = _point_blocked(x, y, beat)
        if reason:
            raise ActionError(reason)
    reason = _focus_blocked(kind, foreground, beat)
    if reason:
        raise ActionError(reason)


def shot_meta(
    shot: Any,
    *,
    path: str,
    window: str,
    max_width: int | None = None,
    scale: float | None = None,
    monitor: int | None = None,
) -> dict:
    """last_shot.json: the saved image is iw x ih; click/drag image coords are in that space.

    vx, vy, vw, vh are the physical rectangle that was captured. The origin
    is negative when that rectangle starts left of or above the primary.
    """
    meta = {
        "path": path,
        "vx": shot.vx, "vy": shot.vy, "vw": shot.vw, "vh": shot.vh,
        "iw": shot.iw, "ih": shot.ih,
        "space": f"{shot.iw}x{shot.ih}",
        "max_width": max_width or None,
        "scale": scale or None,
        "window": window,
        "ts": time.time(),
    }
    if monitor:
        meta["monitor"] = int(monitor)
    return meta


# --- Windows execution -------------------------------------------------------


def _need_windows() -> None:
    if sys.platform != "win32":
        raise ActionError("this action needs Windows")


def _wait_overlay_capture(include: bool, timeout: float = 1.2) -> None:
    """Ask the GUI to include or exclude the overlay from the next capture."""
    from .annotate import request_overlay_capture

    request_overlay_capture(include)
    deadline = time.time() + max(0.2, float(timeout))
    while time.time() < deadline:
        beat = state.Heartbeat.load()
        if bool(beat.overlay_in_capture) == bool(include):
            return
        time.sleep(0.05)
    # Capture anyway: exclusion is best-effort on older Windows.


def set_dpi_aware() -> str | None:
    """Per-monitor v2, with fallbacks, so capture and input share physical pixels."""
    from .dpi import set_process_dpi_aware

    return set_process_dpi_aware()


def foreground_hwnd() -> int:
    try:
        from .hands import foreground_hwnd as fg

        return int(fg() or 0)
    except Exception:
        return 0


def _find_window(title: str) -> tuple[int, str]:
    from .hands import list_top_windows

    want = title.casefold()
    wins = [(h, t) for h, t in list_top_windows() if not t.casefold().startswith("interface")]
    for hwnd, t in wins:
        if t.casefold() == want:
            return hwnd, t
    hits = [(h, t) for h, t in wins if want in t.casefold()]
    if not hits:
        raise ActionError(f"no open window matches {title!r}")
    return hits[0]


def run(
    kind: str,
    a: dict,
    *,
    should_cancel: Callable[[], bool],
    out: str = "",
    screen_points: list | None = None,
) -> dict:
    """Do the action. Returns a JSON-able result dict."""
    _need_windows()
    from . import hands as H

    if kind == "windows":
        return {"windows": [{"hwnd": h, "title": t} for h, t in H.list_top_windows() if not t.casefold().startswith("interface")]}

    if kind == "screenshot":
        region = None
        title = ""
        hwnd = 0
        monitor_index = None
        if a.get("window"):
            hwnd, title = _find_window(str(a["window"]))
            region = H.window_rect(hwnd)
        elif a.get("monitor"):
            from .dpi import monitor_rect, select_monitor

            try:
                chosen = select_monitor(H.list_monitors(), a["monitor"])
            except ValueError as exc:
                raise ActionError(str(exc)) from None
            region = monitor_rect(chosen)
            monitor_index = int(chosen["index"])
        mw, sc = a.get("max_width"), a.get("scale")
        size_for = (lambda vw, vh: shot_size(vw, vh, max_width=mw, scale=sc)) if (mw or sc) else None
        include_overlay = bool(a.get("include_overlay"))
        if include_overlay:
            _wait_overlay_capture(True)
        try:
            shot = H.capture_screen(region, mark_cursor=not a.get("no_cursor"), size_for=size_for)
        finally:
            if include_overlay:
                _wait_overlay_capture(False)
        src_path = Path(shot.attachment["path"])
        dest = Path(out) if out else state.home() / "shots" / f"shot-{time.strftime('%Y%m%d-%H%M%S')}.png"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src_path), str(dest))
        meta = shot_meta(
            shot, path=str(dest), window=title, max_width=mw, scale=sc, monitor=monitor_index,
        )
        state.save_last_shot(meta)
        result: dict[str, Any] = dict(meta)
        if a.get("controls") and hwnd:
            try:
                controls = H.read_controls(hwnd)
                result["controls"] = H.format_controls(controls, shot).splitlines()
            except Exception as e:
                result["controls_error"] = str(e)
        return result

    if kind == "focus":
        hwnd, title = _find_window(a["title"])
        try:
            H.focus_window(hwnd)
        except H.FocusError as exc:
            actual = exc.foreground or H.foreground_title()
            raise ActionError(f"could not focus {title!r}; foreground is {actual!r}") from exc
        return {"focused": title, "hwnd": hwnd, "foreground": H.foreground_title()}

    shot = state.load_last_shot()
    if kind in ("click", "move", "drag", "scroll"):
        from . import cursor as agent_cursor
        from . import speed as pace

        timing = pace.timing()
        if screen_points is not None:
            pts = [tuple(point) for point in screen_points]
        else:
            pts = points_of(kind, a, shot)

        def _glide(x: int, y: int, mark: str) -> None:
            try:
                start = H.cursor_pos()
            except Exception:
                start = (x, y)
            path = pace.glide_points(start, (x, y), int(timing["move_steps"]))
            pause = float(timing["move_pause"])
            for px, py in path:
                if should_cancel():
                    return
                H._set_cursor(px, py)
                agent_cursor.show(px, py, mark)
                if pause:
                    time.sleep(pause)

        if kind == "click":
            sx, sy = pts[0]
            _glide(sx, sy, "click")
            time.sleep(float(timing["click_pause"]))
            H._click_button(a["button"], a["clicks"], before_down=lambda: _recheck_point(sx, sy))
            agent_cursor.show(sx, sy, "click")
            return {"done": summarize(kind, a), "screen": [sx, sy]}
        if kind == "move":
            _glide(*pts[0], "move")
            return {"done": summarize(kind, a), "screen": list(pts[0])}
        if kind == "scroll":
            if pts:
                _glide(*pts[0], "scroll")
                time.sleep(float(timing["scroll_pause"]))
                _recheck_point(*pts[0])
            else:
                _recheck_point(*H.cursor_pos())
            H._mouse_event(H._WHEEL, a["dy"] * 120)
            return {"done": summarize(kind, a)}
        (sx, sy), (sx2, sy2) = pts
        _glide(sx, sy, "drag")
        time.sleep(float(timing["click_pause"]))
        _recheck_point(sx, sy)
        H._mouse_event(H._LEFTDOWN)
        released = False
        try:
            steps = max(8, int(((sx2 - sx) ** 2 + (sy2 - sy) ** 2) ** 0.5 / 12))
            for i in range(1, steps + 1):
                if should_cancel():
                    return {"done": "drag cancelled by the kill switch"}
                t = i / steps
                nx, ny = int(sx + (sx2 - sx) * t), int(sy + (sy2 - sy) * t)
                H._set_cursor(nx, ny)
                agent_cursor.show(nx, ny, "drag")
                time.sleep(float(timing["drag_pause"]))
            _recheck_point(sx2, sy2)
        except ActionError:
            # Do not drop on the blocked point: go back to the start, then release.
            try:
                H._set_cursor(sx, sy)
            finally:
                H._mouse_event(H._LEFTUP)
                released = True
            raise
        finally:
            if not released:
                H._mouse_event(H._LEFTUP)
        return {"done": summarize(kind, a), "screen": [[sx, sy], [sx2, sy2]]}

    if kind == "type":
        from . import speed as pace

        delay = float(pace.timing()["type_delay"])
        return {"done": H._type_text(a["text"], should_cancel, before_key=lambda: _recheck_focus("type"), delay=delay)}
    if kind == "paste":
        return {"done": H.paste_text(a["text"], before_key=lambda: _recheck_focus("paste"))}
    if kind == "key":
        return {"done": H._press_chord(a["keys"], before_key=lambda: _recheck_focus("key"))}
    raise ActionError(f"unknown action {kind!r}")
