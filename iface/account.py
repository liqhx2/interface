"""The current Windows user's SID, used in security descriptors.

SDDL aliases such as CU are not valid for these DACLs. The SID string from
the process token is written into the ACL. Tests on Linux substitute a SID;
Windows uses the token.
"""
from __future__ import annotations

import re
import sys

SID_RE = re.compile(r"^S-1-[0-9-]+$")


class AccountError(OSError):
    """This process has no usable Windows user SID."""


def current_user_sid() -> str:
    """SID of the user running this process. Windows token only."""
    if not sys.platform.startswith("win"):
        raise AccountError("no Windows user token on this system")
    sid = _sid_from_process_token()
    if not SID_RE.fullmatch(sid or ""):
        raise AccountError("the process token did not yield a user SID")
    return sid


def require_sid(sid: str) -> str:
    if not SID_RE.fullmatch(sid or ""):
        raise AccountError("a real user SID is required")
    return sid


def folder_sddl(sid: str | None = None) -> str:
    """Protected DACL for the data folder.

    The user SID has full access. LocalSystem (SY) does too, so services such
    as backup can read the folder. There is no ACE for other users, Everyone,
    or the CU alias. The approval pipe does not get the SY ACE.
    """
    user = require_sid(sid or current_user_sid())
    return f"D:P(A;OICI;FA;;;{user})(A;OICI;FA;;;SY)"


def pipe_sddl(sid: str | None = None) -> str:
    """Protected DACL: full access for this user on the approval pipe."""
    return f"D:P(A;;GA;;;{require_sid(sid or current_user_sid())})"


def _sid_from_process_token() -> str:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi.OpenProcessToken.restype = wintypes.BOOL
    token = wintypes.HANDLE()
    if not advapi.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        raise AccountError("could not open the process token")
    try:
        needed = wintypes.DWORD()
        advapi.GetTokenInformation.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
        ]
        advapi.GetTokenInformation.restype = wintypes.BOOL
        advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(needed))  # TokenUser
        if not needed.value:
            raise AccountError("could not read the process token")
        buf = ctypes.create_string_buffer(needed.value)
        if not advapi.GetTokenInformation(token, 1, buf, needed, ctypes.byref(needed)):
            raise AccountError("could not read the process token")
        sid_ptr = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
        raw = ctypes.c_void_p()
        advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        advapi.ConvertSidToStringSidW.restype = wintypes.BOOL
        if not advapi.ConvertSidToStringSidW(sid_ptr, ctypes.byref(raw)) or not raw:
            raise AccountError("could not format the user SID")
        try:
            return ctypes.wstring_at(raw) or ""
        finally:
            kernel32.LocalFree(raw)
    finally:
        kernel32.CloseHandle(token)
