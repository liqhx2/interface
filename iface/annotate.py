"""On-screen annotations: validate CLI input, store, and expire.

``interface-cli annotate`` never clicks or types. The CLI writes
``annotations.json`` in the Interface data folder; the open window draws
them on a click-through overlay. Coordinates use the same screenshot /
``--screen`` / ``--space WxH`` rules as ``click`` and ``move``.
"""
from __future__ import annotations

import re
import time
import uuid
from typing import Any

from . import actions, state

ANNOTATE_FILE = "annotations.json"
CAPTURE_FILE = "overlay_capture.json"
KINDS = ("circle", "ring", "rect", "box", "arrow", "point", "ripple", "label", "callout")
ALIASES = {"ring": "circle", "box": "rect", "ripple": "point", "callout": "label"}
ID_OK = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
COLOR_OK = re.compile(r"^#?[0-9A-Fa-f]{6}$")
NAMED_COLORS = {
    "teal": "#2dd4bf",
    "red": "#ff5866",
    "amber": "#f5c97a",
    "green": "#8fd4a8",
    "white": "#ffffff",
    "yellow": "#f5d76e",
    "cyan": "#67e8f9",
    "magenta": "#e879f9",
}
DEFAULT_COLOR = "#2dd4bf"
MAX_TEXT = 200
MAX_TTL = 3600.0
MAX_RADIUS = 800
MAX_ITEMS = 64


class AnnotateError(ValueError):
    pass


def _int(value: Any, name: str) -> int:
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        raise AnnotateError(f"{name} must be a number") from None


def parse_color(value: Any) -> str:
    if value in (None, ""):
        return DEFAULT_COLOR
    text = str(value).strip().lower()
    if text in NAMED_COLORS:
        return NAMED_COLORS[text]
    if not COLOR_OK.fullmatch(text):
        raise AnnotateError("color must be a name or #RRGGBB")
    if not text.startswith("#"):
        text = "#" + text
    return text.lower()


def parse_id(value: Any) -> str:
    if value in (None, ""):
        return uuid.uuid4().hex[:12]
    text = str(value).strip()
    if not ID_OK.fullmatch(text):
        raise AnnotateError("id must be 1-32 letters, digits, _ or -")
    return text


def parse_ttl(value: Any) -> float | None:
    if value in (None, "", 0, 0.0):
        return None
    try:
        ttl = float(value)
    except (TypeError, ValueError):
        raise AnnotateError("ttl must be a number of seconds") from None
    if ttl < 0 or ttl > MAX_TTL:
        raise AnnotateError(f"ttl must be 0..{int(MAX_TTL)} seconds")
    if ttl == 0:
        return None
    return ttl


def canonical_kind(kind: str) -> str:
    name = str(kind or "").strip().lower()
    if name not in KINDS:
        raise AnnotateError(f"unknown annotation {kind!r}")
    return ALIASES.get(name, name)


def validate(kind: str, args: dict | None = None) -> dict:
    """Clean one annotation command. ``clear`` / ``remove`` need no points."""
    raw = dict(args or {})
    op = str(kind or "").strip().lower()
    if op == "clear":
        return {"op": "clear"}
    if op == "remove":
        ident = str(raw.get("id") or "").strip()
        if not ident:
            raise AnnotateError("remove needs --id")
        if not ID_OK.fullmatch(ident):
            raise AnnotateError("id must be 1-32 letters, digits, _ or -")
        return {"op": "remove", "id": ident}
    shape = canonical_kind(op)
    screen = bool(raw.get("screen"))
    space = raw.get("space")
    if space not in (None, ""):
        if screen:
            raise AnnotateError("use either --screen or --space, not both")
        space = list(actions.parse_space(space))
    else:
        space = None
    item: dict[str, Any] = {
        "op": "upsert",
        "kind": shape,
        "id": parse_id(raw.get("id")),
        "color": parse_color(raw.get("color")),
        "ttl": parse_ttl(raw.get("ttl")),
        "screen": screen,
        "space": space,
        "x": _int(raw.get("x"), "x"),
        "y": _int(raw.get("y"), "y"),
    }
    if shape in {"rect", "arrow"}:
        item["x2"] = _int(raw.get("x2"), "x2")
        item["y2"] = _int(raw.get("y2"), "y2")
    if shape == "circle":
        radius = raw.get("radius", 28)
        item["radius"] = max(4, min(MAX_RADIUS, _int(radius, "radius")))
    if shape == "label":
        text = str(raw.get("text") or "").strip()
        if not text:
            raise AnnotateError("label needs --text")
        if len(text) > MAX_TEXT:
            raise AnnotateError(f"label text is over {MAX_TEXT} characters")
        item["text"] = text
    monitor = raw.get("monitor")
    if monitor not in (None, "", 0):
        item["monitor"] = actions.parse_monitor(monitor)
    return item


def resolve_item(item: dict, shot: dict | None) -> dict:
    """Map image / space coordinates onto physical screen pixels."""
    out = dict(item)
    if out.get("op") != "upsert":
        return out
    space = out.get("space")
    sx, sy = actions.to_screen(out["x"], out["y"], screen=out["screen"], shot=shot, space=space)
    out["sx"], out["sy"] = int(sx), int(sy)
    if out["kind"] in {"rect", "arrow"}:
        sx2, sy2 = actions.to_screen(out["x2"], out["y2"], screen=out["screen"], shot=shot, space=space)
        out["sx2"], out["sy2"] = int(sx2), int(sy2)
    if out["kind"] == "circle" and not out["screen"] and shot:
        # Radius is in the same pixel space as x,y. Scale it with the screenshot.
        iw = max(1, int(shot["iw"]))
        vw = max(1, int(shot["vw"]))
        space_w = int(space[0]) if space else iw
        out["radius_px"] = max(4, int(round(out["radius"] * (iw / space_w) * (vw / iw))))
    else:
        out["radius_px"] = int(out.get("radius") or 28)
    return out


def annotations_path():
    return state.home() / ANNOTATE_FILE


def load_store() -> dict:
    data = state.read_json(annotations_path(), {}) or {}
    if not isinstance(data, dict):
        return {"seq": 0, "monitor": None, "items": []}
    items = data.get("items") if isinstance(data.get("items"), list) else []
    return {
        "seq": int(data.get("seq") or 0),
        "monitor": data.get("monitor"),
        "items": [item for item in items if isinstance(item, dict)],
    }


def save_store(store: dict) -> None:
    state.write_json(annotations_path(), store)


def prune(store: dict, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    kept = []
    for item in store.get("items") or []:
        expires = item.get("expires")
        if expires is not None:
            try:
                if float(expires) <= now:
                    continue
            except (TypeError, ValueError):
                continue
        kept.append(item)
    store = dict(store)
    store["items"] = kept
    return store


def apply(command: dict, *, shot: dict | None = None, now: float | None = None) -> dict:
    """Apply a validated command to the on-disk store. Returns the new store."""
    now = time.time() if now is None else now
    store = prune(load_store(), now)
    op = command.get("op")
    if op == "clear":
        store["items"] = []
        store["seq"] = int(store.get("seq") or 0) + 1
        save_store(store)
        return store
    if op == "remove":
        ident = command["id"]
        store["items"] = [item for item in store["items"] if str(item.get("id")) != ident]
        store["seq"] = int(store.get("seq") or 0) + 1
        save_store(store)
        return store
    resolved = resolve_item(command, shot)
    if command.get("monitor") is not None:
        store["monitor"] = command["monitor"]
    ttl = resolved.get("ttl")
    record = {
        "id": resolved["id"],
        "kind": resolved["kind"],
        "color": resolved["color"],
        "sx": resolved["sx"],
        "sy": resolved["sy"],
        "created": now,
        "expires": (now + float(ttl)) if ttl else None,
        "ttl": ttl,
    }
    if resolved["kind"] in {"rect", "arrow"}:
        record["sx2"] = resolved["sx2"]
        record["sy2"] = resolved["sy2"]
    if resolved["kind"] == "circle":
        record["radius"] = resolved["radius_px"]
    if resolved["kind"] == "label":
        record["text"] = resolved["text"]
    items = [item for item in store["items"] if str(item.get("id")) != record["id"]]
    items.append(record)
    if len(items) > MAX_ITEMS:
        items = items[-MAX_ITEMS:]
    store["items"] = items
    store["seq"] = int(store.get("seq") or 0) + 1
    save_store(store)
    return store


def summarize(command: dict) -> str:
    op = command.get("op")
    if op == "clear":
        return "clear annotations"
    if op == "remove":
        return f"remove annotation {command.get('id')}"
    kind = command.get("kind")
    ident = command.get("id")
    if kind in {"rect", "arrow"}:
        where = f"({command['x']},{command['y']}) -> ({command['x2']},{command['y2']})"
    else:
        where = f"({command['x']},{command['y']})"
    extra = f" {command['text']!r}" if command.get("text") else ""
    return f"annotate {kind} {ident} {where}{extra}"


def request_overlay_capture(include: bool) -> None:
    state.write_json(state.home() / CAPTURE_FILE, {"include": bool(include), "ts": time.time()})


def overlay_capture_requested() -> bool:
    data = state.read_json(state.home() / CAPTURE_FILE, {}) or {}
    return bool(isinstance(data, dict) and data.get("include"))


def overlay_rect(
    *,
    monitor: Any = None,
    monitors: list[dict] | None = None,
    virtual: tuple[int, int, int, int] | None = None,
    shot: dict | None = None,
) -> tuple[int, int, int, int]:
    """Physical rect the overlay should cover: (left, top, width, height)."""
    from .dpi import monitor_rect, select_monitor, virtual_bounds

    if monitor not in (None, "", 0) and monitors:
        return monitor_rect(select_monitor(monitors, monitor))
    if virtual:
        return tuple(int(v) for v in virtual)  # type: ignore[return-value]
    if monitors:
        return virtual_bounds(monitors)
    if shot and shot.get("vw") and shot.get("vh"):
        return int(shot["vx"]), int(shot["vy"]), int(shot["vw"]), int(shot["vh"])
    return 0, 0, 1920, 1080
