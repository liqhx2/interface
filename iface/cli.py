"""interface-cli: one action per call, for Grok Bot's approved shell commands.

Every action is refused unless the Interface window is open, not paused, and
not killed. With approve-each on (the default), the window asks the user
before anything runs. Output is one JSON object on stdout.

Exit codes: 0 done, 1 bad input or error, 2 refused or denied.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from typing import Any

from . import actions, approvals, state
from .stdio import configure_stdio, emit_json

EXIT_OK, EXIT_ERR, EXIT_REFUSED, EXIT_TIMEOUT = 0, 1, 2, 3
LOCK_STALE = 180.0


def _read_text(ns: argparse.Namespace) -> str | None:
    if getattr(ns, "text_file", None):
        with open(ns.text_file, encoding="utf-8-sig") as fh:
            return fh.read()
    if getattr(ns, "stdin", False):
        return sys.stdin.read()
    return getattr(ns, "text", None)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="interface-cli", description="Grok Bot's one-step bridge to this desktop.")
    p.add_argument(
        "--approve-timeout",
        type=float,
        default=approvals.APPROVAL_TTL,
        help="seconds to wait for the user's approval (expires after 90 seconds)",
    )
    p.add_argument(
        "--speed",
        choices=("deliberate", "balanced", "fast"),
        default="",
        help="pace pointer moves, clicks, and typing for this call",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="window, pause, kill, and approve-each state")
    lg = sub.add_parser("log", help="recent actions")
    lg.add_argument("-n", type=int, default=20)

    u = sub.add_parser("usage", help="Queue usage shown in the window")
    us = u.add_subparsers(dest="usage_cmd", required=True)
    stt = us.add_parser("set", help="push a usage snapshot (no approval)")
    stt.add_argument("percent", help="used percent, 0 to 100")
    stt.add_argument("--resets", default="", help="ISO 8601 time when the plan usage resets")
    stt.add_argument("--label", default="", help="short label (default: Queue usage)")
    us.add_parser("clear", help="hide the usage bar")
    us.add_parser("show", help="print the stored usage snapshot")

    sh = sub.add_parser("screenshot", help="capture the desktop or one window")
    sh.add_argument("--out", default="", help="PNG path (default: Interface\\shots)")
    cap = sh.add_mutually_exclusive_group()
    cap.add_argument("--window", default="", help="capture only the window whose title contains this")
    cap.add_argument(
        "--monitor",
        default="",
        help="capture one monitor: 1 is the leftmost, or 'primary'",
    )
    sh.add_argument("--no-cursor", action="store_true", help="do not draw the magenta pointer cross")
    sh.add_argument("--controls", action="store_true", help="with --window: list UI Automation controls at image coords")
    sh.add_argument("--max-width", type=int, default=0, metavar="N",
                    help="save the image exactly N px wide (capped at the physical width), aspect kept")
    sh.add_argument("--scale", type=float, default=0.0, metavar="F",
                    help="F times the default size (default long edge 1280; 0.8 -> 1024x576 on 16:9)")
    sh.add_argument("--include-overlay", action="store_true",
                    help="include annotate drawings (excluded from screenshots by default)")

    sub.add_parser("windows", help="list visible window titles")

    def xy(sp, names=("x", "y")):
        for n in names:
            sp.add_argument(n, type=float)
        g = sp.add_mutually_exclusive_group()
        g.add_argument("--screen", action="store_true", help="coordinates are physical screen pixels, not image pixels")
        g.add_argument("--space", metavar="WxH",
                       help="coordinates are in the last screenshot shown at WxH (e.g. a viewer's 1024x576)")

    c = sub.add_parser("click", help="click at image x y of the last screenshot")
    xy(c)
    c.add_argument("--button", choices=actions.BUTTONS, default="left")
    c.add_argument("--double", action="store_true")
    xy(sub.add_parser("move", help="move the pointer"))
    xy(sub.add_parser("drag", help="left-drag from x y to x2 y2"), ("x", "y", "x2", "y2"))

    s = sub.add_parser("scroll", help="wheel notches, negative scrolls down")
    s.add_argument("--dy", type=int, default=-3)
    s.add_argument("--at", nargs=2, type=float, metavar=("X", "Y"))
    sg = s.add_mutually_exclusive_group()
    sg.add_argument("--screen", action="store_true")
    sg.add_argument("--space", metavar="WxH")

    for name in ("type", "paste"):
        t = sub.add_parser(name, help=f"{name} text into the focused window")
        g = t.add_mutually_exclusive_group(required=True)
        g.add_argument("text", nargs="?")
        g.add_argument("--text-file", help="UTF-8 file with the text (safest from PowerShell)")
        g.add_argument("--stdin", action="store_true")

    k = sub.add_parser("key", help="key or chord, e.g. enter, ctrl+s, alt+tab, win+d")
    k.add_argument("keys")
    f = sub.add_parser("focus", help="bring a window to the front by title")
    f.add_argument("title")

    w = sub.add_parser("wait", help="block until a window or on-screen text matches")
    wg = w.add_mutually_exclusive_group()
    wg.add_argument("--window", help="wait until a top-level window title matches")
    wg.add_argument("--gone", help="wait until no top-level window title matches")
    wg.add_argument("--focused", help="wait until the foreground window title matches")
    w.add_argument("--text", help="wait until this UI Automation name or value appears")
    w.add_argument("--in", dest="in_window", default="", metavar="TITLE",
                   help="with --text: only look inside a window whose title matches")
    w.add_argument("--timeout", type=float, default=30, help="seconds to wait (default 30)")
    w.add_argument("--interval", type=float, default=0.25, help="seconds between checks (default 0.25)")
    w.add_argument("--regex", action="store_true", help="patterns are regular expressions (case-insensitive)")
    w.add_argument("--exact", action="store_true", help="match the whole string, not a substring")

    an = sub.add_parser("annotate", help="draw click-through overlays; never clicks or types")
    ans = an.add_subparsers(dest="annotate_cmd", required=True)

    def annotate_style(sp, *, points=("x", "y"), text=False, radius=False):
        xy(sp, points)
        sp.add_argument("--color", default="", help="name or #RRGGBB")
        sp.add_argument("--ttl", type=float, default=0.0, help="seconds until the drawing fades (0 = stay)")
        sp.add_argument("--id", default="", help="reuse an id to move or restyle that drawing")
        sp.add_argument("--monitor", default="", help="cover one monitor: 1 is the leftmost, or 'primary'")
        if radius:
            sp.add_argument("--radius", type=float, default=28, help="circle radius in the same coordinate space")
        if text:
            sp.add_argument("--text", required=True, help="callout text")

    annotate_style(ans.add_parser("circle", help="ring around x y"), radius=True)
    annotate_style(ans.add_parser("ring", help="alias of circle"), radius=True)
    annotate_style(ans.add_parser("rect", help="box from x y to x2 y2"), points=("x", "y", "x2", "y2"))
    annotate_style(ans.add_parser("box", help="alias of rect"), points=("x", "y", "x2", "y2"))
    annotate_style(ans.add_parser("arrow", help="arrow from x y to x2 y2"), points=("x", "y", "x2", "y2"))
    annotate_style(ans.add_parser("point", help="ripple at x y"))
    annotate_style(ans.add_parser("ripple", help="alias of point"))
    annotate_style(ans.add_parser("label", help="floating text at x y"), text=True)
    annotate_style(ans.add_parser("callout", help="alias of label"), text=True)
    rm = ans.add_parser("remove", help="remove one annotation by id")
    rm.add_argument("--id", required=True)
    ans.add_parser("clear", help="remove every annotation")

    bt = sub.add_parser("batch", help="run a JSON array of steps in one call")
    src = bt.add_mutually_exclusive_group(required=True)
    src.add_argument("--file", help="JSON file with an array of steps")
    src.add_argument("--stdin", action="store_true", help="read the JSON array from stdin")
    src.add_argument("--steps", help="inline JSON array of steps")

    cf = sub.add_parser("confirm", help="pause for a human review; never clicks or types")
    cf.add_argument("--message", required=True, help="text shown on the HUD and main window")
    cf.add_argument("--seconds", type=float, default=0.0, help="countdown length, or wait timeout (0 = no timeout)")
    cf.add_argument("--mode", choices=("wait", "countdown"), default="wait",
                    help="wait: Continue/Cancel; countdown: auto-continue unless canceled")

    b = sub.add_parser("bridge", help="the Grok Bot (bridge) provider mailbox")
    bs = b.add_subparsers(dest="bridge_cmd", required=True)
    bs.add_parser("list", help="open requests")
    pl = bs.add_parser("pull", help="print the oldest open request")
    pl.add_argument("--wait", type=float, default=0.0, help="seconds to wait for one to arrive")
    pl.add_argument("--last", type=int, default=0, help="only the last N messages (0 = all)")
    rp = bs.add_parser("reply", help="answer a request")
    rp.add_argument("--id", required=True)
    g = rp.add_mutually_exclusive_group(required=True)
    g.add_argument("--text")
    g.add_argument("--text-file")
    g.add_argument("--stdin", action="store_true")
    return p


def action_args(ns: argparse.Namespace) -> tuple[str, dict[str, Any]]:
    """Map parsed CLI args to (kind, raw action args)."""
    cmd = ns.cmd
    if cmd == "screenshot":
        return cmd, {"window": ns.window, "monitor": ns.monitor, "no_cursor": ns.no_cursor,
                     "controls": ns.controls, "max_width": ns.max_width, "scale": ns.scale,
                     "include_overlay": ns.include_overlay}
    if cmd == "windows":
        return cmd, {}
    if cmd == "click":
        return cmd, {"x": ns.x, "y": ns.y, "button": ns.button, "double": ns.double, "screen": ns.screen, "space": ns.space}
    if cmd == "move":
        return cmd, {"x": ns.x, "y": ns.y, "screen": ns.screen, "space": ns.space}
    if cmd == "drag":
        return cmd, {"x": ns.x, "y": ns.y, "x2": ns.x2, "y2": ns.y2, "screen": ns.screen, "space": ns.space}
    if cmd == "scroll":
        a: dict[str, Any] = {"dy": ns.dy, "screen": ns.screen, "space": ns.space}
        if ns.at:
            a["x"], a["y"] = ns.at
        return cmd, a
    if cmd in ("type", "paste"):
        return cmd, {"text": _read_text(ns)}
    if cmd == "key":
        return cmd, {"keys": ns.keys}
    if cmd == "focus":
        return cmd, {"title": ns.title}
    raise actions.ActionError(f"not an action: {cmd}")


class _Lock:
    """One action at a time across processes."""

    def __init__(self) -> None:
        self.path = state.home() / "cli.lock"
        self.fd: int | None = None

    def __enter__(self):
        deadline = time.time() + 30
        while True:
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(self.fd, str(os.getpid()).encode())
                return self
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > LOCK_STALE:
                        self.path.unlink()
                        continue
                except FileNotFoundError:
                    continue
                if time.time() > deadline:
                    raise actions.ActionError("another Interface action is still running")
                time.sleep(0.1)

    def __exit__(self, *exc):
        if self.fd is not None:
            os.close(self.fd)
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass


def _emit(obj: dict, code: int) -> int:
    emit_json(obj)
    return code


def _cancel_check():
    """Stop an in-flight action. Once a kill, pause, or closed window is seen, it stays stopped."""
    last = [0.0, False]

    def should_cancel() -> bool:
        if last[1]:
            return True
        now = time.time()
        if now - last[0] <= 0.1:
            return False
        last[0] = now
        control = state.Control.load()
        if control.killed or control.paused or not state.Heartbeat.load().alive():
            last[1] = True
        return last[1]

    return should_cancel


def describe_approval(summary: str, screen: list | None, out: str) -> str:
    """Text the window shows. Screen points and --out are part of what was approved."""
    text = summary
    if screen:
        shown = ", ".join(f"({point[0]},{point[1]})" for point in screen)
        text = f"{text}; screen {shown}"
    if out:
        text = f"{text}; out {out}"
    return text


def _window_open() -> str | None:
    if not state.Heartbeat.load().alive():
        return "refused: the Interface window is not open on this PC"
    return None


def gated(
    kind: str,
    args: dict,
    summary: str,
    approve_timeout: float,
    work,
    *,
    screen: list | None = None,
    out: str = "",
) -> int:
    """Gate, ask the window over the pipe, run, log.

    approve_each is not read from disk. The window decides, from its own
    memory, whether to show Approve or to answer immediately.
    """
    why = _window_open()
    if why:
        state.log_event(kind, "refused", why, args)
        return _emit({"ok": False, "refused": why}, EXIT_REFUSED)
    shown = describe_approval(summary, screen, out)
    state.log_event(kind, "asking", shown, args)
    approved, note = approvals.request(kind, args, shown, approve_timeout, screen=screen, out=out)
    if not approved:
        state.log_event(kind, "denied", note, args)
        return _emit({"ok": False, "refused": note if note.startswith("refused") else f"denied by the user: {note}"}, EXIT_REFUSED)
    why = _window_open()
    if why:
        state.log_event(kind, "refused", why, args)
        return _emit({"ok": False, "refused": why}, EXIT_REFUSED)
    try:
        result = work()
    except actions.ActionError as e:
        state.log_event(kind, "refused" if str(e).startswith("refused") else "error", str(e), args)
        return _emit({"ok": False, "error": str(e)}, EXIT_REFUSED if str(e).startswith("refused") else EXIT_ERR)
    except Exception as e:  # noqa: BLE001
        state.log_event(kind, "error", f"{type(e).__name__}: {e}", args)
        return _emit({"ok": False, "error": f"{type(e).__name__}: {e}"}, EXIT_ERR)
    state.log_event(kind, "done", str(result.get("done") or summary), args)
    return _emit({"ok": True, **result}, EXIT_OK)


def cmd_action(ns: argparse.Namespace) -> int:
    try:
        kind, raw = action_args(ns)
        a = actions.validate(kind, raw)
        beat = state.Heartbeat.load()
        pts = actions.points_of(kind, a, state.load_last_shot())
        actions.guard_self(kind, pts, beat, actions.foreground_hwnd())
    except (actions.ActionError, OSError) as e:
        refused = str(e).startswith("refused")
        state.log_event(ns.cmd, "refused" if refused else "error", str(e), {})
        return _emit({"ok": False, "error": str(e)}, EXIT_REFUSED if refused else EXIT_ERR)
    summary = actions.summarize(kind, a)
    out = getattr(ns, "out", "") or ""
    approved_points = [list(point) for point in pts]

    def work():
        # Do not remap through a last_shot.json that changed after approval.
        if approved_points:
            current = [list(point) for point in actions.points_of(kind, a, state.load_last_shot())]
            if current != approved_points:
                raise actions.ActionError("refused: the screen mapping changed since approval")
        actions.guard_self(kind, pts, state.Heartbeat.load(), actions.foreground_hwnd())
        return actions.run(kind, a, should_cancel=_cancel_check(), out=out, screen_points=pts)

    with _Lock():
        return gated(kind, a, summary, ns.approve_timeout, work, screen=approved_points, out=out)


def cmd_usage(ns: argparse.Namespace) -> int:
    """Push, read, or clear the plan-usage snapshot. No approval, no window required."""
    from . import usage as plan

    try:
        if ns.usage_cmd == "set":
            rec = plan.build(ns.percent, resets=ns.resets, label=ns.label)
            plan.save(rec)
            view = plan.present(rec)
            state.log_event("usage", "set", view.caption, {"percent": rec["percent"], "resets": rec.get("resets"), "label": rec["label"]})
            return _emit({"ok": True, "usage": plan.public_record(rec)}, EXIT_OK)
        if ns.usage_cmd == "clear":
            plan.clear()
            state.log_event("usage", "cleared", "usage cleared")
            return _emit({"ok": True, "cleared": True}, EXIT_OK)
        rec = plan.load()
        return _emit({"ok": True, "usage": plan.public_record(rec) if rec else None}, EXIT_OK)
    except plan.UsageError as exc:
        return _emit({"ok": False, "error": str(exc)}, EXIT_REFUSED)


def cmd_wait(ns: argparse.Namespace) -> int:
    """Block until a window or UI Automation text matches. Read-only.

    The Interface window must be open. Kill, Pause, or closing that window
    stops the wait. It does not ask for approval and does not take the action lock.
    """
    from .wait import WaitError, WaitStopped, WaitTimeout, build_spec, live_desktop, live_texts, wait_until

    try:
        spec, timeout, interval = build_spec(
            window=ns.window,
            gone=ns.gone,
            focused=ns.focused,
            text=ns.text,
            in_window=ns.in_window,
            regex=ns.regex,
            exact=ns.exact,
            timeout=ns.timeout,
            interval=ns.interval,
        )
    except WaitError as exc:
        return _emit({"ok": False, "error": str(exc)}, EXIT_ERR)

    def stopped() -> str | None:
        return state.gate(state.Control.load(), state.Heartbeat.load())

    why = stopped()
    if why:
        return _emit({"ok": False, "refused": why}, EXIT_REFUSED)
    try:
        result = wait_until(
            spec,
            timeout=timeout,
            interval=interval,
            snapshot=live_desktop,
            texts_for=live_texts,
            should_stop=stopped,
        )
    except WaitTimeout as exc:
        state.log_event("wait", "timeout", spec.matched_name, {"timeout": timeout})
        return _emit(
            {"ok": False, "error": "timeout", "condition": spec.matched_name, "elapsed": exc.elapsed, "timeout": timeout},
            EXIT_TIMEOUT,
        )
    except WaitStopped as exc:
        state.log_event("wait", "refused", exc.reason, {"condition": spec.matched_name})
        return _emit({"ok": False, "refused": exc.reason, "elapsed": exc.elapsed}, EXIT_REFUSED)
    window = result.get("window") or {}
    state.log_event("wait", "done", str(result.get("matched") or ""), {"title": window.get("title")})
    return _emit({"ok": True, **result}, EXIT_OK)


def cmd_status(_ns) -> int:
    c, b = state.Control.load(), state.Heartbeat.load()
    return _emit(
        {
            "ok": True,
            "window_open": b.alive(),
            "paused": c.paused,
            "killed": c.killed,
            "approve_each": c.approve_each,
            "ready": state.gate(c, b) is None,
            "home": str(state.home()),
            "last_shot": state.load_last_shot(),
            "pause_reason": b.pause_reason if c.paused else "",
            "compact": bool(b.compact),
            "speed": __import__("iface.speed", fromlist=["current"]).current(),
        },
        EXIT_OK,
    )


def cmd_annotate(ns: argparse.Namespace) -> int:
    """Draw or clear click-through overlays. Read-only: no approval, no input."""
    from .annotate import AnnotateError, apply, summarize, validate

    why = state.gate(state.Control.load(), state.Heartbeat.load())
    if why:
        return _emit({"ok": False, "refused": why}, EXIT_REFUSED)
    raw: dict[str, Any] = {}
    cmd = ns.annotate_cmd
    if cmd not in {"clear", "remove"}:
        raw = {
            "x": ns.x,
            "y": ns.y,
            "screen": ns.screen,
            "space": ns.space,
            "color": ns.color,
            "ttl": ns.ttl,
            "id": ns.id,
            "monitor": ns.monitor,
        }
        if hasattr(ns, "x2"):
            raw["x2"], raw["y2"] = ns.x2, ns.y2
        if hasattr(ns, "radius"):
            raw["radius"] = ns.radius
        if hasattr(ns, "text"):
            raw["text"] = ns.text
    elif cmd == "remove":
        raw = {"id": ns.id}
    try:
        command = validate(cmd, raw)
        if command.get("op") == "upsert" and not command.get("screen"):
            shot = state.load_last_shot()
        else:
            shot = state.load_last_shot()
        store = apply(command, shot=shot)
    except (AnnotateError, actions.ActionError) as exc:
        state.log_event("annotate", "error", str(exc), raw)
        return _emit({"ok": False, "error": str(exc)}, EXIT_ERR)
    detail = summarize(command)
    state.log_event("annotate", "done", detail, raw)
    return _emit(
        {
            "ok": True,
            "done": detail,
            "id": command.get("id"),
            "count": len(store.get("items") or []),
        },
        EXIT_OK,
    )


def _read_batch_steps(ns: argparse.Namespace) -> list:
    from .batch import BatchError, parse_steps

    if getattr(ns, "file", None):
        with open(ns.file, encoding="utf-8-sig") as fh:
            raw = fh.read()
    elif getattr(ns, "stdin", False):
        raw = sys.stdin.read()
    else:
        raw = ns.steps
    try:
        return parse_steps(raw)
    except BatchError:
        raise


def cmd_batch(ns: argparse.Namespace) -> int:
    """Run several steps after one approval. Stops on the first failure."""
    from .batch import BatchError, BatchStopped, collect_points, public_steps, run_batch, summarize

    try:
        steps = _read_batch_steps(ns)
    except (BatchError, OSError) as exc:
        return _emit({"ok": False, "error": str(exc)}, EXIT_ERR)
    why = _window_open()
    if why:
        return _emit({"ok": False, "refused": why, "completed": 0, "results": [], "stopped": True}, EXIT_REFUSED)
    shot = state.load_last_shot()
    try:
        points = collect_points(steps, shot)
        for step in steps:
            if step["kind"] in {"click", "move", "drag", "scroll", "type", "key", "focus"}:
                actions.guard_self(step["kind"], actions.points_of(step["kind"], step, shot), state.Heartbeat.load(), actions.foreground_hwnd())
    except actions.ActionError as exc:
        refused = str(exc).startswith("refused")
        return _emit({"ok": False, "error": str(exc), "completed": 0, "results": [], "stopped": True}, EXIT_REFUSED if refused else EXIT_ERR)
    from . import speed as pace

    pace.set_override(getattr(ns, "speed", "") or None)
    summary = summarize(steps)
    args = {"steps": public_steps(steps), "speed": getattr(ns, "speed", "") or ""}
    state.log_event("batch", "asking", summary, args)
    approved, note = approvals.request("batch", args, summary, ns.approve_timeout, screen=points, out="")
    if not approved:
        state.log_event("batch", "denied", note, args)
        return _emit(
            {
                "ok": False,
                "refused": note if str(note).startswith("refused") else f"denied by the user: {note}",
                "completed": 0,
                "results": [],
                "stopped": True,
                "reason": note,
            },
            EXIT_REFUSED,
        )
    why = _window_open()
    if why:
        return _emit({"ok": False, "refused": why, "completed": 0, "results": [], "stopped": True}, EXIT_REFUSED)
    try:
        try:
            with _Lock():
                result = run_batch(steps, should_cancel=_cancel_check())
        except BatchStopped as exc:
            state.log_event("batch", "refused" if exc.code == 2 else "error", exc.reason, args)
            payload = {
                "ok": False,
                "stopped": True,
                "reason": exc.reason,
                "index": exc.index,
                "completed": len(exc.results),
                "results": exc.results,
            }
            if exc.code == 3:
                payload["error"] = "timeout"
                return _emit(payload, EXIT_TIMEOUT)
            if exc.code == 1:
                payload["error"] = exc.reason
                return _emit(payload, EXIT_ERR)
            payload["refused"] = exc.reason
            return _emit(payload, EXIT_REFUSED)
        state.log_event("batch", "done", summary, args)
        return _emit(result, EXIT_OK)
    finally:
        pace.set_override(None)


def cmd_confirm(ns: argparse.Namespace) -> int:
    """Show a review banner and wait. Does not click, type, or skip approve-each."""
    from .confirm import ConfirmCanceled, ConfirmError, start, validate, wait_for_decision

    try:
        spec = validate(ns.message, ns.seconds, ns.mode)
    except ConfirmError as exc:
        return _emit({"ok": False, "error": str(exc)}, EXIT_ERR)
    why = state.gate(state.Control.load(), state.Heartbeat.load())
    if why:
        return _emit({"ok": False, "refused": why}, EXIT_REFUSED)
    record = start(spec)
    state.log_event("confirm", "asking", spec["message"], spec)

    def stop() -> str | None:
        return state.gate(state.Control.load(), state.Heartbeat.load())

    try:
        decided = wait_for_decision(record, should_stop=stop)
    except ConfirmCanceled as exc:
        state.log_event("confirm", "denied", exc.reason, spec)
        return _emit({"ok": False, "refused": exc.reason, "canceled": True, "id": record["id"]}, EXIT_REFUSED)
    state.log_event("confirm", "done", spec["message"], spec)
    return _emit({"ok": True, "done": "continued", "id": decided.get("id"), "message": spec["message"]}, EXIT_OK)


def cmd_bridge(ns: argparse.Namespace) -> int:
    from . import bridge_client as bc

    if ns.bridge_cmd == "list":
        return _emit({"ok": True, "requests": [{"id": r["id"], "kind": r.get("kind"), "ts": r.get("ts")} for r in bc.pending()]}, EXIT_OK)
    if ns.bridge_cmd == "pull":
        why = _window_open()
        if why:
            return _emit({"ok": False, "refused": why}, EXIT_REFUSED)
        deadline = time.time() + max(0.0, ns.wait)
        while True:
            reqs = bc.pending()
            if reqs or time.time() >= deadline:
                break
            time.sleep(0.25)
        if not reqs:
            return _emit({"ok": True, "request": None}, EXIT_OK)
        req = dict(reqs[0])
        if ns.last and ns.last > 0:
            req["messages"] = req["messages"][-ns.last :]
        return _emit({"ok": True, "open": len(reqs), "request": req}, EXIT_OK)
    text = _read_text(ns)
    if text is None or not text.strip():
        return _emit({"ok": False, "error": "reply needs text"}, EXIT_ERR)
    if not bc.valid_bridge_id(ns.id):
        return _emit({"ok": False, "error": "bridge id must be 12 lowercase hex characters"}, EXIT_ERR)
    args = {"id": ns.id, "text": text}

    def work():
        try:
            bc.reply(ns.id, text)
        except ValueError as e:
            raise actions.ActionError(str(e)) from None
        return {"done": f"replied to {ns.id}"}

    return gated("bridge_reply", args, f"Grok Bot answers: {state.clip_text(text, 200)}", ns.approve_timeout, work, screen=[], out="")


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    try:
        return _main(argv)
    except state.StateError as exc:
        return _emit({"ok": False, "error": str(exc)}, EXIT_ERR)


def _main(argv: list[str] | None) -> int:
    actions.set_dpi_aware()
    try:
        ns = build_parser().parse_args(argv)
    except SystemExit as e:
        return int(e.code or 0)
    if ns.cmd == "status":
        return cmd_status(ns)
    if ns.cmd == "log":
        return _emit({"ok": True, "entries": state.tail_log(ns.n)}, EXIT_OK)
    if ns.cmd == "usage":
        return cmd_usage(ns)
    if ns.cmd == "bridge":
        return cmd_bridge(ns)
    if ns.cmd == "wait":
        return cmd_wait(ns)
    if ns.cmd == "annotate":
        return cmd_annotate(ns)
    if ns.cmd == "batch":
        return cmd_batch(ns)
    if ns.cmd == "confirm":
        return cmd_confirm(ns)
    from . import speed as pace

    pace.set_override(getattr(ns, "speed", "") or None)
    try:
        return cmd_action(ns)
    finally:
        pace.set_override(None)


if __name__ == "__main__":
    raise SystemExit(main())
