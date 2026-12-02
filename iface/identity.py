"""Process identity for the Interface window."""
from __future__ import annotations

APP_USER_MODEL_ID = "Interface.App.1"
SINGLE_INSTANCE_MUTEX = "Local\\Interface.single"
COMPANY_NAME = "Interface"
ERROR_ALREADY_EXISTS = 183
ERROR_ACCESS_DENIED = 5
# An elevated Interface creates the mutex with a DACL the unelevated token
# cannot open. That is the same as "already running": do not start a second one.
HELD_BY_OTHER = (ERROR_ALREADY_EXISTS, ERROR_ACCESS_DENIED)

SINGLE_INSTANCE_MUTEXES = (SINGLE_INSTANCE_MUTEX,)


def acquire_single_instance(create_mutex) -> tuple[str, list]:
    """Hold every single-instance mutex, or refuse to start.

    ``create_mutex(name) -> (handle, last_error)``.

    Returns ``(status, handles)``:

    - ``ok`` — this process holds every name. Keep ``handles`` alive.
    - ``running`` — error 183 or 5. Another Interface already holds a name.
      Access denied is how an elevated instance looks to a later launch.
    - ``unavailable`` — a missing handle or any other CreateMutex error.
      Fail closed: do not start.
    """
    handles: list = []
    for name in SINGLE_INSTANCE_MUTEXES:
        handle, error = create_mutex(name)
        if error in HELD_BY_OTHER:
            return "running", handles
        if not handle or error != 0:
            return "unavailable", handles
        handles.append(handle)
    return "ok", handles


def windows_mutex(name: str):
    """CreateMutexW and the error captured for that call.

    WinDLL(use_last_error=True) plus ctypes.get_last_error() keeps a later
    ctypes call from overwriting the code.
    """
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    handle = kernel32.CreateMutexW(None, False, name)
    return handle, int(ctypes.get_last_error())
