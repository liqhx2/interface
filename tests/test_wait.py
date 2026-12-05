"""interface-cli wait: match windows and UI Automation text without a real desktop."""
from __future__ import annotations

import io
import json
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TITLE = "*turbo_snail_v5（Personal Mode）"


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds


def _spec(**kwargs):
    from iface.wait import build_spec

    spec, timeout, interval = build_spec(**kwargs)
    return spec, timeout, interval


def _run(spec, frames, texts=None, timeout=1, interval=0.25, stop=None):
    from iface.wait import wait_until

    clock = Clock()
    pending = list(frames)

    def snapshot():
        if len(pending) > 1:
            return pending.pop(0)
        return pending[0]

    def texts_for(hwnd):
        if texts is None:
            raise AssertionError("text was read for a title-only wait")
        return texts(hwnd) if callable(texts) else texts.get(hwnd, [])

    return wait_until(
        spec,
        timeout=timeout,
        interval=interval,
        snapshot=snapshot,
        texts_for=texts_for,
        should_stop=stop,
        now=clock,
        sleep=clock.sleep,
    )


def test_window_match_is_case_insensitive_and_unicode():
    from iface.wait import Desktop, WindowInfo

    spec, _, _ = _spec(window="TURBO_SNAIL_V5（personal mode）")
    hit = _run(spec, [Desktop([WindowInfo(9, "other")]), Desktop([WindowInfo(4, TITLE)])])
    assert hit["matched"] == "window"
    assert hit["window"] == {"hwnd": 4, "title": TITLE}
    assert hit["elapsed"] == 0.25


def test_exact_and_regex_flags():
    from iface.wait import Desktop, WaitError, WindowInfo, build_spec

    exact, _, _ = _spec(window="notepad", exact=True)
    assert _run(exact, [Desktop([WindowInfo(1, "Notepad")])])["window"]["hwnd"] == 1
    from iface.wait import WaitTimeout

    with pytest.raises(WaitTimeout):
        _run(exact, [Desktop([WindowInfo(1, "Notepad Plus")])], timeout=0)
    regex, _, _ = _spec(window=r"v5（.*mode）", regex=True)
    hit = _run(regex, [Desktop([WindowInfo(8, TITLE)])])
    assert hit["window"]["title"] == TITLE
    with pytest.raises(WaitError, match="regex"):
        build_spec(window="(", regex=True)
    with pytest.raises(WaitError, match="either"):
        build_spec(window="a", regex=True, exact=True)


def test_gone_waits_until_the_title_disappears():
    from iface.wait import Desktop, WindowInfo

    spec, _, _ = _spec(gone="save as")
    present = Desktop([WindowInfo(3, "Save As")])
    absent = Desktop([WindowInfo(3, "Notepad")])
    hit = _run(spec, [present, absent])
    assert hit == {"matched": "gone", "window": None, "elapsed": 0.25}
    already = _run(spec, [absent])
    assert already["elapsed"] == 0 and already["matched"] == "gone"


def test_focused_uses_the_foreground_window():
    from iface.wait import Desktop, WindowInfo

    spec, _, _ = _spec(focused="personal mode")
    hidden = Desktop([WindowInfo(1, TITLE)], foreground=WindowInfo(2, "Other"))
    front = Desktop([WindowInfo(1, TITLE)], foreground=WindowInfo(1, TITLE))
    hit = _run(spec, [hidden, front])
    assert hit["matched"] == "focused"
    assert hit["window"] == {"hwnd": 1, "title": TITLE}


def test_text_is_scoped_with_in_and_can_combine_with_a_window():
    from iface.wait import Desktop, WaitTimeout, WindowInfo

    notepad = WindowInfo(5, "Notepad")
    browser = WindowInfo(6, "Browser")
    desktop = Desktop([notepad, browser])
    texts = {5: ["File", "Hello"], 6: [f"Ready{TITLE}"]}

    scoped, _, _ = _spec(text="ready", in_window="browser")
    hit = _run(scoped, [desktop], texts=texts)
    assert hit["matched"] == "text"
    assert hit["window"]["hwnd"] == 6
    assert TITLE in hit["text"]

    wrong, _, _ = _spec(text="ready", in_window="notepad")
    with pytest.raises(WaitTimeout):
        _run(wrong, [desktop], texts=texts, timeout=0)

    both, _, _ = _spec(window="note", text="HELLO")
    hit = _run(both, [desktop], texts=texts)
    assert hit["matched"] == "window+text"
    assert hit["text"] == "Hello"
    assert hit["window"]["title"] == "Notepad"


def test_text_only_does_not_match_inside_interface():
    from iface.wait import Desktop, WaitTimeout, WindowInfo

    spec, _, _ = _spec(text="Approve")
    desktop = Desktop(
        [WindowInfo(1, "Interface")],
        foreground=WindowInfo(1, "Interface"),
    )
    with pytest.raises(WaitTimeout):
        _run(spec, [desktop], texts={1: ["Approve"]}, timeout=0)


def test_timeout_and_kill_stop():
    from iface.wait import Desktop, WaitStopped, WaitTimeout, WindowInfo

    spec, _, _ = _spec(window="missing")
    with pytest.raises(WaitTimeout) as timeout:
        _run(spec, [Desktop([])], timeout=0.5, interval=0.25)
    assert timeout.value.elapsed == 0.5

    seen = {"n": 0}

    def stop():
        seen["n"] += 1
        if seen["n"] > 1:
            return "refused: the Interface kill switch is on (the user must re-arm it)"
        return None

    with pytest.raises(WaitStopped) as stopped:
        _run(spec, [Desktop([WindowInfo(1, "Other")])], timeout=5, stop=stop)
    assert "kill switch" in stopped.value.reason
    assert stopped.value.elapsed == 0.25


def test_invalid_wait_requests():
    from iface.wait import WaitError, build_spec

    with pytest.raises(WaitError, match="needs"):
        build_spec()
    with pytest.raises(WaitError, match="--gone"):
        build_spec(gone="x", text="y")
    with pytest.raises(WaitError, match="--in"):
        build_spec(window="x", text="y", in_window="z")
    with pytest.raises(WaitError, match="timeout"):
        build_spec(window="x", timeout=-1)
    with pytest.raises(WaitError, match="interval"):
        build_spec(window="x", interval=0)


def _open(monkeypatch, tmp_path):
    monkeypatch.setenv("INTERFACE_HOME", str(tmp_path / "iface"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    from iface import state

    state.Control(approve_each=True, paused=False, killed=False).save()
    state.Heartbeat(pid=os.getpid(), ts=time.time(), hwnd=4242).save()


def test_cli_wait_json_is_utf8_on_a_cp1252_pipe(tmp_path, monkeypatch):
    from iface.cli import EXIT_OK, main
    from iface.wait import Desktop, WindowInfo

    _open(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "iface.wait.live_desktop",
        lambda: Desktop([WindowInfo(11, TITLE)], None),
    )
    monkeypatch.setattr("iface.wait.live_texts", lambda hwnd: (_ for _ in ()).throw(AssertionError("no text")))
    out = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(out, encoding="cp1252", errors="strict"))
    monkeypatch.setattr(sys, "stderr", io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict"))
    assert main(["wait", "--window", "（personal", "--timeout", "1"]) == EXIT_OK
    sys.stdout.flush()
    payload = json.loads(out.getvalue().decode("utf-8"))
    assert payload["ok"] is True
    assert payload["matched"] == "window"
    assert payload["window"] == {"hwnd": 11, "title": TITLE}
    assert TITLE.encode("utf-8") in out.getvalue()


def test_cli_wait_timeout_and_kill_are_distinct(tmp_path, monkeypatch):
    from iface.cli import EXIT_REFUSED, EXIT_TIMEOUT, main
    from iface import state
    from iface.wait import Desktop

    _open(monkeypatch, tmp_path)
    monkeypatch.setattr("iface.wait.live_desktop", lambda: Desktop([]))
    monkeypatch.setattr("iface.wait.live_texts", lambda hwnd: [])
    out = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(out, encoding="utf-8"))
    assert main(["wait", "--window", "nope", "--timeout", "0"]) == EXIT_TIMEOUT
    sys.stdout.flush()
    payload = json.loads(out.getvalue().decode("utf-8"))
    assert payload["ok"] is False and payload["error"] == "timeout"
    assert payload["condition"] == "window" and payload["elapsed"] < 0.05

    state.Control(killed=True).save()
    out.seek(0)
    out.truncate()
    # The text wrapper may still be positioned after the previous write.
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(out, encoding="utf-8"))
    assert main(["wait", "--focused", "x", "--timeout", "5"]) == EXIT_REFUSED
    sys.stdout.flush()
    refused = json.loads(out.getvalue().decode("utf-8"))
    assert refused["ok"] is False and "kill switch" in refused["refused"]
