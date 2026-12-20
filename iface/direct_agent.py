"""Direct OpenAI-compatible Chat Completions agent for the HUD prompt.

Bridge mode still writes ``req-*.json`` for Grok Bot. Direct mode talks to
any ``/v1/chat/completions`` endpoint (xAI, OpenAI, Ollama, …) and runs a
short tool loop. Every desktop action goes through Interface's approval
pipe and action engine, so approve-each, Hello, Pause, Kill, and mouse
takeover still apply. The API key is never logged.
"""
from __future__ import annotations

import base64
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from . import actions, annotate, approvals, settings, state
from .batch import BatchError, collect_points, parse_steps, public_steps, run_batch, summarize as batch_summary

MAX_TURNS = 8
HTTP_TIMEOUT = 60.0
SCREENSHOT_MAX_WIDTH = 1280

SYSTEM_PROMPT = """You control this Windows PC through Interface tools.
Coordinates are pixels of the last screenshot. Take a screenshot after the desktop changes.
Keep replies short. Prefer one tool call at a time unless a batch is clearly safer.
Never try to approve your own actions. Stop when the user request is done.
"""

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "screenshot",
            "description": "Capture the desktop or one window. Returns image size and path.",
            "parameters": {
                "type": "object",
                "properties": {
                    "window": {"type": "string"},
                    "max_width": {"type": "integer"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_windows",
            "description": "List visible window titles.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "focus_window",
            "description": "Bring a window to the front by title substring.",
            "parameters": {
                "type": "object",
                "properties": {"title": {"type": "string"}},
                "required": ["title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "click",
            "description": "Click at screenshot x,y.",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "number"},
                    "y": {"type": "number"},
                    "button": {"type": "string"},
                },
                "required": ["x", "y"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "double_click",
            "description": "Double-click at screenshot x,y.",
            "parameters": {
                "type": "object",
                "properties": {"x": {"type": "number"}, "y": {"type": "number"}},
                "required": ["x", "y"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "type_text",
            "description": "Type text into the focused window.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "key",
            "description": "Press a key or chord, e.g. enter or ctrl+s.",
            "parameters": {
                "type": "object",
                "properties": {"keys": {"type": "string"}},
                "required": ["keys"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "scroll",
            "description": "Wheel notches; negative scrolls down.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dy": {"type": "integer"},
                    "x": {"type": "number"},
                    "y": {"type": "number"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_target",
            "description": "Open a URL or an app by name or path.",
            "parameters": {
                "type": "object",
                "properties": {"target": {"type": "string"}},
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "annotate",
            "description": "Draw a click-through overlay: circle, rect, arrow, point, or label.",
            "parameters": {
                "type": "object",
                "properties": {
                    "shape": {"type": "string"},
                    "x": {"type": "number"},
                    "y": {"type": "number"},
                    "x2": {"type": "number"},
                    "y2": {"type": "number"},
                    "text": {"type": "string"},
                    "radius": {"type": "number"},
                    "ttl": {"type": "number"},
                },
                "required": ["shape"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "batch",
            "description": "Run a short JSON array of steps after one approval.",
            "parameters": {
                "type": "object",
                "properties": {"steps": {"type": "array"}},
                "required": ["steps"],
            },
        },
    },
]


class DirectError(RuntimeError):
    pass


def completions_url(base_url: str) -> str:
    base = settings.normalize_base_url(base_url)
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


def models_url(base_url: str) -> str:
    base = settings.normalize_base_url(base_url)
    if base.endswith("/chat/completions"):
        base = base[: -len("/chat/completions")]
    return base.rstrip("/") + "/models"


def _headers(api_key: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def http_json(
    url: str,
    *,
    payload: dict | None = None,
    api_key: str = "",
    timeout: float = HTTP_TIMEOUT,
    method: str | None = None,
) -> dict[str, Any]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers=_headers(api_key),
        method=method or ("POST" if payload is not None else "GET"),
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")
        except Exception:
            body = ""
        raise DirectError(settings.redact(f"HTTP {exc.code}: {body or exc.reason}", api_key)) from None
    except Exception as exc:
        raise DirectError(settings.redact(f"connection failed: {exc}", api_key)) from None
    try:
        parsed = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        raise DirectError("the model endpoint did not return JSON") from None
    if not isinstance(parsed, dict):
        raise DirectError("the model endpoint returned an unexpected payload")
    return parsed


def test_connection(
    *,
    base_url: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    http: Callable[..., dict] | None = None,
) -> str:
    cfg = settings.load_settings()
    url = base_url or cfg["direct_base_url"]
    name = model or cfg["direct_model"]
    key = api_key if api_key is not None else settings.load_api_key()
    caller = http or http_json
    try:
        data = caller(models_url(url), api_key=key, timeout=15)
        models = data.get("data") if isinstance(data, dict) else None
        if isinstance(models, list) and models:
            return f"connected · {len(models)} model(s)"
        return "connected"
    except DirectError:
        payload = {
            "model": name,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 4,
        }
        data = caller(completions_url(url), payload=payload, api_key=key, timeout=20)
        if data.get("choices") or data.get("id") or data.get("model"):
            return "connected"
        raise DirectError("the endpoint answered but did not look like Chat Completions")


def _message_text(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text") or ""))
        return "\n".join(parts).strip()
    return ""


def _tool_calls(message: dict) -> list[dict]:
    calls = message.get("tool_calls") or []
    out = []
    if not isinstance(calls, list):
        return out
    for item in calls:
        if not isinstance(item, dict):
            continue
        fn = item.get("function") if isinstance(item.get("function"), dict) else {}
        name = str(fn.get("name") or item.get("name") or "").strip()
        raw_args = fn.get("arguments") if fn else item.get("arguments")
        if isinstance(raw_args, str):
            try:
                args = json.loads(raw_args) if raw_args.strip() else {}
            except json.JSONDecodeError:
                args = {}
        elif isinstance(raw_args, dict):
            args = raw_args
        else:
            args = {}
        if name:
            out.append({"id": str(item.get("id") or name), "name": name, "arguments": args})
    return out


def _cancel_check(extra: Callable[[], bool] | None = None) -> Callable[[], bool]:
    last = [0.0, False]

    def should_cancel() -> bool:
        if last[1]:
            return True
        if extra and extra():
            last[1] = True
            return True
        now = time.time()
        if now - last[0] <= 0.1:
            return last[1]
        last[0] = now
        control = state.Control.load()
        if control.killed or control.paused or not state.Heartbeat.load().alive():
            last[1] = True
        return last[1]

    return should_cancel


def _gate_why() -> str | None:
    why = state.gate(state.Control.load(), state.Heartbeat.load())
    return why


def _approve(kind: str, args: dict, summary: str, screen: list | None = None) -> None:
    approved, note = approvals.request(kind, args, summary, approvals.APPROVAL_TTL, screen=screen, out="")
    if not approved:
        raise DirectError(note if str(note).startswith("refused") else f"denied by the user: {note}")


def open_target(target: str) -> dict[str, Any]:
    text = str(target or "").strip()
    if not text:
        raise DirectError("open needs a URL or app name")
    if sys.platform != "win32":
        raise DirectError("opening a URL or app needs Windows")
    import ctypes
    from ctypes import wintypes

    shell32 = ctypes.windll.shell32
    shell32.ShellExecuteW.argtypes = [
        wintypes.HWND,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.c_int,
    ]
    shell32.ShellExecuteW.restype = wintypes.HINSTANCE
    result = int(shell32.ShellExecuteW(None, "open", text, None, None, 1) or 0)
    if result <= 32:
        raise DirectError(f"could not open {text!r}")
    return {"opened": text}


def execute_tool(
    name: str,
    arguments: dict | None = None,
    *,
    should_cancel: Callable[[], bool] | None = None,
    opener: Callable[[str], dict] | None = None,
) -> dict[str, Any]:
    """Run one tool through Interface's gate, approval pipe, and action engine."""
    args = dict(arguments or {})
    cancel = should_cancel or _cancel_check()
    if cancel():
        raise DirectError("refused: interrupted")
    why = _gate_why()
    if why:
        raise DirectError(why)
    tool = str(name or "").strip()

    if tool == "annotate":
        shape = str(args.get("shape") or "label")
        command = annotate.validate(shape, args)
        store = annotate.apply(command, shot=state.load_last_shot())
        return {"ok": True, "done": annotate.summarize(command), "count": len(store.get("items") or [])}

    if tool == "open_target":
        target = str(args.get("target") or args.get("url") or args.get("app") or "")
        summary = f"open {target}"
        _approve("open", {"target": target}, summary)
        if cancel():
            raise DirectError("refused: interrupted")
        return (opener or open_target)(target)

    if tool == "batch":
        try:
            steps = parse_steps(args.get("steps"))
        except BatchError as exc:
            raise DirectError(str(exc)) from None
        shot = state.load_last_shot()
        points = collect_points(steps, shot)
        summary = batch_summary(steps)
        payload = {"steps": public_steps(steps)}
        _approve("batch", payload, summary, screen=points)
        if cancel():
            raise DirectError("refused: interrupted")
        return run_batch(steps, should_cancel=cancel)

    kind_map = {
        "screenshot": "screenshot",
        "list_windows": "windows",
        "focus_window": "focus",
        "click": "click",
        "double_click": "click",
        "type_text": "type",
        "key": "key",
        "scroll": "scroll",
    }
    kind = kind_map.get(tool)
    if not kind:
        raise DirectError(f"unknown tool {tool!r}")
    raw = dict(args)
    if tool == "double_click":
        raw["double"] = True
    if tool == "focus_window":
        raw["title"] = args.get("title") or args.get("window") or ""
    if tool == "type_text":
        raw["text"] = args.get("text") or ""
    if tool == "screenshot":
        raw.setdefault("max_width", SCREENSHOT_MAX_WIDTH)
        raw.setdefault("include_overlay", False)
    cleaned = actions.validate(kind, raw)
    beat = state.Heartbeat.load()
    pts = actions.points_of(kind, cleaned, state.load_last_shot())
    actions.guard_self(kind, pts, beat, actions.foreground_hwnd())
    summary = actions.summarize(kind, cleaned)
    _approve(kind, cleaned, summary, screen=[list(p) for p in pts])
    if cancel():
        raise DirectError("refused: interrupted")
    why = _gate_why()
    if why:
        raise DirectError(why)
    return actions.run(kind, cleaned, should_cancel=cancel, out="", screen_points=pts)


def _image_part(path: str) -> dict[str, Any] | None:
    src = Path(path)
    if not src.is_file():
        return None
    blob = src.read_bytes()
    if not blob:
        return None
    b64 = base64.b64encode(blob).decode("ascii")
    suffix = src.suffix.lower().lstrip(".") or "png"
    mime = "image/jpeg" if suffix in {"jpg", "jpeg"} else "image/png"
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}


def _user_content(text: str, shot_path: str | None) -> Any:
    if not shot_path:
        return text
    image = _image_part(shot_path)
    if not image:
        return text
    return [{"type": "text", "text": text}, image]


def run_prompt(
    text: str,
    *,
    http: Callable[..., dict] | None = None,
    execute: Callable[..., dict] | None = None,
    capture_screenshot: Callable[[], dict] | None = None,
    should_cancel: Callable[[], bool] | None = None,
    on_status: Callable[[str], None] | None = None,
    max_turns: int = MAX_TURNS,
    config: dict | None = None,
    api_key: str | None = None,
) -> str:
    """Run one Direct API request. Returns the final short reply."""
    prompt = str(text or "").strip()
    if not prompt:
        raise DirectError("prompt is empty")
    cfg = dict(config or settings.load_settings())
    key = api_key if api_key is not None else settings.load_api_key()
    caller = http or http_json
    runner = execute or execute_tool
    cancel = _cancel_check(should_cancel)
    status = on_status or (lambda _s: None)

    def check() -> None:
        if cancel():
            raise DirectError("refused: interrupted")

    check()
    shot_path = ""
    if cfg.get("direct_screenshot", True):
        status("screenshot…")
        try:
            if capture_screenshot is not None:
                shot = capture_screenshot()
            else:
                shot = runner("screenshot", {"max_width": SCREENSHOT_MAX_WIDTH}, should_cancel=cancel)
            shot_path = str((shot or {}).get("path") or "")
        except Exception as exc:
            status(settings.redact(f"screenshot skipped: {exc}", key))

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": _user_content(prompt, shot_path or None)},
    ]
    url = completions_url(str(cfg.get("direct_base_url") or settings.DEFAULT_BASE_URL))
    model = str(cfg.get("direct_model") or settings.DEFAULT_MODEL)
    last_text = ""
    turns = max(1, min(int(max_turns or MAX_TURNS), MAX_TURNS))
    for turn in range(turns):
        check()
        status(f"thinking… ({turn + 1}/{turns})")
        payload = {
            "model": model,
            "messages": messages,
            "tools": TOOLS,
            "tool_choice": "auto",
        }
        data = caller(url, payload=payload, api_key=key, timeout=HTTP_TIMEOUT)
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise DirectError("the model returned no choices")
        message = (choices[0] or {}).get("message") or {}
        if not isinstance(message, dict):
            raise DirectError("the model returned an empty message")
        last_text = _message_text(message) or last_text
        calls = _tool_calls(message)
        messages.append(
            {
                "role": "assistant",
                "content": message.get("content") or "",
                "tool_calls": message.get("tool_calls") or [],
            }
        )
        if not calls:
            reply = last_text or "Done."
            status(reply)
            return reply
        for call in calls:
            check()
            status(f"{call['name']}…")
            try:
                result = runner(call["name"], call.get("arguments") or {}, should_cancel=cancel)
                body = json.dumps(result, default=str)
            except Exception as exc:
                body = json.dumps({"ok": False, "error": settings.redact(str(exc), key)})
                if "interrupted" in str(exc) or str(exc).startswith("refused"):
                    raise DirectError(str(exc)) from None
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": body[:8000],
                }
            )
            if call["name"] == "screenshot" and isinstance(result, dict) and result.get("path"):
                image = _image_part(str(result["path"]))
                if image:
                    messages.append({"role": "user", "content": [{"type": "text", "text": "Latest screenshot."}, image]})
    reply = last_text or "Stopped after the tool-step limit."
    status(reply)
    return reply


def route_prompt(text: str, *, routing: str | None = None) -> tuple[str, str]:
    """Return (mode, bridge request id or empty). Direct mode does not write a mailbox file."""
    mode = settings.normalize_routing(routing if routing is not None else settings.load_settings().get("routing"))
    if mode == "direct":
        return "direct", ""
    from .bridge_client import submit_user_prompt

    return "bridge", submit_user_prompt(text)
