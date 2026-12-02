"""One-time approvals over a private named pipe.

The window holds each request in memory. A decision file, control.json, or
gui.json cannot grant it. The nonce expires quickly, matches one action
hash, and cannot be used twice. On Windows the pipe accepts only this user,
and only a process whose image is this Interface install.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import struct
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

APPROVAL_TTL = 90.0
MAX_MESSAGE = 64 * 1024
PIPE_REJECT_REMOTE_CLIENTS = 0x00000008
PIPE_TYPE_MESSAGE = 0x00000004
PIPE_READMODE_MESSAGE = 0x00000002
PIPE_ACCESS_DUPLEX = 0x00000003
FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
PIPE_MAX_INSTANCES = 1
PIPE_OPEN_MODE = PIPE_ACCESS_DUPLEX | FILE_FLAG_FIRST_PIPE_INSTANCE
PIPE_MODE = PIPE_TYPE_MESSAGE | PIPE_READMODE_MESSAGE | PIPE_REJECT_REMOTE_CLIENTS
ERROR_MORE_DATA = 234
# ConnectNamedPipe: the client connected and then closed before the server
# called ConnectNamedPipe. The instance stays in that state, and every later
# ConnectNamedPipe returns 232 at once, until DisconnectNamedPipe.
ERROR_NO_DATA = 232
ERROR_PIPE_CONNECTED = 535
FRAME_CAP = MAX_MESSAGE + 4
# CreateFile SQOS: identification only, so the client can name the server
# without granting it the client's impersonation rights.
SECURITY_IDENTIFICATION = 0x00010000
SECURITY_SQOS_PRESENT = 0x00100000
CLIENT_OPEN_FLAGS = SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION
_PIPE_TAKEN = frozenset({5, 80, 183, 231})  # access denied, file exists, already exists, pipe busy
_ID = re.compile(r"^[0-9a-f]{12}$")
_NONCE = re.compile(r"^[0-9a-f]{32}$")
_HASH = re.compile(r"^[0-9a-f]{64}$")
_SID = re.compile(r"^S-1-[0-9-]+$")
_INSTALL_NAMES = {"interface.exe", "interface-cli.exe"}
_DEV_NAMES = _INSTALL_NAMES | {"python.exe", "pythonw.exe"}

_used_lock = threading.Lock()
_used_nonces: dict[str, float] = {}


class ApprovalError(ValueError):
    pass


def hash_material(kind: str, args: dict, screen: list, out: str) -> str:
    """Hash the command, its arguments, the resolved screen points, and --out.

    Image coordinates are not enough: last_shot.json can be replaced before
    the click runs. The hash binds the physical screen points shown to the user.
    """
    blob = json.dumps(
        {"args": args, "kind": kind, "out": out or "", "screen": screen},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def build_payload(
    kind: str,
    args: dict,
    summary: str,
    timeout: float,
    *,
    screen: list | None = None,
    out: str = "",
) -> dict:
    ttl = min(max(0.0, float(timeout)), APPROVAL_TTL)
    now = time.time()
    points = [list(point) for point in (screen or [])]
    payload = {
        "v": 1,
        "id": uuid.uuid4().hex[:12],
        "nonce": secrets.token_hex(16),
        "kind": kind,
        "args": args,
        "summary": summary,
        "screen": points,
        "out": out or "",
        "action_hash": hash_material(kind, args, points, out or ""),
        "exp": now + ttl,
    }
    _check_payload(payload, now)
    return payload


def _check_payload(payload: dict, now: float) -> None:
    if not isinstance(payload, dict):
        raise ApprovalError("approval request was not valid")
    if payload.get("v") != 1:
        raise ApprovalError("approval request was not valid")
    if not _ID.fullmatch(str(payload.get("id") or "")):
        raise ApprovalError("approval request was not valid")
    if not _NONCE.fullmatch(str(payload.get("nonce") or "")):
        raise ApprovalError("approval request was not valid")
    kind = payload.get("kind")
    args = payload.get("args")
    if not isinstance(kind, str) or not isinstance(args, dict):
        raise ApprovalError("approval request was not valid")
    screen = payload.get("screen")
    if not isinstance(screen, list) or not isinstance(payload.get("out"), str):
        raise ApprovalError("approval request was not valid")
    digest = str(payload.get("action_hash") or "")
    if not _HASH.fullmatch(digest) or digest != hash_material(kind, args, screen, payload.get("out") or ""):
        raise ApprovalError("action hash does not match the action")
    try:
        exp = float(payload.get("exp"))
    except (TypeError, ValueError):
        raise ApprovalError("approval request was not valid") from None
    if exp <= now or exp > now + APPROVAL_TTL + 1:
        raise ApprovalError("approval expiry is not allowed")
    if not isinstance(payload.get("summary"), str):
        raise ApprovalError("approval request was not valid")


def verify_grant(payload: dict, response: Any, now: float | None = None) -> tuple[bool, str]:
    """Accept a response only when it is this request, unexpired, and unused."""
    now = time.time() if now is None else now
    if not isinstance(response, dict):
        return False, "refused: no approval before the timeout"
    if response.get("v") != 1:
        return False, "refused: approval response was not valid"
    if response.get("id") != payload.get("id") or response.get("nonce") != payload.get("nonce"):
        return False, "refused: approval does not match this request"
    if response.get("action_hash") != payload.get("action_hash"):
        return False, "refused: approval does not match this action"
    try:
        exp = float(payload.get("exp"))
    except (TypeError, ValueError):
        return False, "refused: approval expired"
    if now > exp:
        return False, "refused: approval expired"
    if response.get("approved") is not True:
        note = str(response.get("note") or "denied")
        return False, note
    if not consume_once(str(payload["nonce"]), exp, now):
        return False, "refused: approval was already used"
    return True, "approved"


def consume_once(nonce: str, exp: float, now: float | None = None) -> bool:
    """True the first time this nonce is accepted. Later calls are refused."""
    now = time.time() if now is None else now
    with _used_lock:
        expired = [key for key, until in _used_nonces.items() if until < now]
        for key in expired:
            _used_nonces.pop(key, None)
        if nonce in _used_nonces:
            return False
        _used_nonces[nonce] = exp
        return True


def request(
    kind: str,
    args: dict,
    summary: str,
    timeout: float,
    *,
    screen: list | None = None,
    out: str = "",
) -> tuple[bool, str]:
    """Ask the open window. approve_each in a file is never consulted."""
    try:
        payload = build_payload(kind, args, summary, timeout, screen=screen, out=out)
        response = transact(payload, max(0.0, min(float(timeout), APPROVAL_TTL)))
    except ApprovalError as exc:
        return False, f"refused: {exc}"
    return verify_grant(payload, response)


def transact(payload: dict, timeout: float) -> dict | None:
    """Send one request to the window and return its response."""
    if not sys.platform.startswith("win"):
        raise ApprovalError("the Interface window is not accepting approvals")
    return pipe_transact(payload, timeout)


def refusal(payload: dict, note: str) -> dict:
    return {
        "v": 1,
        "id": payload.get("id"),
        "nonce": payload.get("nonce"),
        "action_hash": payload.get("action_hash"),
        "approved": False,
        "note": note,
    }


@dataclass
class _Item:
    payload: dict
    event: threading.Event = field(default_factory=threading.Event)
    result: dict | None = None
    spent: bool = False

    @property
    def nonce(self) -> str:
        return str(self.payload["nonce"])

    @property
    def exp(self) -> float:
        return float(self.payload["exp"])


class ApprovalOffice:
    """In-memory queue owned by the window. Decisions never touch the disk."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: dict[str, _Item] = {}
        self._order: list[str] = []
        # Set only by the GUI. A forged control.json cannot change these.
        self.approve_each = True
        self.hello_opt_out = False
        self.hwnd = 0
        self.hello_note = ""
        self.killed = False
        self.paused = False
        self.pipe_down = ""

    def submit(self, payload: dict, now: float | None = None) -> None:
        now = time.time() if now is None else now
        _check_payload(payload, now)
        nonce = str(payload["nonce"])
        with self._lock:
            current = self._items.get(nonce)
            if current is not None:
                raise ApprovalError("approval was already used")
            self._items[nonce] = _Item(payload=dict(payload))
            self._order.append(nonce)

    def pending(self, now: float | None = None) -> list[dict]:
        now = time.time() if now is None else now
        with self._lock:
            out = []
            for nonce in self._order:
                item = self._items.get(nonce)
                if item is None or item.spent or item.exp <= now:
                    continue
                out.append(dict(item.payload))
            return out

    def decide(self, nonce: str, approved: bool, note: str, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        with self._lock:
            item = self._items.get(nonce)
            if item is None or item.spent:
                return False
            item.spent = True
            if item.exp <= now:
                item.result = refusal(item.payload, "refused: approval expired")
                item.event.set()
                return False
            item.result = {
                "v": 1,
                "id": item.payload["id"],
                "nonce": item.nonce,
                "action_hash": item.payload["action_hash"],
                "approved": bool(approved),
                "note": note,
            }
            item.event.set()
            return True

    def cancel_all(self, note: str) -> None:
        with self._lock:
            for item in self._items.values():
                if item.spent:
                    continue
                item.spent = True
                item.result = refusal(item.payload, note)
                item.event.set()

    def try_result(self, nonce: str) -> dict | None:
        with self._lock:
            item = self._items.get(nonce)
            if item is None or not item.event.is_set():
                return None
            return dict(item.result) if item.result else None

    def wait_result(self, nonce: str, deadline: float) -> dict | None:
        with self._lock:
            item = self._items.get(nonce)
        if item is None:
            return None
        item.event.wait(max(0.0, deadline - time.time()))
        return self.try_result(nonce)


def session_block(office: ApprovalOffice) -> str | None:
    """Why the GUI must refuse. killed and paused are the window's memory, not control.json."""
    from . import state

    if not state.Heartbeat.load().alive():
        return "refused: the Interface window is not open on this PC"
    if office.killed:
        return "refused: the Interface kill switch is on (the user must re-arm it)"
    if office.paused:
        return "refused: Interface is paused by the user"
    return None


def wait_for_decision(office: ApprovalOffice, payload: dict, timeout: float) -> dict | None:
    """Used by the in-process tests and by a caller that shares the office."""
    deadline = time.time() + max(0.0, timeout)
    while time.time() < deadline and time.time() <= float(payload["exp"]):
        why = session_block(office)
        if why:
            return refusal(payload, why)
        found = office.try_result(str(payload["nonce"]))
        if found is not None:
            return found
        time.sleep(0.05)
    return None


def image_matches_install(peer: str, executable: str, *, frozen: bool) -> bool:
    """True when `peer` is this program or a known binary of this install.

    A symlink or junction in the peer path is refused. Another directory is
    refused, including a copy that merely reuses the file name.
    """
    if not peer or not executable:
        return False
    from .state import plain_path

    peer_abs = os.path.abspath(peer)
    peer_real = os.path.realpath(peer)
    # realpath may add a \\?\ prefix on Windows. That is not an escape.
    if plain_path(peer_abs) != plain_path(peer_real):
        return False
    exe_real = plain_path(os.path.realpath(executable))
    peer_key = plain_path(peer_real)
    if peer_key == exe_real:
        return True
    if os.path.dirname(peer_key) != os.path.dirname(exe_real):
        return False
    allowed = _DEV_NAMES if not frozen else _INSTALL_NAMES
    return os.path.basename(peer_key) in allowed


def server_image_matches(peer: str, executable: str, *, frozen: bool) -> bool:
    """The approval server is the Interface window, not interface-cli and not another folder."""
    if not image_matches_install(peer, executable, frozen=False if not frozen else True):
        return False
    from .state import plain_path

    name = os.path.basename(plain_path(os.path.realpath(peer))).casefold()
    if frozen:
        return name == "interface.exe"
    return name in {"interface.exe", "python.exe", "pythonw.exe"}


def server_matches(
    image: str,
    server_sid: str,
    server_session: int,
    our_sid: str,
    our_session: int,
    executable: str,
    *,
    frozen: bool,
) -> bool:
    """Client check: the pipe server is this install's window, same user, same session."""
    from .account import SID_RE

    if not SID_RE.fullmatch(server_sid or "") or server_sid != our_sid:
        return False
    if int(server_session) != int(our_session):
        return False
    return server_image_matches(image, executable, frozen=frozen)


def signature_allows(path: str) -> bool:
    """Reject a broken Authenticode signature. Unsigned files still need the path check.

    On non-Windows there is no Authenticode store; the path check stands alone.
    """
    if not sys.platform.startswith("win"):
        return True
    status = _win_verify_trust(path)
    if status == 0:
        return True
    if (status & 0xFFFFFFFF) == 0x800B0100:  # TRUST_E_NOSIGNATURE
        return True
    return False


def peer_image_allowed(path: str) -> bool:
    frozen = bool(getattr(sys, "frozen", False))
    return image_matches_install(path, sys.executable, frozen=frozen) and signature_allows(path)


class PipeServer:
    """Window side of the approval pipe. One connection, one decision."""

    def __init__(self, office: ApprovalOffice) -> None:
        self.office = office
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="interface-approval-pipe", daemon=True)

    def start(self) -> None:
        if not sys.platform.startswith("win"):
            raise ApprovalError("the approval pipe is only available on Windows")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.office.cancel_all("refused: Interface closed")
        try:
            _wake_pipe()
        except Exception:
            pass

    def _loop(self) -> None:
        try:
            handle, release = _open_server_pipe()
        except ApprovalError as exc:
            _log_pipe(exc)
            self.office.pipe_down = str(exc)
            return
        if not handle:
            self.office.pipe_down = "the approval pipe did not start"
            return
        try:
            def stop() -> bool:
                return self._stop.is_set()

            def connect(pipe) -> bool:
                if _connect(pipe):
                    return True
                if not self._stop.is_set():
                    time.sleep(0.05)
                return False

            def serve(pipe) -> None:
                self._serve_one(pipe)

            # A dead client or a bad frame is one session. It must not set pipe_down.
            run_pipe_sessions(handle, stop, connect, serve, _recycle_pipe, on_error=_log_pipe)
        except Exception as exc:
            _log_pipe(exc)
            self.office.pipe_down = str(exc)
        finally:
            _close_pipe(handle)
            release()
        if not self._stop.is_set() and not self.office.pipe_down:
            self.office.pipe_down = "the approval pipe stopped"

    def _serve_one(self, handle) -> None:
        if not _peer_is_this_install(handle):
            _log_pipe(ApprovalError("refused a pipe client that is not this Interface install"))
            return
        raw = _read_frame(handle)
        if not raw:
            return
        payload: dict = {}
        try:
            loaded = json.loads(raw.decode("utf-8"))
            if not isinstance(loaded, dict):
                raise ApprovalError("approval request was not valid")
            payload = loaded
            self.office.submit(payload)
        except (ApprovalError, json.JSONDecodeError, UnicodeError) as exc:
            _log_pipe(exc)
            note = str(exc) if isinstance(exc, ApprovalError) else "approval request was not valid"
            _write_frame(handle, refusal(payload, f"refused: {note}"))
            return
        if not settle(self.office, payload):
            result = self.office.wait_result(str(payload["nonce"]), float(payload["exp"]))
        else:
            result = self.office.try_result(str(payload["nonce"]))
        if result is None:
            result = refusal(payload, "refused: approval expired")
        _write_frame(handle, result)


def pipe_transact(payload: dict, timeout: float) -> dict | None:
    from . import state

    deadline = time.time() + max(0.0, timeout)
    name = _pipe_name()
    handle = _open_client_pipe(name, timeout)
    closed = False

    def close() -> None:
        nonlocal closed
        if closed:
            return
        closed = True
        _close_pipe(handle)

    try:
        _write_frame(handle, payload)
        box: dict[str, Any] = {}

        def reader() -> None:
            try:
                box["raw"] = _read_client_frame(handle)
            except Exception as exc:
                box["err"] = exc

        thread = threading.Thread(target=reader, daemon=True)
        thread.start()
        while thread.is_alive() and time.time() < deadline:
            why = state.gate(state.Control.load(), state.Heartbeat.load())
            if why:
                close()
                return refusal(payload, why)
            thread.join(0.05)
        raw = box.get("raw")
        if not raw:
            raise ApprovalError("the Interface window is not accepting approvals")
        response = json.loads(raw.decode("utf-8"))
        if not isinstance(response, dict):
            raise ApprovalError("approval response was not valid")
        return response
    finally:
        close()


def _pipe_name() -> str:
    sid = _current_user_sid()
    if not _SID.fullmatch(sid or ""):
        raise ApprovalError("could not identify the current user for the approval pipe")
    return "\\\\.\\pipe\\Interface.approval." + sid


def _pack(obj: dict) -> bytes:
    data = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if not data or len(data) > MAX_MESSAGE:
        raise ApprovalError("approval message is too large")
    return struct.pack("<I", len(data)) + data


def _win_libs():
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    return ctypes, wintypes, kernel32, advapi


def _open_server_pipe():
    ctypes, wintypes, kernel32, advapi = _win_libs()
    sd = ctypes.c_void_p()
    advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD),
    ]
    advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    from .account import AccountError, pipe_sddl

    try:
        sddl = pipe_sddl()
    except AccountError as exc:
        raise ApprovalError("could not identify the current user for the approval pipe") from exc
    if not advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(sd), None):
        raise ApprovalError("could not lock the approval pipe to this user")

    class SECURITY_ATTRIBUTES(ctypes.Structure):
        _fields_ = [
            ("nLength", wintypes.DWORD),
            ("lpSecurityDescriptor", ctypes.c_void_p),
            ("bInheritHandle", wintypes.BOOL),
        ]

    sa = SECURITY_ATTRIBUTES()
    sa.nLength = ctypes.sizeof(sa)
    sa.lpSecurityDescriptor = sd
    sa.bInheritHandle = False
    kernel32.CreateNamedPipeW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(SECURITY_ATTRIBUTES),
    ]
    kernel32.CreateNamedPipeW.restype = wintypes.HANDLE
    handle = kernel32.CreateNamedPipeW(
        _pipe_name(), PIPE_OPEN_MODE, PIPE_MODE, PIPE_MAX_INSTANCES, MAX_MESSAGE, MAX_MESSAGE, 0, ctypes.byref(sa),
    )
    kernel32.LocalFree(sd)
    if not handle or handle == ctypes.c_void_p(-1).value:
        err = int(ctypes.get_last_error())
        if err in _PIPE_TAKEN:
            raise ApprovalError("the approval pipe name is already taken; refusing to attach to it")
        raise ApprovalError(f"could not create the approval pipe ({err})")
    return handle, lambda: None


def named_pipe_connect_action(ok: bool, err: int) -> str:
    """What to do after ConnectNamedPipe.

    ``connected`` — the call succeeded, or error 535 (ERROR_PIPE_CONNECTED)
    because the client arrived first.
    ``disconnect`` — error 232 (ERROR_NO_DATA). The client connected and left
    before this listen. DisconnectNamedPipe is required; otherwise the next
    ConnectNamedPipe returns 232 immediately and the server spins.
    ``wait`` — no client yet, or some other failure. Try again.
    """
    if ok or int(err or 0) == ERROR_PIPE_CONNECTED:
        return "connected"
    if int(err or 0) == ERROR_NO_DATA:
        return "disconnect"
    return "wait"


def apply_connect(ok: bool, err: int, disconnect) -> bool:
    """Apply ``named_pipe_connect_action``. True when a client is connected."""
    action = named_pipe_connect_action(ok, err)
    if action == "disconnect":
        disconnect()
        return False
    return action == "connected"


def _connect(handle) -> bool:
    ctypes, wintypes, kernel32, _advapi = _win_libs()
    kernel32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    kernel32.ConnectNamedPipe.restype = wintypes.BOOL
    kernel32.DisconnectNamedPipe.argtypes = [wintypes.HANDLE]
    kernel32.DisconnectNamedPipe.restype = wintypes.BOOL
    ok = bool(kernel32.ConnectNamedPipe(handle, None))
    err = 0 if ok else int(ctypes.get_last_error())
    return apply_connect(ok, err, lambda: kernel32.DisconnectNamedPipe(handle))


def _peer_is_this_install(handle) -> bool:
    ctypes, wintypes, kernel32, _advapi = _win_libs()
    pid = wintypes.DWORD()
    kernel32.GetNamedPipeClientProcessId.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetNamedPipeClientProcessId.restype = wintypes.BOOL
    if not kernel32.GetNamedPipeClientProcessId(handle, ctypes.byref(pid)) or not pid.value:
        return False
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    process = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        return False
    try:
        size = wintypes.DWORD(32768)
        buf = ctypes.create_unicode_buffer(size.value)
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        if not kernel32.QueryFullProcessImageNameW(process, 0, buf, ctypes.byref(size)):
            return False
        return peer_image_allowed(buf.value)
    finally:
        kernel32.CloseHandle(process)


def _server_is_this_window(handle) -> bool:
    """Client side: the process that created the pipe is this install's window."""
    ctypes, wintypes, kernel32, advapi = _win_libs()
    pid = wintypes.DWORD()
    kernel32.GetNamedPipeServerProcessId.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetNamedPipeServerProcessId.restype = wintypes.BOOL
    if not kernel32.GetNamedPipeServerProcessId(handle, ctypes.byref(pid)) or not pid.value:
        return False
    our_pid = wintypes.DWORD()
    kernel32.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    kernel32.ProcessIdToSessionId.restype = wintypes.BOOL
    server_session = wintypes.DWORD()
    our_session = wintypes.DWORD()
    if not kernel32.ProcessIdToSessionId(pid, ctypes.byref(server_session)):
        return False
    if not kernel32.ProcessIdToSessionId(kernel32.GetCurrentProcessId(), ctypes.byref(our_session)):
        return False
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    process = kernel32.OpenProcess(0x1000 | 0x0400, False, pid.value)
    if not process:
        return False
    try:
        size = wintypes.DWORD(32768)
        buf = ctypes.create_unicode_buffer(size.value)
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        if not kernel32.QueryFullProcessImageNameW(process, 0, buf, ctypes.byref(size)):
            return False
        sid = _process_sid(process, advapi, kernel32)
        return server_matches(
            buf.value,
            sid,
            int(server_session.value),
            _current_user_sid(),
            int(our_session.value),
            sys.executable,
            frozen=bool(getattr(sys, "frozen", False)),
        )
    finally:
        kernel32.CloseHandle(process)


def _process_sid(process, advapi, kernel32) -> str:
    import ctypes
    from ctypes import wintypes

    token = wintypes.HANDLE()
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi.OpenProcessToken.restype = wintypes.BOOL
    if not advapi.OpenProcessToken(process, 0x0008, ctypes.byref(token)):
        return ""
    try:
        needed = wintypes.DWORD()
        advapi.GetTokenInformation.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
        ]
        advapi.GetTokenInformation.restype = wintypes.BOOL
        advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(needed))
        if not needed.value:
            return ""
        buf = ctypes.create_string_buffer(needed.value)
        if not advapi.GetTokenInformation(token, 1, buf, needed, ctypes.byref(needed)):
            return ""
        sid_ptr = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
        raw = ctypes.c_void_p()
        advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        advapi.ConvertSidToStringSidW.restype = wintypes.BOOL
        if not advapi.ConvertSidToStringSidW(sid_ptr, ctypes.byref(raw)) or not raw:
            return ""
        try:
            return ctypes.wstring_at(raw) or ""
        finally:
            kernel32.LocalFree(raw)
    finally:
        kernel32.CloseHandle(token)


def _open_client_pipe(name: str, timeout: float):
    ctypes, wintypes, kernel32, _advapi = _win_libs()
    kernel32.WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    kernel32.WaitNamedPipeW.restype = wintypes.BOOL
    kernel32.WaitNamedPipeW(name, max(1, int(timeout * 1000)))
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    handle = kernel32.CreateFileW(name, 0x80000000 | 0x40000000, 0, None, 3, CLIENT_OPEN_FLAGS, None)
    if not handle or handle == ctypes.c_void_p(-1).value:
        raise ApprovalError("the Interface window is not accepting approvals")
    if not _server_is_this_window(handle):
        _close_pipe(handle)
        raise ApprovalError("the approval pipe is not owned by this Interface window")
    return handle


def read_framed_message(read_chunk) -> bytes:
    """Reassemble one length-prefixed pipe message.

    Message mode returns ERROR_MORE_DATA (234) when ReadFile's buffer is shorter
    than the message. The bytes already copied are valid and the rest follows.
    Buffering stops at ``FRAME_CAP`` (the length prefix plus ``MAX_MESSAGE``).
    Bytes after that frame are refused, not ignored.
    ``read_chunk`` returns ``(data, winerror)``.
    """
    blob = bytearray()
    while True:
        if len(blob) > FRAME_CAP:
            raise ApprovalError("approval message is too large")
        data, err = read_chunk()
        err = int(err or 0)
        if data:
            if len(blob) + len(data) > FRAME_CAP:
                raise ApprovalError("approval message is too large")
            blob += data
        if err == ERROR_MORE_DATA:
            continue
        break
    if len(blob) < 4:
        return b""
    (size,) = struct.unpack_from("<I", blob, 0)
    if size <= 0 or size > MAX_MESSAGE:
        raise ApprovalError("approval message is too large")
    if len(blob) < 4 + size:
        return b""
    if len(blob) != 4 + size:
        raise ApprovalError("approval message had trailing bytes")
    return bytes(blob[4:4 + size])


def read_byte_frame(read_some) -> bytes:
    """Read one frame from a byte-mode pipe.

    The client's handle starts in byte mode, so a short ReadFile is not the end
    of the frame. ``read_some(count)`` returns at most ``count`` bytes, or
    empty when the peer has closed. A chunk longer than requested is trailing
    data and is refused.
    """
    def take(count: int) -> bytes:
        got = bytearray()
        while len(got) < count:
            chunk = read_some(count - len(got))
            if not chunk:
                return bytes(got)
            if len(chunk) > count - len(got):
                raise ApprovalError("approval message had trailing bytes")
            got += chunk
        return bytes(got)

    header = take(4)
    if len(header) != 4:
        return b""
    (size,) = struct.unpack("<I", header)
    if size <= 0 or size > MAX_MESSAGE:
        raise ApprovalError("approval message is too large")
    body = take(size)
    if len(body) != size:
        return b""
    return body


def run_pipe_sessions(handle, stop, connect, serve, recycle, on_error=None) -> int:
    """Serve requests on one pipe handle. CreateNamedPipe is the caller's job, once.

    Each connection ends with recycle (flush + disconnect), not close.
    A failure inside one session is logged and the loop continues. That is a
    gone client or a bad request, not a dead pipe.
    """
    served = 0
    while not stop():
        if not connect(handle):
            if stop():
                break
            continue
        try:
            serve(handle)
            served += 1
        except Exception as exc:
            if on_error is not None:
                on_error(exc)
        finally:
            try:
                recycle(handle)
            except Exception as exc:
                if on_error is not None:
                    on_error(exc)
    return served


def _read_frame(handle) -> bytes:
    ctypes, wintypes, kernel32, _advapi = _win_libs()
    kernel32.ReadFile.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
    ]
    kernel32.ReadFile.restype = wintypes.BOOL

    def read_chunk():
        buf = ctypes.create_string_buffer(MAX_MESSAGE + 4)
        got = wintypes.DWORD()
        ok = kernel32.ReadFile(handle, buf, len(buf), ctypes.byref(got), None)
        err = 0 if ok else int(ctypes.get_last_error())
        return bytes(buf.raw[: int(got.value)]), err

    return read_framed_message(read_chunk)


def _read_client_frame(handle) -> bytes:
    """Byte-mode read of one reply. A short ReadFile is not a failed frame."""
    ctypes, wintypes, kernel32, _advapi = _win_libs()
    kernel32.ReadFile.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
    ]
    kernel32.ReadFile.restype = wintypes.BOOL

    def read_some(count: int) -> bytes:
        buf = ctypes.create_string_buffer(count)
        got = wintypes.DWORD()
        kernel32.ReadFile(handle, buf, count, ctypes.byref(got), None)
        n = int(got.value)
        if n <= 0:
            return b""
        return bytes(buf.raw[:n])

    return read_byte_frame(read_some)


def _write_frame(handle, obj: dict) -> None:
    ctypes, wintypes, kernel32, _advapi = _win_libs()
    data = _pack(obj)
    wrote = wintypes.DWORD()
    kernel32.WriteFile.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
    ]
    kernel32.WriteFile.restype = wintypes.BOOL
    buf = ctypes.create_string_buffer(data)
    if not kernel32.WriteFile(handle, buf, len(data), ctypes.byref(wrote), None) or wrote.value != len(data):
        raise ApprovalError("the Interface window is not accepting approvals")


def _recycle_pipe(handle) -> None:
    """Flush the reply, then disconnect so the same server handle can accept again."""
    if not handle:
        return
    _ctypes, wintypes, kernel32, _advapi = _win_libs()
    kernel32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
    kernel32.FlushFileBuffers.restype = wintypes.BOOL
    kernel32.FlushFileBuffers(handle)
    kernel32.DisconnectNamedPipe(handle)


def _close_pipe(handle) -> None:
    if not handle:
        return
    try:
        _ctypes, _wintypes, kernel32, _advapi = _win_libs()
        kernel32.DisconnectNamedPipe(handle)
        kernel32.CloseHandle(handle)
    except Exception:
        pass


def _wake_pipe() -> None:
    handle = _open_client_pipe(_pipe_name(), 0.2)
    _close_pipe(handle)


def _current_user_sid() -> str:
    from .account import AccountError, current_user_sid

    try:
        return current_user_sid()
    except AccountError:
        return ""


def _log_pipe(exc: BaseException) -> None:
    try:
        from . import state

        state.log_event("approval", "error", f"{type(exc).__name__}: {exc}")
    except Exception:
        pass


def settle(office: ApprovalOffice, payload: dict) -> bool:
    """Decide a request that does not need an Approve click. True when decided.

    approve_each lives on the office, which only the GUI sets. A file cannot
    skip this. Hello-gated kinds still verify, then gate() is read again.
    """
    from . import hello

    kind = str(payload.get("kind") or "")
    nonce = str(payload["nonce"])
    if office.approve_each:
        return False
    if hello.needs_hello(kind) and not office.hello_opt_out:
        try:
            hello.confirm_for_window(int(getattr(office, "hwnd", 0) or 0), str(payload.get("summary") or kind))
        except hello.HelloAPIError as exc:
            office.hello_note = str(exc)
            office.decide(nonce, False, f"refused: {exc}")
            return True
        except hello.HelloUnavailable as exc:
            office.hello_note = str(exc)
            office.decide(nonce, False, f"refused: {exc}")
            return True
        except hello.HelloError as exc:
            office.decide(nonce, False, f"refused: {exc}")
            return True
        why = session_block(office)
        office.decide(nonce, why is None, why or "approved")
        return True
    why = session_block(office)
    office.decide(nonce, why is None, why or "approved")
    return True


def _win_verify_trust(path: str) -> int:
    """Return the WinVerifyTrust status, or a failure code if the API cannot run."""
    import ctypes
    from ctypes import wintypes

    try:
        wintrust = ctypes.WinDLL("wintrust", use_last_error=True)
    except OSError:
        return 0x800B0004

    class WINTRUST_FILE_INFO(ctypes.Structure):
        _fields_ = [
            ("cbStruct", wintypes.DWORD),
            ("pcwszFilePath", wintypes.LPCWSTR),
            ("hFile", wintypes.HANDLE),
            ("pgKnownSubject", ctypes.c_void_p),
        ]

    class WINTRUST_DATA(ctypes.Structure):
        _fields_ = [
            ("cbStruct", wintypes.DWORD),
            ("pPolicyCallbackData", ctypes.c_void_p),
            ("pSIPClientData", ctypes.c_void_p),
            ("dwUIChoice", wintypes.DWORD),
            ("fdwRevocationChecks", wintypes.DWORD),
            ("dwUnionChoice", wintypes.DWORD),
            ("pFile", ctypes.c_void_p),
            ("dwStateAction", wintypes.DWORD),
            ("hWVTStateData", wintypes.HANDLE),
            ("pwszURLReference", wintypes.LPCWSTR),
            ("dwProvFlags", wintypes.DWORD),
            ("dwUIContext", wintypes.DWORD),
            ("pSignatureSettings", ctypes.c_void_p),
        ]

    info = WINTRUST_FILE_INFO()
    info.cbStruct = ctypes.sizeof(info)
    info.pcwszFilePath = path
    data = WINTRUST_DATA()
    data.cbStruct = ctypes.sizeof(data)
    data.dwUIChoice = 2  # WTD_UI_NONE
    data.fdwRevocationChecks = 0
    data.dwUnionChoice = 1  # WTD_CHOICE_FILE
    data.pFile = ctypes.addressof(info)
    data.dwStateAction = 1  # WTD_STATEACTION_VERIFY
    action = _trust_guid()
    wintrust.WinVerifyTrust.argtypes = [wintypes.HWND, ctypes.c_void_p, ctypes.c_void_p]
    wintrust.WinVerifyTrust.restype = wintypes.LONG
    status = int(wintrust.WinVerifyTrust(None, ctypes.byref(action), ctypes.byref(data)))
    data.dwStateAction = 2  # WTD_STATEACTION_CLOSE
    wintrust.WinVerifyTrust(None, ctypes.byref(action), ctypes.byref(data))
    return status & 0xFFFFFFFF


def _trust_guid():
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    value = GUID()
    ctypes.memmove(ctypes.byref(value), uuid.UUID("00aac56b-cd44-11d0-8cc2-00c04fc295ee").bytes_le, 16)
    return value
