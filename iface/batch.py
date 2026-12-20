"""Validate and run a batch of Interface steps in one CLI call.

Allowed steps: click, move, drag, scroll, type, key, focus, wait, annotate,
sleep, confirm. ``paste`` is rejected so a batch cannot skip the Windows
Hello / explicit confirmation that paste always needs.

When approve-each is on, the window approves the whole batch once. Each
input step still hit-tests and re-checks the foreground. KILL, Pause,
mouse takeover, a wait timeout, a refused hit-test, or a denied confirm
stops the rest of the batch.
"""
from __future__ import annotations

import json
import time
from typing import Any, Callable

from . import actions, annotate, confirm, state
from .wait import WaitError, WaitStopped, WaitTimeout, build_spec, live_desktop, live_texts, wait_until

STEP_KINDS = (
    "click",
    "move",
    "drag",
    "scroll",
    "type",
    "key",
    "focus",
    "wait",
    "annotate",
    "sleep",
    "confirm",
)
INPUT_STEPS = frozenset({"click", "move", "drag", "scroll", "type", "key", "focus"})
MAX_STEPS = 40
MAX_SLEEP = 30.0


class BatchError(ValueError):
    pass


class BatchStopped(Exception):
    def __init__(self, reason: str, *, index: int, results: list, code: int = 2) -> None:
        super().__init__(reason)
        self.reason = reason
        self.index = index
        self.results = results
        self.code = code


def parse_steps(raw: Any) -> list[dict]:
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise BatchError("batch needs a JSON array of steps")
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as exc:
            raise BatchError(f"batch JSON is not valid: {exc}") from None
    if not isinstance(raw, list) or not raw:
        raise BatchError("batch needs a JSON array of steps")
    if len(raw) > MAX_STEPS:
        raise BatchError(f"batch is over {MAX_STEPS} steps")
    return [validate_step(item, index) for index, item in enumerate(raw)]


def validate_step(item: Any, index: int = 0) -> dict:
    if not isinstance(item, dict):
        raise BatchError(f"step {index} must be an object")
    kind = str(item.get("kind") or item.get("action") or "").strip().lower()
    if kind == "paste":
        raise BatchError("paste cannot run inside a batch; use interface-cli paste")
    if kind not in STEP_KINDS:
        raise BatchError(f"step {index}: unknown kind {kind!r}")
    step = dict(item)
    step["kind"] = kind
    step.pop("action", None)
    if kind in INPUT_STEPS:
        args = {k: v for k, v in step.items() if k != "kind"}
        try:
            cleaned = actions.validate(kind, args)
        except actions.ActionError as exc:
            raise BatchError(f"step {index}: {exc}") from None
        cleaned["kind"] = kind
        return cleaned
    if kind == "sleep":
        try:
            seconds = float(step.get("seconds", step.get("s", 0)))
        except (TypeError, ValueError):
            raise BatchError(f"step {index}: sleep needs seconds") from None
        if seconds < 0 or seconds > MAX_SLEEP:
            raise BatchError(f"step {index}: sleep must be 0..{int(MAX_SLEEP)} seconds")
        return {"kind": "sleep", "seconds": seconds}
    if kind == "confirm":
        try:
            spec = confirm.validate(step.get("message"), step.get("seconds"), step.get("mode"))
        except confirm.ConfirmError as exc:
            raise BatchError(f"step {index}: {exc}") from None
        spec["kind"] = "confirm"
        return spec
    if kind == "annotate":
        shape = str(step.get("shape") or step.get("op") or "circle")
        args = {k: v for k, v in step.items() if k not in {"kind", "shape", "op"}}
        try:
            command = annotate.validate(shape, args)
        except (annotate.AnnotateError, actions.ActionError) as exc:
            raise BatchError(f"step {index}: {exc}") from None
        command["kind"] = "annotate"
        command["shape"] = shape
        return command
    # wait
    try:
        spec, timeout, interval = build_spec(
            window=step.get("window"),
            gone=step.get("gone"),
            focused=step.get("focused"),
            text=step.get("text"),
            in_window=step.get("in") or step.get("in_window") or "",
            regex=bool(step.get("regex")),
            exact=bool(step.get("exact")),
            timeout=step.get("timeout", 30),
            interval=step.get("interval", 0.25),
        )
    except WaitError as exc:
        raise BatchError(f"step {index}: {exc}") from None
    return {
        "kind": "wait",
        "window": step.get("window"),
        "gone": step.get("gone"),
        "focused": step.get("focused"),
        "text": step.get("text"),
        "in": step.get("in") or step.get("in_window") or "",
        "regex": bool(step.get("regex")),
        "exact": bool(step.get("exact")),
        "timeout": timeout,
        "interval": interval,
        "spec": spec,
    }


def summarize(steps: list[dict]) -> str:
    parts = []
    for step in steps:
        kind = step["kind"]
        if kind in INPUT_STEPS:
            parts.append(actions.summarize(kind, step))
        elif kind == "sleep":
            parts.append(f"sleep {step['seconds']:g}s")
        elif kind == "confirm":
            parts.append(f"confirm {step['message']!r}")
        elif kind == "annotate":
            parts.append(annotate.summarize(step))
        elif kind == "wait":
            parts.append("wait")
        else:
            parts.append(kind)
    shown = "; ".join(parts)
    if len(shown) > 400:
        shown = shown[:399] + "…"
    return f"batch {len(steps)} steps: {shown}"


def public_steps(steps: list[dict]) -> list[dict]:
    out = []
    for step in steps:
        out.append({k: v for k, v in step.items() if k != "spec"})
    return out


def collect_points(steps: list[dict], shot: dict | None) -> list[list[int]]:
    points: list[list[int]] = []
    for step in steps:
        if step["kind"] in INPUT_STEPS:
            for point in actions.points_of(step["kind"], step, shot):
                points.append([int(point[0]), int(point[1])])
    return points


def stopped_reason() -> str | None:
    return state.gate(state.Control.load(), state.Heartbeat.load())


def run_batch(
    steps: list[dict],
    *,
    should_cancel: Callable[[], bool],
    run_input: Callable[..., dict] | None = None,
    run_wait: Callable[..., dict] | None = None,
    run_annotate: Callable[..., dict] | None = None,
    run_confirm: Callable[..., dict] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.time,
) -> dict:
    """Run validated steps. Raises BatchStopped on the first failure."""
    results: list[dict] = []
    run_input = run_input or _default_input
    run_wait = run_wait or _default_wait
    run_annotate = run_annotate or _default_annotate
    run_confirm = run_confirm or _default_confirm

    for index, step in enumerate(steps):
        why = stopped_reason()
        if why or should_cancel():
            raise BatchStopped(why or "refused: Interface is paused by the user", index=index, results=results)
        kind = step["kind"]
        try:
            if kind in INPUT_STEPS:
                beat = state.Heartbeat.load()
                pts = actions.points_of(kind, step, state.load_last_shot())
                actions.guard_self(kind, pts, beat, actions.foreground_hwnd())
                result = run_input(kind, step, should_cancel=should_cancel, screen_points=pts)
            elif kind == "wait":
                result = run_wait(step, should_cancel=should_cancel)
            elif kind == "annotate":
                result = run_annotate(step)
            elif kind == "confirm":
                result = run_confirm(step, should_cancel=should_cancel)
            elif kind == "sleep":
                result = _sleep_step(step, should_cancel=should_cancel, sleep=sleep, now=now)
            else:
                raise BatchError(f"unknown kind {kind}")
        except BatchStopped as exc:
            if exc.results:
                raise
            raise BatchStopped(exc.reason, index=index, results=results, code=exc.code) from None
        except confirm.ConfirmCanceled as exc:
            raise BatchStopped(exc.reason, index=index, results=results, code=2) from None
        except WaitTimeout as exc:
            raise BatchStopped("timeout", index=index, results=results, code=3) from exc
        except WaitStopped as exc:
            raise BatchStopped(exc.reason, index=index, results=results, code=2) from None
        except actions.ActionError as exc:
            text = str(exc)
            raise BatchStopped(text, index=index, results=results, code=2 if text.startswith("refused") else 1) from None
        except Exception as exc:  # noqa: BLE001
            raise BatchStopped(f"{type(exc).__name__}: {exc}", index=index, results=results, code=1) from None
        results.append({"index": index, "kind": kind, "ok": True, "result": result})
        why = stopped_reason()
        if why or should_cancel():
            raise BatchStopped(why or "refused: Interface is paused by the user", index=index + 1, results=results)
    return {"ok": True, "completed": len(results), "results": results, "stopped": False}


def _sleep_step(step: dict, *, should_cancel, sleep, now) -> dict:
    deadline = now() + float(step["seconds"])
    while now() < deadline:
        if should_cancel() or stopped_reason():
            raise BatchStopped(stopped_reason() or "refused: Interface is paused by the user", index=0, results=[])
        sleep(min(0.05, max(0.0, deadline - now())))
    return {"done": f"slept {step['seconds']:g}s"}


def _default_input(kind, step, *, should_cancel, screen_points):
    args = {k: v for k, v in step.items() if k != "kind"}
    return actions.run(kind, args, should_cancel=should_cancel, screen_points=screen_points)


def _default_wait(step, *, should_cancel):
    def stopped() -> str | None:
        if should_cancel():
            return stopped_reason() or "refused: Interface is paused by the user"
        return stopped_reason()

    spec = step.get("spec")
    if spec is None:
        spec, _timeout, _interval = build_spec(
            window=step.get("window"),
            gone=step.get("gone"),
            focused=step.get("focused"),
            text=step.get("text"),
            in_window=step.get("in") or "",
            regex=bool(step.get("regex")),
            exact=bool(step.get("exact")),
            timeout=step.get("timeout", 30),
            interval=step.get("interval", 0.25),
        )
    return wait_until(
        spec,
        timeout=float(step.get("timeout") or 30),
        interval=float(step.get("interval") or 0.25),
        snapshot=live_desktop,
        texts_for=live_texts,
        should_stop=stopped,
    )


def _default_annotate(step):
    command = {k: v for k, v in step.items() if k not in {"kind", "shape"}}
    store = annotate.apply(command, shot=state.load_last_shot())
    return {"done": annotate.summarize(command), "count": len(store.get("items") or [])}


def _default_confirm(step, *, should_cancel):
    spec = confirm.validate(step.get("message"), step.get("seconds"), step.get("mode"))
    record = confirm.start(spec)

    def stop() -> str | None:
        if should_cancel():
            return stopped_reason() or "refused: Interface is paused by the user"
        return stopped_reason()

    decided = confirm.wait_for_decision(record, should_stop=stop)
    return {"done": "continued", "id": decided.get("id"), "message": spec["message"]}
