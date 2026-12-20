"""User settings for routing, voice, and Direct API.

Non-secret values live in ``settings.json`` under the Interface data folder.
The Direct API key is sealed with Windows DPAPI in ``direct_api.dpapi`` and
is never written in plaintext, logged, or returned by ``public_settings``.
Environment variables are a fallback when no DPAPI blob is present:
``INTERFACE_DIRECT_API_KEY``, then ``XAI_API_KEY``, then ``OPENAI_API_KEY``.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from . import prefs, state
from .voice import DEFAULT_WHISPER_MODEL, normalize_model

SETTINGS_FILE = "settings.json"
KEY_FILE = "direct_api.dpapi"
PURPOSE = "Interface.direct_api"
ROUTING_MODES = ("bridge", "direct")
DEFAULT_ROUTING = "bridge"
DEFAULT_BASE_URL = "https://api.x.ai/v1"
DEFAULT_MODEL = "grok-4-fast-non-reasoning"
DEFAULT_PTT = "right-alt"
ENV_KEYS = ("INTERFACE_DIRECT_API_KEY", "XAI_API_KEY", "OPENAI_API_KEY")


class SettingsError(ValueError):
    pass


def settings_path() -> Path:
    return state.home() / SETTINGS_FILE


def key_path() -> Path:
    return state.home() / KEY_FILE


def default_settings() -> dict[str, Any]:
    return {
        "routing": DEFAULT_ROUTING,
        "direct_base_url": DEFAULT_BASE_URL,
        "direct_model": DEFAULT_MODEL,
        "whisper_model": DEFAULT_WHISPER_MODEL,
        "ptt_hotkey": DEFAULT_PTT,
        "direct_screenshot": True,
    }


def normalize_routing(value: Any) -> str:
    text = str(value or DEFAULT_ROUTING).strip().lower()
    if text in {"direct", "direct-api", "direct_api", "api"}:
        return "direct"
    return "bridge"


def normalize_base_url(value: Any) -> str:
    text = str(value or DEFAULT_BASE_URL).strip().rstrip("/")
    if not text:
        return DEFAULT_BASE_URL
    if not (text.startswith("http://") or text.startswith("https://")):
        raise SettingsError("base URL must start with http:// or https://")
    return text


def normalize_model_name(value: Any) -> str:
    text = str(value or DEFAULT_MODEL).strip()
    return text or DEFAULT_MODEL


def _clean(data: dict[str, Any] | None) -> dict[str, Any]:
    raw = dict(default_settings())
    if isinstance(data, dict):
        raw.update(data)
    try:
        base = normalize_base_url(raw.get("direct_base_url"))
    except SettingsError:
        base = DEFAULT_BASE_URL
    from .hotkey import parse_ptt_hotkey, HotkeyError

    ptt = str(raw.get("ptt_hotkey") or DEFAULT_PTT)
    try:
        ptt = parse_ptt_hotkey(ptt)[2]
    except (HotkeyError, Exception):
        ptt = DEFAULT_PTT
    return {
        "routing": normalize_routing(raw.get("routing")),
        "direct_base_url": base,
        "direct_model": normalize_model_name(raw.get("direct_model")),
        "whisper_model": normalize_model(raw.get("whisper_model")),
        "ptt_hotkey": ptt,
        "direct_screenshot": bool(raw.get("direct_screenshot", True)),
    }


def load_settings() -> dict[str, Any]:
    data = state.read_json(settings_path(), {}) or {}
    return _clean(data if isinstance(data, dict) else {})


def save_settings(update: dict[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
    current = load_settings()
    if update:
        current.update(update)
    current.update(kwargs)
    cleaned = _clean(current)
    state.write_json(settings_path(), cleaned)
    return cleaned


def public_settings() -> dict[str, Any]:
    """Settings safe to show in the UI. Never includes the API key."""
    out = load_settings()
    out["has_api_key"] = bool(load_api_key())
    out["api_key_source"] = api_key_source()
    return out


def _env_key() -> str:
    for name in ENV_KEYS:
        value = str(os.environ.get(name) or "").strip()
        if value:
            return value
    return ""


def api_key_source() -> str:
    if _read_sealed_key():
        return "dpapi"
    if _env_key():
        return "env"
    return ""


def _entropy() -> bytes:
    sid = prefs.current_sid() if prefs.crypto_ready() else "local"
    return prefs._entropy(PURPOSE, sid)


def _read_sealed_key() -> str:
    try:
        if not prefs.crypto_ready():
            return ""
        path = key_path()
        if not path.exists() or path.is_symlink() or not path.is_file() or state._linked(str(path)):
            return ""
        blob = path.read_bytes()
        if not blob:
            return ""
        sid = prefs.current_sid()
        plain = prefs.unprotect(blob, prefs._entropy(PURPOSE, sid))
        data = json.loads(plain.decode("utf-8"))
        if not isinstance(data, dict):
            return ""
        if data.get("sid") != sid or data.get("purpose") != PURPOSE:
            return ""
        return str(data.get("key") or "").strip()
    except Exception:
        return ""


def load_api_key() -> str:
    sealed = _read_sealed_key()
    if sealed:
        return sealed
    return _env_key()


def save_api_key(key: str) -> bool:
    """Seal the API key with user-scope DPAPI. Empty key deletes the file."""
    text = str(key or "").strip()
    path = key_path()
    if not text:
        try:
            if path.exists() and not path.is_symlink():
                path.unlink()
        except OSError:
            return False
        return True
    if not prefs.crypto_ready():
        return False
    try:
        sid = prefs.current_sid()
        payload = json.dumps(
            {"v": 1, "sid": sid, "purpose": PURPOSE, "key": text},
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        blob = prefs.protect(payload, prefs._entropy(PURPOSE, sid), PURPOSE)
        prefs._write_bytes(path, blob)
        return True
    except Exception:
        return False


def redact(text: str, key: str | None = None) -> str:
    """Strip an API key out of a log or error string."""
    out = str(text or "")
    secret = key if key is not None else load_api_key()
    if secret:
        out = out.replace(secret, "[redacted]")
    return out
