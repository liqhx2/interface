"""Windows Hello for a few Interface actions, owned by the Interface window.

Hello is not used for ordinary clicks or typing. Those need the in-window
Approve click. Hello covers re-arm, turning approve-each off, paste, and
bridge reply. The prompt is RequestVerificationForWindowAsync so it belongs
to the Interface window, and it is never called on the Qt thread.

If Hello is not set up, the GUI shows that and waits for an explicit
in-memory opt-out. It does not brick screenshot, status, or Approve-click
actions, and control.json cannot set the opt-out.
"""
from __future__ import annotations

import hashlib
import sys
import time
import uuid
from ctypes import POINTER, byref, c_int, c_long, c_void_p, wintypes

HRESULT = c_long

# Only these ask for Hello. Clicks, keys, move, drag, scroll, type, and focus do not.
HELLO_KINDS = frozenset({"rearm", "approve_each", "paste", "bridge_reply"})

HELLO_WAIT = 90.0
_VERIFIER = "Windows.Security.Credentials.UI.UserConsentVerifier"
_IID_INTEROP = "39e050c3-4e74-441a-8dc0-b81104df949c"
_IID_ASYNC_INFO = "00000036-0000-0000-c000-000000000046"
_RPC_E_CHANGED_MODE = 0x80010106
_UNAVAILABLE = frozenset({1, 2, 3})

_RESULT_NAMES = {
    0: "verified",
    1: "no fingerprint, face, or PIN device",
    2: "Windows Hello is not set up for this user",
    3: "Windows Hello is disabled by policy",
    4: "the biometric device is busy",
    5: "Windows Hello retries were exhausted",
    6: "Windows Hello was cancelled",
}


class HelloError(RuntimeError):
    """Windows Hello refused or cancelled this action."""


class HelloUnavailable(HelloError):
    """Hello is not set up. The GUI may offer a one-time opt-out."""


class HelloAPIError(HelloError):
    """The Hello API failed. This is not the same as Hello not being set up."""


def needs_hello(kind: str) -> bool:
    return (kind or "").strip().lower() in HELLO_KINDS


def confirm_for_window(hwnd: int, message: str) -> None:
    """Block on a worker thread until Hello verifies for this window.

    Do not call this on the Qt thread. A missing window or a missing Hello
    setup raises HelloUnavailable. A cancel raises HelloError.
    """
    if not int(hwnd or 0):
        raise HelloUnavailable("Windows Hello needs the Interface window, so this action was refused")
    if sys.platform != "win32":
        raise HelloUnavailable("Windows Hello is not set up, so this action was refused")
    text = f"Interface: {(message or 'confirm').strip()}"
    if len(text) > 200:
        text = text[:200]
    try:
        result = _request_for_window(int(hwnd), text)
    except (HelloUnavailable, HelloAPIError, HelloError):
        raise
    except Exception as exc:
        raise HelloAPIError("Windows Hello could not be called, so this action was refused") from exc
    if result in _UNAVAILABLE:
        raise HelloUnavailable(
            f"Windows Hello is not set up ({_RESULT_NAMES.get(result, result)}). "
            "Approve-click actions still work. Use the button in Interface to continue this session without Hello."
        )
    if result != 0:
        why = _RESULT_NAMES.get(result, f"result {result}")
        raise HelloError(f"Windows Hello did not verify this action ({why})")


def _request_for_window(hwnd: int, message: str) -> int:
    """IUserConsentVerifierInterop.RequestVerificationForWindowAsync."""
    import ctypes

    combase = ctypes.WinDLL("combase", use_last_error=True)
    hr = combase.RoInitialize(1)  # RO_INIT_MULTITHREADED
    code = hr & 0xFFFFFFFF
    if code not in (0, 1, _RPC_E_CHANGED_MODE):
        raise HelloAPIError(f"Windows Hello could not be called (0x{code:08X})")

    class_name = _hstring(combase, _VERIFIER)
    prompt = _hstring(combase, message)
    factory = c_void_p()
    operation = c_void_p()
    info = c_void_p()
    try:
        iid = _guid(_IID_INTEROP)
        status = combase.RoGetActivationFactory(class_name, ctypes.byref(iid), ctypes.byref(factory))
        if status < 0 or not factory:
            raise HelloAPIError(f"Windows Hello could not be called (0x{status & 0xFFFFFFFF:08X})")
        # IUnknown 0-2, IInspectable 3-5, RequestVerificationForWindowAsync 6.
        async_iid = _async_operation_guid()
        call = _method(factory, 6, HRESULT, wintypes.HWND, c_void_p, POINTER(type(async_iid)), POINTER(c_void_p))
        status = call(factory, wintypes.HWND(hwnd), prompt, ctypes.byref(async_iid), ctypes.byref(operation))
        if status < 0 or not operation:
            raise HelloAPIError(f"Windows Hello could not be called (0x{status & 0xFFFFFFFF:08X})")
        async_iid = _guid(_IID_ASYNC_INFO)
        qi = _method(operation, 0, HRESULT, POINTER(type(async_iid)), POINTER(c_void_p))
        status = qi(operation, ctypes.byref(async_iid), ctypes.byref(info))
        if status < 0 or not info:
            raise HelloAPIError("Windows Hello could not be called, so this action was refused")
        # IAsyncInfo.get_Status is vtable slot 7. Completed == 1, Error == 3, Canceled == 2.
        get_status = _method(info, 7, HRESULT, POINTER(c_int))
        deadline = time.time() + HELLO_WAIT
        state = c_int()
        while time.time() < deadline:
            status = get_status(info, ctypes.byref(state))
            if status < 0:
                raise HelloAPIError("Windows Hello could not be called, so this action was refused")
            if state.value != 0:
                break
            time.sleep(0.05)
        else:
            cancel = _method(info, 9, HRESULT)
            cancel(info)
            raise HelloError("Windows Hello did not verify this action (the prompt timed out)")
        if state.value != 1:
            raise HelloError("Windows Hello did not verify this action (cancelled)")
        # IAsyncOperation.GetResults is vtable slot 8.
        result = c_int()
        get_results = _method(operation, 8, HRESULT, POINTER(c_int))
        status = get_results(operation, ctypes.byref(result))
        if status < 0:
            raise HelloAPIError("Windows Hello could not be called, so this action was refused")
        return int(result.value)
    finally:
        for ptr in (info, operation, factory):
            _release(ptr)
        combase.WindowsDeleteString(prompt)
        combase.WindowsDeleteString(class_name)


def _async_operation_guid():
    """IID of IAsyncOperation<UserConsentVerificationResult>, WinRT pinterface v5."""
    signature = (
        "pinterface({9fc2b0bb-e446-44e2-aa61-9cab8f636af2};"
        "enum(Windows.Security.Credentials.UI.UserConsentVerificationResult;i4))"
    )
    return _guid(str(_winrt_piid(signature)))


def _winrt_piid(signature: str) -> uuid.UUID:
    namespace = uuid.UUID("11f47ad5-7b73-42c0-abae-878b1e16adee")
    digest = hashlib.sha1(namespace.bytes + signature.encode("utf-8")).digest()
    raw = bytearray(digest[:16])
    raw[6] = (raw[6] & 0x0F) | 0x50
    raw[8] = (raw[8] & 0x3F) | 0x80
    return uuid.UUID(bytes=bytes(raw))


def _guid(text: str):
    import ctypes

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    value = GUID()
    ctypes.memmove(ctypes.byref(value), uuid.UUID(text).bytes_le, 16)
    return value


def _hstring(combase, text: str):
    handle = c_void_p()
    combase.WindowsCreateString.argtypes = [wintypes.LPCWSTR, wintypes.UINT, POINTER(c_void_p)]
    combase.WindowsCreateString.restype = HRESULT
    status = combase.WindowsCreateString(text, len(text), byref(handle))
    if status < 0 or not handle:
        raise HelloAPIError("Windows Hello could not be called, so this action was refused")
    return handle


def _method(this, index, restype, *argtypes):
    import ctypes

    table = ctypes.cast(this, POINTER(c_void_p))[0]
    slot = ctypes.cast(table, POINTER(c_void_p))[index]
    return ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)(slot)


def _release(ptr) -> None:
    if not ptr:
        return
    try:
        _method(ptr, 2, wintypes.ULONG)(ptr)
    except Exception:
        pass
