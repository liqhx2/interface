"""Shared on-disk state between the Interface window and interface-cli.

Everything lives in one folder for this Windows user:
    %LOCALAPPDATA%\\Interface\\   (override with INTERFACE_HOME)

    control.json         live paused / killed / approve_each, written by the window
    approve_each.dpapi   restart preference for approve-each; GUI-only, DPAPI
    gui.json             heartbeat from the window: pid, time, hwnd, window rect
    log.jsonl            one line per action, append-only
    last_shot.json       geometry of the last screenshot, so x,y map to the screen
    usage.json           optional Grok Bot plan-usage snapshot, written by the CLI
    annotations.json     on-screen drawings from `interface-cli annotate`
    overlay_capture.json whether the next screenshot should include the overlay
    speed.json           deliberate / balanced / fast action pacing
    confirm.json         pending HUD review from `interface-cli confirm`
    agent_cursor.json    last agent pointer position for the overlay ripple
    settings.json        HUD routing, push-to-talk, Whisper model, Direct API URL
    direct_api.dpapi     Direct API key, GUI-only, user-scope DPAPI
    shots\\               screenshots written by `screenshot`
    bridge\\              the Grok Bot (bridge) provider mailbox

Approvals are not stored here. A decisions\\*.json file, or an "approved"
field in control.json or gui.json, is ignored. The window answers over the
named pipe and keeps that answer in memory. Kill and Pause stay in the
window's memory across a session and are not restored on launch.
approve_each in control.json is a live mirror only; the restart value is
read from approve_each.dpapi by the GUI, never by the CLI.

The Direct API key is never stored in plaintext here. Nothing here opens a
listening socket. Direct API mode makes outbound HTTPS calls from the window.
The folder is rejected when a symlink or junction would point it somewhere
else, and its permissions are limited to the current user.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

HEARTBEAT_STALE = 6.0  # seconds without a window heartbeat = window closed
LOG_TEXT_CLIP = 300
_STALE_APPROVAL = re.compile(r"^[0-9a-f]{12}\.json$")
_home_cache: tuple[str, str, Path] | None = None


class StateError(OSError):
    """The data folder is linked elsewhere, or it could not be kept private."""


def plain_path(path: str) -> str:
    """Compare Windows extended paths with the paths Python usually shows."""
    text = os.path.normpath(path)
    if text.startswith("\\\\?\\UNC\\"):
        text = "\\\\" + text[8:]
    elif text.startswith("\\\\?\\"):
        text = text[4:]
    return os.path.normcase(text)


def same_path(left: str, right: str) -> bool:
    return plain_path(left) == plain_path(right)


def _linked(path: str) -> bool:
    return not same_path(os.path.abspath(path), os.path.realpath(path))


def _restrict_to_user(path: Path) -> None:
    if sys.platform.startswith("win"):
        _restrict_windows(path)
        return
    os.chmod(path, 0o700)


def _restrict_windows(path: Path) -> None:
    import ctypes
    from ctypes import wintypes

    from .account import folder_sddl

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD),
    ]
    advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    sd = ctypes.c_void_p()
    if not advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(folder_sddl(), 1, ctypes.byref(sd), None):
        raise StateError("refused: could not restrict the data folder to this user")
    try:
        advapi.SetFileSecurityW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
        advapi.SetFileSecurityW.restype = wintypes.BOOL
        if not advapi.SetFileSecurityW(str(path), 0x4, sd):  # DACL_SECURITY_INFORMATION
            raise StateError("refused: could not restrict the data folder to this user")
    finally:
        kernel32.LocalFree(sd)


def _mkdir_real(path: Path) -> None:
    """Create a real directory. A symlink or junction that escapes is refused."""
    if _linked(str(path)):
        raise StateError(f"refused: data folder escapes through a link: {path}")
    path.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or not path.is_dir() or _linked(str(path)):
        raise StateError(f"refused: data folder escapes through a link: {path}")
    _restrict_to_user(path)


def _cleanup_stale_requests(base: Path, folder_name: str) -> None:
    """Remove leftover approval files. Other names and symlinks stay."""
    folder = base / folder_name
    if not folder.exists() or folder.is_symlink() or not folder.is_dir() or _linked(str(folder)):
        return
    for path in folder.iterdir():
        if not _STALE_APPROVAL.fullmatch(path.name):
            continue
        if path.is_symlink() or not path.is_file():
            continue
        try:
            path.unlink()
        except OSError:
            pass


def _prepare_home(raw: str) -> Path:
    if raw:
        base = Path(raw)
    else:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Interface"
    _mkdir_real(base)
    for sub in ("shots", "bridge"):
        _mkdir_real(base / sub)
    return Path(os.path.abspath(base))


def home() -> Path:
    """Return the data folder. Permission setup is cached; stale approval files are not."""
    global _home_cache
    raw = os.environ.get("INTERFACE_HOME", "").strip()
    local = os.environ.get("LOCALAPPDATA", "")
    if _home_cache and _home_cache[0] == raw and _home_cache[1] == local:
        base = _home_cache[2]
        if _linked(str(base)):
            raise StateError(f"refused: data folder escapes through a link: {base}")
    else:
        base = _prepare_home(raw)
        _home_cache = (raw, local, base)
    _cleanup_stale_requests(base, "decisions")
    _cleanup_stale_requests(base, "pending")
    return base


def write_json(path: Path, data: Any) -> None:
    """Atomic write so the other process never reads half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    for _ in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # Windows: reader has it open for a moment
            time.sleep(0.02)
    os.replace(tmp, path)


def read_json(path: Path, default: Any = None) -> Any:
    for _ in range(5):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return default
        except (json.JSONDecodeError, PermissionError, OSError):
            time.sleep(0.02)
    return default


# --- control -----------------------------------------------------------------


@dataclass
class Control:
    paused: bool = False
    killed: bool = False
    approve_each: bool = True  # safest default: every action needs a click

    @classmethod
    def load(cls) -> "Control":
        # Unknown keys, including a forged "approved" field, are ignored.
        raw = read_json(home() / "control.json", {}) or {}
        known = set(cls.__dataclass_fields__)
        return cls(**{k: bool(v) for k, v in raw.items() if k in known})

    def save(self) -> None:
        write_json(home() / "control.json", asdict(self))


# --- window heartbeat --------------------------------------------------------


@dataclass
class Heartbeat:
    pid: int = 0
    ts: float = 0.0
    hwnd: int = 0
    rect: tuple[int, int, int, int] | None = None  # left, top, right, bottom (physical px)
    hud_hwnd: int = 0
    overlay_hwnd: int = 0
    compact: bool = False
    pause_reason: str = ""
    overlay_in_capture: bool = False

    @classmethod
    def load(cls) -> "Heartbeat":
        # A forged "approved" field in gui.json is not a grant.
        raw = read_json(home() / "gui.json", {}) or {}
        rect = raw.get("rect")
        reason = str(raw.get("pause_reason") or "")
        if reason not in {"", "user", "mouse"}:
            reason = ""
        return cls(
            pid=int(raw.get("pid") or 0),
            ts=float(raw.get("ts") or 0.0),
            hwnd=int(raw.get("hwnd") or 0),
            rect=tuple(int(v) for v in rect) if isinstance(rect, list) and len(rect) == 4 else None,
            hud_hwnd=int(raw.get("hud_hwnd") or 0),
            overlay_hwnd=int(raw.get("overlay_hwnd") or 0),
            compact=bool(raw.get("compact")),
            pause_reason=reason,
            overlay_in_capture=bool(raw.get("overlay_in_capture")),
        )

    def save(self) -> None:
        data = asdict(self)
        data["rect"] = list(self.rect) if self.rect else None
        write_json(home() / "gui.json", data)

    def alive(self, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        return bool(self.pid) and (now - self.ts) <= HEARTBEAT_STALE

    def contains(self, x: int, y: int, margin: int = 4) -> bool:
        if not self.rect:
            return False
        left, top, right, bottom = self.rect
        return (left - margin) <= x < (right + margin) and (top - margin) <= y < (bottom + margin)


def clear_heartbeat() -> None:
    try:
        (home() / "gui.json").unlink()
    except FileNotFoundError:
        pass


def gate(control: Control, beat: Heartbeat, now: float | None = None) -> str | None:
    """Why an action must not run, or None when it may. Fails closed."""
    if not beat.alive(now):
        return "refused: the Interface window is not open on this PC"
    if control.killed:
        return "refused: the Interface kill switch is on (the user must re-arm it)"
    if control.paused:
        return "refused: Interface is paused by the user"
    return None


# --- log ---------------------------------------------------------------------


def clip_text(value: Any, limit: int = LOG_TEXT_CLIP) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + f"… (+{len(value) - limit} chars)"
    return value


def log_event(kind: str, status: str, detail: str = "", args: dict | None = None) -> dict:
    entry = {
        "ts": time.time(),
        "kind": kind,
        "status": status,
        "detail": clip_text(detail, 600),
        "args": {k: clip_text(v) for k, v in (args or {}).items()},
        "pid": os.getpid(),
    }
    line = json.dumps(entry, ensure_ascii=False)
    with open(home() / "log.jsonl", "a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    return entry


def read_log(offset: int = 0) -> tuple[list[dict], int]:
    """Entries after byte offset, and the new offset. Used by the window's live view."""
    path = home() / "log.jsonl"
    if not path.is_file():
        return [], 0
    size = path.stat().st_size
    if offset > size:  # rotated or cleared
        offset = 0
    out: list[dict] = []
    with open(path, "rb") as fh:
        fh.seek(offset)
        chunk = fh.read()
    end = chunk.rfind(b"\n")
    if end < 0:
        return [], offset
    for raw in chunk[: end + 1].splitlines():
        try:
            out.append(json.loads(raw.decode("utf-8")))
        except Exception:
            continue
    return out, offset + end + 1


def tail_log(count: int = 20) -> list[dict]:
    entries, _ = read_log(0)
    return entries[-count:]


# --- last screenshot geometry ------------------------------------------------


def save_last_shot(meta: dict) -> None:
    write_json(home() / "last_shot.json", meta)


def load_last_shot() -> dict | None:
    data = read_json(home() / "last_shot.json")
    return data if isinstance(data, dict) and data.get("iw") else None
