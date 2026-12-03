"""Grok Bot plan-usage snapshot, written by interface-cli and shown in the window.

Interface cannot fetch plan usage itself. Grok Bot reads the user's plan and
pushes a snapshot with ``interface-cli usage set``. The window reads
``usage.json`` in the data folder and captions the bar "Queue usage" by
default. After six hours without an update the bar is marked stale. A
missing, cleared, or invalid file hides the bar.
"""
from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from . import state

USAGE_FILE = "usage.json"
STALE_AFTER = 6 * 3600  # seconds
AMBER_AT = 75
RED_AT = 90
DEFAULT_LABEL = "Queue usage"
MAX_LABEL = 40
COLOR_GREEN = "#8fd4a8"
COLOR_AMBER = "#f5c97a"
COLOR_RED = "#ff5866"
COLOR_STALE = "#8b8c9a"

_LABEL_OK = re.compile(r"^[^\x00-\x1f\x7f]+$")


class UsageError(ValueError):
    """Invalid usage input. The CLI treats this as a closed failure (exit 2)."""


def parse_percent(raw: Any) -> float:
    """Return a finite percent in [0, 100], or raise UsageError."""
    if isinstance(raw, bool) or raw is None:
        raise UsageError("percent must be a number from 0 to 100")
    if isinstance(raw, (int, float)):
        value = float(raw)
    elif isinstance(raw, str):
        text = raw.strip()
        if not text or text.lower() in {
            "nan",
            "+nan",
            "-nan",
            "inf",
            "+inf",
            "-inf",
            "infinity",
            "+infinity",
            "-infinity",
        }:
            raise UsageError("percent must be a number from 0 to 100")
        try:
            value = float(text)
        except ValueError:
            raise UsageError("percent must be a number from 0 to 100") from None
    else:
        raise UsageError("percent must be a number from 0 to 100")
    if not math.isfinite(value) or value < 0 or value > 100:
        raise UsageError("percent must be a number from 0 to 100")
    return value


def parse_resets(raw: Any) -> str | None:
    """Validate an optional ISO 8601 datetime and return a normalized string."""
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise UsageError("resets must be an ISO 8601 datetime")
    text = raw.strip()
    if not text:
        return None
    _parse_iso(text)
    return text


def parse_label(raw: Any) -> str:
    """Return a short label, or the default when omitted."""
    if raw is None:
        return DEFAULT_LABEL
    if not isinstance(raw, str):
        raise UsageError("label must be short plain text")
    text = raw.strip()
    if not text:
        return DEFAULT_LABEL
    if len(text) > MAX_LABEL:
        raise UsageError(f"label must be at most {MAX_LABEL} characters")
    if not _LABEL_OK.fullmatch(text):
        raise UsageError("label must be short plain text")
    return text


def _parse_iso(text: str) -> datetime:
    raw = text.strip()
    if raw.endswith(("Z", "z")):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        raise UsageError("resets must be an ISO 8601 datetime") from None
    return dt


def _store_percent(value: float) -> int | float:
    if value == int(value):
        return int(value)
    return value


def build(percent: Any, resets: Any = None, label: Any = None, *, now: float | None = None) -> dict:
    """Validate a snapshot and return the dict written to usage.json."""
    rec = {
        "percent": _store_percent(parse_percent(percent)),
        "updated_at": float(time.time() if now is None else now),
        "label": parse_label(label),
    }
    resets_text = parse_resets(resets)
    if resets_text:
        rec["resets"] = resets_text
    return rec


def save(record: dict) -> dict:
    state.write_json(state.home() / USAGE_FILE, record)
    return record


def clear() -> None:
    try:
        (state.home() / USAGE_FILE).unlink()
    except FileNotFoundError:
        pass


def load() -> dict | None:
    """Return a valid stored snapshot, or None when missing or invalid."""
    raw = state.read_json(state.home() / USAGE_FILE, default=None)
    return sanitize(raw)


def sanitize(raw: Any) -> dict | None:
    """Fail closed: anything that is not a valid snapshot is ignored."""
    if not isinstance(raw, dict):
        return None
    try:
        percent = parse_percent(raw.get("percent"))
        label = parse_label(raw.get("label"))
        resets = parse_resets(raw.get("resets"))
        updated = float(raw.get("updated_at"))
    except (TypeError, ValueError, UsageError):
        return None
    if not math.isfinite(updated) or updated <= 0:
        return None
    rec = {"percent": _store_percent(percent), "updated_at": updated, "label": label}
    if resets:
        rec["resets"] = resets
    return rec


def is_stale(record: dict, now: float | None = None) -> bool:
    now = time.time() if now is None else now
    try:
        updated = float(record.get("updated_at") or 0)
    except (TypeError, ValueError):
        return True
    return (now - updated) >= STALE_AFTER


def display_percent(percent: float) -> int:
    return int(round(float(percent)))


def format_resets(resets: str | None) -> str:
    """'resets Mon 9:00 AM' in local time, or empty when unset."""
    if not resets:
        return ""
    try:
        dt = _parse_iso(resets)
    except UsageError:
        return ""
    if dt.tzinfo is not None:
        dt = dt.astimezone()
    weekday = dt.strftime("%a")
    hour = dt.strftime("%I").lstrip("0") or "12"
    minute = dt.strftime("%M")
    ampm = dt.strftime("%p")
    return f"resets {weekday} {hour}:{minute} {ampm}"


def format_updated(updated_at: float, now: float | None = None) -> str:
    now = time.time() if now is None else now
    delta = max(0.0, now - float(updated_at))
    if delta < 45:
        return "updated just now"
    if delta < 3600:
        minutes = int(delta // 60) or 1
        return f"updated {minutes}m ago"
    if delta < 48 * 3600:
        hours = int(delta // 3600) or 1
        return f"updated {hours}h ago"
    days = int(delta // 86400) or 1
    return f"updated {days}d ago"


def bar_color(percent: float, stale: bool) -> str:
    if stale:
        return COLOR_STALE
    if percent >= RED_AT:
        return COLOR_RED
    if percent >= AMBER_AT:
        return COLOR_AMBER
    return COLOR_GREEN


@dataclass(frozen=True)
class UsageView:
    percent: int
    caption: str
    hint: str
    color: str
    text_color: str
    stale: bool
    label: str
    resets: str | None
    updated_at: float


def present(record: dict, now: float | None = None) -> UsageView:
    now = time.time() if now is None else now
    percent = display_percent(record["percent"])
    stale = is_stale(record, now)
    label = str(record.get("label") or DEFAULT_LABEL)
    resets_raw = record.get("resets")
    resets_text = format_resets(resets_raw if isinstance(resets_raw, str) else None)
    parts = [f"{label} {percent}%"]
    if resets_text:
        parts.append(resets_text)
    caption = " · ".join(parts)
    updated = format_updated(float(record["updated_at"]), now)
    hint = f"stale · {updated}" if stale else updated
    color = bar_color(percent, stale)
    return UsageView(
        percent=percent,
        caption=caption,
        hint=hint,
        color=color,
        text_color=COLOR_STALE if stale else "#e6e3ef",
        stale=stale,
        label=label,
        resets=record.get("resets") if isinstance(record.get("resets"), str) else None,
        updated_at=float(record["updated_at"]),
    )


def public_record(record: dict, now: float | None = None) -> dict:
    """JSON shown by ``usage show`` and ``usage set``."""
    view = present(record, now)
    out = {
        "percent": record["percent"],
        "label": view.label,
        "updated_at": record["updated_at"],
        "stale": view.stale,
    }
    if view.resets:
        out["resets"] = view.resets
    return out
