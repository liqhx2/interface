"""GUI-only, DPAPI-protected approve-each preference.

The Interface window is the only process that should read or write this
file. interface-cli must not import this module or touch the file. The
preference is not stored in control.json, which other processes can write
and which was the old forged-control.json hole.

On Windows the value is sealed with CryptProtectData for the current user
(no CRYPTPROTECT_LOCAL_MACHINE) and bound to the user SID and a purpose
string. A missing, corrupt, wrong-user, or unverifiable value, or any
DPAPI error, is treated as approve-each ON. Off Windows, or when DPAPI is
unavailable, the setting is always ON and nothing is persisted.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
import os
import sys
import time
import uuid
from pathlib import Path

from . import state

PURPOSE = "Interface.approve_each"
PREF_NAME = "approve_each.dpapi"
_VERSION = 1
_CRYPTPROTECT_UI_FORBIDDEN = 0x01
# CRYPTPROTECT_LOCAL_MACHINE is 0x4. It is never passed.


class PrefError(OSError):
    """The preference could not be sealed or opened."""


def pref_path() -> Path:
    return state.home() / PREF_NAME


def crypto_ready() -> bool:
    """True when this process can use user-scope DPAPI."""
    return sys.platform.startswith("win")


def current_sid() -> str:
    from .account import current_user_sid

    return current_user_sid()


def _entropy(purpose: str, sid: str) -> bytes:
    return f"{purpose}\0{sid}".encode("utf-8")


def _payload(on: bool, sid: str, purpose: str, saved_at: float | None = None) -> bytes:
    body = {
        "v": _VERSION,
        "sid": sid,
        "purpose": purpose,
        "value": "on" if on else "off",
    }
    if saved_at is not None:
        body["saved_at"] = float(saved_at)
    return json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _parse_payload(raw: bytes, sid: str, purpose: str) -> tuple[bool, float | None]:
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise PrefError("invalid preference")
    version = data.get("v")
    if type(version) is not int or version != _VERSION:
        raise PrefError("invalid preference")
    if data.get("sid") != sid:
        raise PrefError("wrong user")
    if data.get("purpose") != purpose:
        raise PrefError("wrong purpose")
    saved_at = data.get("saved_at")
    if saved_at is None:
        ts = None
    elif isinstance(saved_at, bool) or not isinstance(saved_at, (int, float)):
        raise PrefError("invalid preference")
    else:
        ts = float(saved_at)
        # NaN, inf, negatives, or dates far in the future are ignored, not a
        # reason to reject a verified OFF. The banner then uses the plain text.
        if not math.isfinite(ts) or ts < 0 or ts > time.time() + 86400:
            ts = None
    value = data.get("value")
    if value == "on":
        return True, ts
    if value == "off":
        return False, ts
    raise PrefError("invalid preference")


def off_banner_text(saved_at: float | None) -> str:
    """Status text for a verified saved OFF preference."""
    plain = "Approve-each OFF (saved setting)"
    try:
        if saved_at is None:
            return plain
        ts = float(saved_at)
        if not math.isfinite(ts) or ts < 0 or ts > time.time() + 86400:
            return plain
        stamp = time.strftime("%b %d, %Y, %I:%M %p", time.localtime(ts))
        return f"Approve-each OFF since {stamp} (saved setting)"
    except Exception:
        return plain



def protect(plain: bytes, entropy: bytes, description: str) -> bytes:
    """CryptProtectData for the current user. UI forbidden. No machine scope."""
    if not sys.platform.startswith("win"):
        raise PrefError("DPAPI is not available")
    import ctypes
    from ctypes import wintypes

    if not isinstance(plain, (bytes, bytearray)) or not bytes(plain):
        raise PrefError("nothing to protect")

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    def _blob(data: bytes) -> tuple[_DATA_BLOB, ctypes.Array]:
        buf = ctypes.create_string_buffer(data, len(data))
        blob = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        return blob, buf

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    blob_in, _keep_in = _blob(bytes(plain))
    blob_ent, _keep_ent = _blob(bytes(entropy or b""))
    blob_out = _DATA_BLOB()
    ok = crypt32.CryptProtectData(
        ctypes.byref(blob_in),
        description,
        ctypes.byref(blob_ent),
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(blob_out),
    )
    if not ok or not blob_out.pbData:
        err = ctypes.get_last_error()
        raise PrefError(f"CryptProtectData failed ({err})")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def unprotect(blob: bytes, entropy: bytes) -> bytes:
    """CryptUnprotectData for the current user. Raises PrefError on failure."""
    if not sys.platform.startswith("win"):
        raise PrefError("DPAPI is not available")
    import ctypes
    from ctypes import wintypes

    if not isinstance(blob, (bytes, bytearray)) or not bytes(blob):
        raise PrefError("empty preference")

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    def _blob(data: bytes) -> tuple[_DATA_BLOB, ctypes.Array]:
        buf = ctypes.create_string_buffer(data, len(data))
        blob = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        return blob, buf

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    blob_in, _keep_in = _blob(bytes(blob))
    blob_ent, _keep_ent = _blob(bytes(entropy or b""))
    blob_out = _DATA_BLOB()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        None,
        ctypes.byref(blob_ent),
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(blob_out),
    )
    if not ok or not blob_out.pbData:
        raise PrefError("CryptUnprotectData failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _write_bytes(path: Path, data: bytes) -> None:
    if path.exists() and (path.is_symlink() or state._linked(str(path))):
        raise PrefError(f"refused: preference file escapes through a link: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_bytes(data)
    try:
        if sys.platform.startswith("win"):
            pass
        else:
            os.chmod(tmp, 0o600)
        _clear_readonly(path)
        for _ in range(20):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                time.sleep(0.02)
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _clear_readonly(path: Path) -> None:
    """Clear the read-only attribute so a retry can delete or replace the file."""
    try:
        if sys.platform.startswith("win"):
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
            kernel32.GetFileAttributesW.restype = wintypes.DWORD
            kernel32.SetFileAttributesW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
            kernel32.SetFileAttributesW.restype = wintypes.BOOL
            attrs = kernel32.GetFileAttributesW(str(path))
            invalid = 0xFFFFFFFF
            readonly = 0x00000001
            if attrs != invalid and attrs & readonly:
                kernel32.SetFileAttributesW(str(path), attrs & ~readonly)
            return
        mode = path.stat().st_mode
        os.chmod(path, mode | 0o200)
    except OSError:
        pass


def _regular_pref_exists(path: Path) -> bool:
    """True if a regular (non-symlink) file is still at the preference path."""
    try:
        if path.is_symlink():
            return False
        return path.is_file()
    except OSError:
        return True


def _unlink_pref(path: Path) -> bool:
    """Remove the preference file. Returns True if no regular file remains.

    A leftover symlink is treated as gone: load already falls back to ON.
    Clears the read-only attribute and retries if the first delete fails.
    """
    try:
        if path.is_symlink():
            return True
    except OSError:
        pass
    for attempt in range(2):
        try:
            if not _regular_pref_exists(path):
                return True
            if attempt:
                _clear_readonly(path)
            path.unlink()
        except OSError:
            if attempt == 0:
                _clear_readonly(path)
                continue
        if not _regular_pref_exists(path):
            return True
    return not _regular_pref_exists(path)


@dataclass(frozen=True)
class ApprovePref:
    """Loaded restart preference. approve_each True means ON."""

    approve_each: bool = True
    saved_at: float | None = None


def load_pref() -> ApprovePref:
    """Verified saved preference, or ON when anything is missing or unverifiable."""
    try:
        if not crypto_ready():
            return ApprovePref()
        path = pref_path()
        if not path.exists():
            return ApprovePref()
        if path.is_symlink() or not path.is_file() or state._linked(str(path)):
            return ApprovePref()
        blob = path.read_bytes()
        if not blob:
            return ApprovePref()
        sid = current_sid()
        plain = unprotect(blob, _entropy(PURPOSE, sid))
        on, saved_at = _parse_payload(plain, sid, PURPOSE)
        return ApprovePref(approve_each=on, saved_at=saved_at)
    except Exception:
        return ApprovePref()


def load_approve_each() -> bool:
    """True (approve-each ON) unless a verified saved value is off."""
    return load_pref().approve_each


def save_approve_each(on: bool, saved_at: float | None = None) -> bool:
    """Persist the preference. Returns True if the file was written.

    When DPAPI is unavailable, nothing is written and load stays ON.
    If writing 'on' fails, the file is removed so load falls back to ON.
    pref_path() lives inside the try so a StateError cannot escape into Qt.
    """
    if not crypto_ready():
        return False
    path: Path | None = None
    try:
        path = pref_path()
        sid = current_sid()
        stamp = None if on else (time.time() if saved_at is None else float(saved_at))
        blob = protect(_payload(bool(on), sid, PURPOSE, stamp), _entropy(PURPOSE, sid), PURPOSE)
        _write_bytes(path, blob)
        return True
    except Exception:
        if on and path is not None:
            _unlink_pref(path)
        return False
