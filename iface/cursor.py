"""Agent pointer indicator written by interface-cli and drawn by the overlay."""
from __future__ import annotations

import time

from . import state

CURSOR_FILE = "agent_cursor.json"
TTL = 1.6


def show(x: int, y: int, kind: str = "move") -> None:
    state.write_json(
        state.home() / CURSOR_FILE,
        {"x": int(x), "y": int(y), "kind": str(kind or "move"), "ts": time.time()},
    )


def load(now: float | None = None) -> dict | None:
    data = state.read_json(state.home() / CURSOR_FILE, None)
    if not isinstance(data, dict):
        return None
    now = time.time() if now is None else now
    try:
        if now - float(data.get("ts") or 0) > TTL:
            return None
        return {"x": int(data["x"]), "y": int(data["y"]), "kind": str(data.get("kind") or "move"), "ts": float(data["ts"])}
    except (KeyError, TypeError, ValueError):
        return None


def clear() -> None:
    try:
        (state.home() / CURSOR_FILE).unlink()
    except FileNotFoundError:
        pass
