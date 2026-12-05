"""Block until a window or on-screen text matches.

Matching is case-insensitive. ``--exact`` compares the whole string, and
``--regex`` searches with ``re.IGNORECASE``. Text comes from UI Automation
names and values, not from OCR. The caller supplies the window list so tests
never touch a real desktop.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any, Callable

TITLE_LIMIT = 300
TEXT_LIMIT = 2000
TIMEOUT_LIMIT = 86400.0
INTERVAL_LIMIT = 60.0


class WaitError(ValueError):
    """The wait request itself is invalid."""


class WaitTimeout(Exception):
    def __init__(self, elapsed: float) -> None:
        super().__init__("timeout")
        self.elapsed = elapsed


class WaitStopped(Exception):
    def __init__(self, reason: str, elapsed: float) -> None:
        super().__init__(reason)
        self.reason = reason
        self.elapsed = elapsed


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    title: str


@dataclass(frozen=True)
class Desktop:
    windows: list[WindowInfo]
    foreground: WindowInfo | None = None


Matcher = Callable[[str], bool]
TextSource = Callable[[int], list[str]]
SnapshotFn = Callable[[], Desktop]
StopFn = Callable[[], str | None]


@dataclass(frozen=True)
class WaitSpec:
    window: str | None = None
    gone: str | None = None
    focused: str | None = None
    text: str | None = None
    in_window: str | None = None
    regex: bool = False
    exact: bool = False

    @property
    def matched_name(self) -> str:
        parts: list[str] = []
        if self.window:
            parts.append("window")
        elif self.gone:
            parts.append("gone")
        elif self.focused:
            parts.append("focused")
        if self.text:
            parts.append("text")
        return "+".join(parts)


def _clean(value: str | None, limit: int, name: str) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) > limit:
        raise WaitError(f"{name} is over {limit} characters")
    return text


def build_spec(
    *,
    window: str | None = None,
    gone: str | None = None,
    focused: str | None = None,
    text: str | None = None,
    in_window: str | None = None,
    regex: bool = False,
    exact: bool = False,
    timeout: float = 30,
    interval: float = 0.25,
) -> tuple[WaitSpec, float, float]:
    """Validate a wait request. Returns the spec, timeout, and interval."""
    spec = WaitSpec(
        window=_clean(window, TITLE_LIMIT, "--window"),
        gone=_clean(gone, TITLE_LIMIT, "--gone"),
        focused=_clean(focused, TITLE_LIMIT, "--focused"),
        text=_clean(text, TEXT_LIMIT, "--text"),
        in_window=_clean(in_window, TITLE_LIMIT, "--in"),
        regex=bool(regex),
        exact=bool(exact),
    )
    if spec.regex and spec.exact:
        raise WaitError("use either --regex or --exact")
    title_flags = [name for name, value in (("window", spec.window), ("gone", spec.gone), ("focused", spec.focused)) if value]
    if len(title_flags) > 1:
        raise WaitError("use only one of --window, --gone, or --focused")
    if not (spec.window or spec.gone or spec.focused or spec.text):
        raise WaitError("wait needs --window, --gone, --focused, or --text")
    if spec.gone and spec.text:
        raise WaitError("--gone cannot be combined with --text")
    if spec.in_window and not spec.text:
        raise WaitError("--in needs --text")
    if spec.in_window and (spec.window or spec.focused):
        raise WaitError("use --in with --text, or --window/--focused with --text, not both")
    try:
        timeout = float(timeout)
        interval = float(interval)
    except (TypeError, ValueError):
        raise WaitError("--timeout and --interval must be numbers") from None
    if timeout < 0 or timeout > TIMEOUT_LIMIT:
        raise WaitError(f"--timeout must be 0..{int(TIMEOUT_LIMIT)}")
    if not (0 < interval <= INTERVAL_LIMIT):
        raise WaitError(f"--interval must be above 0 and at most {int(INTERVAL_LIMIT)}")
    for label, pattern in (
        ("--window", spec.window),
        ("--gone", spec.gone),
        ("--focused", spec.focused),
        ("--text", spec.text),
        ("--in", spec.in_window),
    ):
        if pattern:
            compile_matcher(pattern, regex=spec.regex, exact=spec.exact, label=label)
    return spec, timeout, interval


def compile_matcher(pattern: str, *, regex: bool, exact: bool, label: str = "pattern") -> Matcher:
    """Case-insensitive substring, whole string, or regular expression."""
    if regex:
        try:
            compiled = re.compile(pattern, re.IGNORECASE)
        except re.error as exc:
            raise WaitError(f"{label} is not a valid regex: {exc}") from None
        return lambda text: bool(compiled.search(text or ""))
    folded = pattern.casefold()
    if exact:
        return lambda text: (text or "").casefold() == folded
    return lambda text: folded in (text or "").casefold()


def _matcher(pattern: str | None, spec: WaitSpec) -> Matcher | None:
    if not pattern:
        return None
    return compile_matcher(pattern, regex=spec.regex, exact=spec.exact)


def _window_json(window: WindowInfo | None) -> dict[str, Any] | None:
    if window is None:
        return None
    return {"hwnd": int(window.hwnd), "title": window.title}


def _first(windows: list[WindowInfo], matcher: Matcher) -> WindowInfo | None:
    for window in windows:
        if matcher(window.title):
            return window
    return None


def check_desktop(spec: WaitSpec, desktop: Desktop, texts_for: TextSource) -> dict[str, Any] | None:
    """Return the match payload, without ``ok`` or ``elapsed``, or None."""
    title = _matcher(spec.window or spec.gone or spec.focused or spec.in_window, spec)
    text = _matcher(spec.text, spec)

    if spec.gone:
        if title is None or _first(desktop.windows, title) is not None:
            return None
        return {"matched": "gone", "window": None}

    target: WindowInfo | None = None
    if spec.window:
        if title is None:
            return None
        target = _first(desktop.windows, title)
        if target is None:
            return None
    elif spec.focused:
        fg = desktop.foreground
        if title is None or fg is None or not fg.hwnd or not title(fg.title):
            return None
        target = fg

    if text is None:
        if target is None:
            return None
        return {"matched": spec.matched_name, "window": _window_json(target)}

    if target is not None:
        pool = [target]
    elif spec.in_window:
        if title is None:
            return None
        pool = [window for window in desktop.windows if title(window.title)]
        if not pool:
            return None
    else:
        pool = [window for window in desktop.windows if not window.title.casefold().startswith("interface")]
        fg = desktop.foreground
        if fg and fg.hwnd and not fg.title.casefold().startswith("interface"):
            if all(window.hwnd != fg.hwnd for window in pool):
                pool.append(fg)

    for window in pool:
        try:
            pieces = texts_for(int(window.hwnd)) or []
        except Exception:
            pieces = []
        for piece in pieces:
            if text(str(piece)):
                return {
                    "matched": spec.matched_name,
                    "window": _window_json(window),
                    "text": str(piece),
                }
    return None


def wait_until(
    spec: WaitSpec,
    *,
    timeout: float,
    interval: float,
    snapshot: SnapshotFn,
    texts_for: TextSource,
    should_stop: StopFn | None = None,
    now: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> dict[str, Any]:
    """Poll until ``spec`` matches. Raises WaitTimeout or WaitStopped."""
    clock = time.monotonic if now is None else now
    pause = time.sleep if sleep is None else sleep
    start = clock()
    deadline = start + timeout
    while True:
        elapsed = round(clock() - start, 3)
        if should_stop is not None:
            reason = should_stop()
            if reason:
                raise WaitStopped(reason, elapsed)
        hit = check_desktop(spec, snapshot(), texts_for)
        elapsed = round(clock() - start, 3)
        if hit is not None:
            return {**hit, "elapsed": elapsed}
        if clock() >= deadline:
            raise WaitTimeout(round(clock() - start, 3))
        pause(min(interval, max(0.0, deadline - clock())))


def live_desktop() -> Desktop:
    """Top-level windows and the foreground window. Interface's own windows are omitted."""
    from . import hands as H

    windows = [WindowInfo(int(hwnd), title) for hwnd, title in H.list_top_windows()]
    fg_hwnd = int(H.foreground_hwnd() or 0)
    if not fg_hwnd:
        return Desktop(windows, None)
    return Desktop(windows, WindowInfo(fg_hwnd, H.foreground_title()))


def live_texts(hwnd: int) -> list[str]:
    from .hands import element_texts

    return element_texts(int(hwnd))
