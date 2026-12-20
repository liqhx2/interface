"""Timed review pauses. ``interface-cli confirm`` never clicks or types.

The CLI writes ``confirm.json``. The open window shows Continue / Cancel on
the main window and the HUD. Cancel, Pause, KILL, Esc, or a mouse takeover
marks the request canceled. Confirm does not replace approve-each or
Windows Hello.
"""
from __future__ import annotations

import time
import uuid
from typing import Any, Callable

from . import state

CONFIRM_FILE = "confirm.json"
DEFAULT_SECONDS = 8.0
MAX_SECONDS = 120.0
MODES = ("wait", "countdown")
MAX_MESSAGE = 240


class ConfirmError(ValueError):
    pass


class ConfirmCanceled(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def parse_mode(value: Any) -> str:
    text = str(value or "wait").strip().lower()
    if text not in MODES:
        raise ConfirmError("mode must be wait or countdown")
    return text


def parse_seconds(value: Any, mode: str) -> float:
    if value in (None, "", 0, 0.0):
        return DEFAULT_SECONDS if mode == "countdown" else 0.0
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        raise ConfirmError("seconds must be a number") from None
    if seconds < 0 or seconds > MAX_SECONDS:
        raise ConfirmError(f"seconds must be 0..{int(MAX_SECONDS)}")
    return seconds


def validate(message: Any, seconds: Any = None, mode: Any = None) -> dict:
    text = str(message or "").strip()
    if not text:
        raise ConfirmError("confirm needs --message")
    if len(text) > MAX_MESSAGE:
        raise ConfirmError(f"message is over {MAX_MESSAGE} characters")
    chosen = parse_mode(mode)
    return {"message": text, "seconds": parse_seconds(seconds, chosen), "mode": chosen}


def confirm_path():
    return state.home() / CONFIRM_FILE


def load() -> dict | None:
    data = state.read_json(confirm_path(), None)
    return data if isinstance(data, dict) and data.get("id") else None


def save(record: dict) -> None:
    state.write_json(confirm_path(), record)


def clear() -> None:
    try:
        confirm_path().unlink()
    except FileNotFoundError:
        pass


def start(spec: dict) -> dict:
    record = {
        "id": uuid.uuid4().hex[:12],
        "message": spec["message"],
        "seconds": float(spec.get("seconds") or 0),
        "mode": spec.get("mode") or "wait",
        "status": "pending",
        "reason": "",
        "ts": time.time(),
    }
    save(record)
    return record


def decide(status: str, reason: str = "") -> dict | None:
    record = load()
    if not record or record.get("status") != "pending":
        return record
    record["status"] = status
    record["reason"] = reason
    record["decided"] = time.time()
    save(record)
    return record


def pending() -> dict | None:
    record = load()
    if record and record.get("status") == "pending":
        return record
    return None


def wait_for_decision(
    record: dict,
    *,
    should_stop: Callable[[], str | None],
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.time,
    poll: float = 0.05,
) -> dict:
    """Block until Continue, Cancel, timeout, or a stop reason."""
    started = now()
    mode = record.get("mode") or "wait"
    seconds = float(record.get("seconds") or 0)
    ident = record["id"]
    while True:
        why = should_stop()
        if why:
            decide("canceled", why)
            raise ConfirmCanceled(why)
        current = load()
        if not current or current.get("id") != ident:
            raise ConfirmCanceled("refused: confirm was cleared")
        status = current.get("status")
        if status == "continued":
            return current
        if status == "canceled":
            raise ConfirmCanceled(str(current.get("reason") or "canceled"))
        elapsed = now() - started
        if mode == "countdown" and seconds > 0 and elapsed >= seconds:
            decide("continued", "countdown finished")
            current = load() or current
            current["status"] = "continued"
            return current
        if mode == "wait" and seconds > 0 and elapsed >= seconds:
            decide("canceled", "confirm timed out")
            raise ConfirmCanceled("confirm timed out")
        sleep(poll)
