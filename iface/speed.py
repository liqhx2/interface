"""Action speed presets: deliberate, balanced, and fast.

The GUI writes ``speed.json``. interface-cli reads it unless ``--speed``
overrides that call. ``fast`` keeps the original timings. ``deliberate``
glides the pointer and spaces keystrokes so a person can watch and
intervene.
"""
from __future__ import annotations

from typing import Any

from . import state

SPEED_FILE = "speed.json"
PRESETS = ("deliberate", "balanced", "fast")
DEFAULT = "balanced"

# move_steps: interpolated pointer samples (1 = jump).
# *_pause: seconds between samples or after arriving, before the click.
TIMING = {
    "deliberate": {
        "move_steps": 28,
        "move_pause": 0.018,
        "click_pause": 0.20,
        "type_delay": 0.055,
        "drag_pause": 0.028,
        "scroll_pause": 0.08,
    },
    "balanced": {
        "move_steps": 12,
        "move_pause": 0.010,
        "click_pause": 0.08,
        "type_delay": 0.018,
        "drag_pause": 0.016,
        "scroll_pause": 0.04,
    },
    "fast": {
        "move_steps": 1,
        "move_pause": 0.0,
        "click_pause": 0.04,
        "type_delay": 0.008,
        "drag_pause": 0.010,
        "scroll_pause": 0.03,
    },
}

_override: str | None = None


class SpeedError(ValueError):
    pass


def parse_speed(value: Any) -> str:
    if value in (None, ""):
        return DEFAULT
    text = str(value).strip().lower()
    aliases = {"slow": "deliberate", "normal": "balanced", "full": "fast"}
    text = aliases.get(text, text)
    if text not in PRESETS:
        raise SpeedError("speed must be deliberate, balanced, or fast")
    return text


def timing(name: str | None = None) -> dict[str, float | int]:
    return dict(TIMING[parse_speed(name or current())])


def load() -> str:
    data = state.read_json(state.home() / SPEED_FILE, {}) or {}
    try:
        raw = (data or {}).get("speed") if isinstance(data, dict) else None
        if raw in (None, ""):
            return DEFAULT
        return parse_speed(raw)
    except SpeedError:
        return DEFAULT


def save(name: str) -> str:
    speed = parse_speed(name)
    state.write_json(state.home() / SPEED_FILE, {"speed": speed})
    return speed


def current() -> str:
    if _override:
        return _override
    try:
        return load()
    except Exception:
        return DEFAULT


def set_override(name: str | None) -> None:
    global _override
    _override = parse_speed(name) if name not in (None, "") else None


def glide_points(
    start: tuple[int, int],
    end: tuple[int, int],
    steps: int,
) -> list[tuple[int, int]]:
    """Inclusive path from start to end. ``steps`` is the number of moves."""
    steps = max(1, int(steps))
    x0, y0 = int(start[0]), int(start[1])
    x1, y1 = int(end[0]), int(end[1])
    if steps == 1 or (x0, y0) == (x1, y1):
        return [(x1, y1)]
    out = []
    for i in range(1, steps + 1):
        t = i / steps
        out.append((int(round(x0 + (x1 - x0) * t)), int(round(y0 + (y1 - y0) * t))))
    out[-1] = (x1, y1)
    return out
