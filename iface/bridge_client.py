"""Grok Bot (bridge) provider: a file mailbox instead of an HTTP API.

A client app writes each model request (text plus any screenshot) into the
Interface bridge folder and waits. Grok Bot, running one approved shell command at a
time on this PC, reads it with `interface-cli bridge pull` and answers with
`interface-cli bridge reply`. Nothing listens on the network. No key is used
or stored. The Interface window has to be open, and its kill switch ends a
waiting request at once.
"""
from __future__ import annotations

import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Callable

BRIDGE_ID = re.compile(r"^[0-9a-f]{12}$")

from .media import attachments_of

MODEL_NAME = "grok-bot"
MIN_WAIT = 900.0  # a human-approved round trip can take minutes
POLL = 0.25


def _iface():
    from iface import state

    return state


def bridge_dir() -> Path:
    return _iface().home() / "bridge"


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text") or ""))
        return "\n".join(parts)
    return "" if content is None else str(content)


def request_kind(messages: list[dict]) -> str:
    """hands = one hands_on step, plan = the hands_on plan, chat = everything else."""
    from .hands import HANDS_SYS, PLAN_SYS

    system = next((_text(m.get("content")) for m in messages if m.get("role") == "system"), "")
    if system.strip() == HANDS_SYS.strip():
        return "hands"
    if system.strip() == PLAN_SYS.strip():
        return "plan"
    return "chat"


def build_request(rid: str, messages: list[dict], tools: list[dict] | None, folder: Path) -> dict:
    out_msgs: list[dict] = []
    n = 0
    for m in messages:
        images: list[str] = []
        for att in attachments_of(m):
            src = Path(str(att.get("path") or ""))
            if not src.is_file():
                continue
            n += 1
            dest = folder / f"{rid}-img{n}{src.suffix.lower() or '.png'}"
            shutil.copyfile(src, dest)
            images.append(str(dest))
        entry: dict[str, Any] = {"role": m.get("role"), "content": _text(m.get("content"))}
        if images:
            entry["images"] = images
        if m.get("tool_calls"):
            entry["tool_calls"] = m.get("tool_calls")
        out_msgs.append(entry)
    names = [((t.get("function") or {}).get("name")) for t in (tools or [])]
    return {
        "id": rid,
        "ts": time.time(),
        "kind": request_kind(messages),
        "messages": out_msgs,
        "tools": [n for n in names if n],
        "reply_format": (
            "one JSON action object, exactly as the system prompt says"
            if request_kind(messages) == "hands"
            else "plain text; to call a tool reply ONLY {\"name\":\"TOOL\",\"arguments\":{...}}"
        ),
    }


def valid_bridge_id(rid: str) -> bool:
    return bool(BRIDGE_ID.fullmatch(rid or ""))


def _cleanup(folder: Path, rid: str) -> None:
    if not valid_bridge_id(rid):
        return
    for p in folder.glob(f"{rid}*"):
        try:
            p.unlink()
        except OSError:
            pass
    for name in (f"req-{rid}.json", f"reply-{rid}.json"):
        try:
            (folder / name).unlink()
        except FileNotFoundError:
            pass


def ask(
    messages: list[dict],
    *,
    tools: list[dict] | None = None,
    timeout: float = 600,
    should_cancel: Callable[[], bool] | None = None,
) -> str:
    st = _iface()
    why = st.gate(st.Control.load(), st.Heartbeat.load())
    if why:
        raise RuntimeError("Grok Bot (bridge): " + why.replace("refused: ", ""))
    folder = bridge_dir()
    rid = uuid.uuid4().hex[:12]
    req = build_request(rid, messages, tools, folder)
    st.write_json(folder / f"req-{rid}.json", req)
    st.log_event("bridge", "waiting", f"{req['kind']} request {rid} for Grok Bot", {"id": rid})
    deadline = time.time() + max(float(timeout or 0), MIN_WAIT)
    try:
        while True:
            reply = st.read_json(folder / f"reply-{rid}.json")
            if isinstance(reply, dict):
                text = str(reply.get("text") or "")
                st.log_event("bridge", "answered", text, {"id": rid})
                return text
            if should_cancel and should_cancel():
                raise RuntimeError("cancelled")
            why = st.gate(st.Control.load(), st.Heartbeat.load())
            if why and "paused" not in why:  # paused waits; kill or a closed window ends it
                raise RuntimeError("Grok Bot (bridge): " + why.replace("refused: ", ""))
            if time.time() >= deadline:
                raise RuntimeError("Grok Bot (bridge): no reply before the timeout")
            time.sleep(POLL)
    finally:
        _cleanup(folder, rid)


def _result(text: str) -> dict[str, Any]:
    return {"message": {"role": "assistant", "content": text}, "prompt_eval_count": 0, "eval_count": 0}


def chat_once(messages, *, tools=None, options=None, timeout: float = 180, should_cancel=None) -> dict:
    del options
    return _result(ask(messages, tools=tools, timeout=timeout, should_cancel=should_cancel))


def chat_stream(
    messages,
    *,
    tools=None,
    options=None,
    timeout: float = 600,
    on_token=None,
    on_reasoning=None,
    should_cancel=None,
) -> dict:
    del options, on_reasoning
    text = ask(messages, tools=tools, timeout=timeout, should_cancel=should_cancel)
    if on_token and text:
        on_token(text)
    return _result(text)


# --- the Grok Bot side (used by interface-cli) ------------------------------


def submit_user_prompt(text: str) -> str:
    """Write a chat request the HUD prompt bar created. Does not wait."""
    cleaned = str(text or "").strip()
    if not cleaned:
        raise ValueError("prompt is empty")
    st = _iface()
    folder = bridge_dir()
    rid = uuid.uuid4().hex[:12]
    req = build_request(rid, [{"role": "user", "content": cleaned}], None, folder)
    st.write_json(folder / f"req-{rid}.json", req)
    st.log_event("bridge", "waiting", f"HUD prompt {rid}", {"id": rid})
    return rid


def read_reply(rid: str) -> str | None:
    if not valid_bridge_id(rid):
        return None
    data = _iface().read_json(bridge_dir() / f"reply-{rid}.json")
    if isinstance(data, dict):
        return str(data.get("text") or "")
    return None


def pending() -> list[dict]:
    st = _iface()
    out = []
    for p in sorted(bridge_dir().glob("req-*.json")):
        data = st.read_json(p)
        rid = str((data or {}).get("id") or "") if isinstance(data, dict) else ""
        if not valid_bridge_id(rid) or p.name != f"req-{rid}.json":
            continue
        if not (bridge_dir() / f"reply-{rid}.json").exists():
            out.append(data)
    out.sort(key=lambda d: float(d.get("ts") or 0))
    return out


def reply(rid: str, text: str) -> None:
    if not valid_bridge_id(rid):
        raise ValueError("bridge id must be 12 lowercase hex characters")
    st = _iface()
    folder = bridge_dir()
    if not (folder / f"req-{rid}.json").is_file():
        raise ValueError(f"no open bridge request {rid}")
    st.write_json(folder / f"reply-{rid}.json", {"id": rid, "text": text, "ts": time.time()})
