"""Wave two: batch, confirm, speed presets, and HUD prompt -> bridge."""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("INTERFACE_HOME", str(tmp_path / "iface"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    from iface import state

    state.Control().save()
    yield tmp_path


@pytest.fixture(autouse=True)
def approval_loopback(monkeypatch):
    from iface import approvals, hello

    office = approvals.ApprovalOffice()
    office.approve_each = False
    approval_loopback.office = office

    def transact(payload, timeout):
        office.submit(payload)
        if not approvals.settle(office, payload):
            return approvals.wait_for_decision(office, payload, timeout)
        return office.try_result(str(payload["nonce"]))

    monkeypatch.setattr(approvals, "transact", transact)
    monkeypatch.setattr(hello, "confirm_for_window", lambda *_a, **_k: None)
    return office


@pytest.fixture(autouse=True)
def no_real_input(monkeypatch):
    from iface import actions

    ran: list = []

    def fake_run(kind, a, *, should_cancel, out="", screen_points=None):
        ran.append((kind, a))
        if should_cancel():
            raise actions.ActionError("refused: Interface is paused by the user")
        return {"done": f"fake {kind}"}

    monkeypatch.setattr(actions, "run", fake_run)
    monkeypatch.setattr(actions, "foreground_hwnd", lambda: 8)
    monkeypatch.setattr(actions, "_focus_blocked", lambda *a, **k: None)
    monkeypatch.setattr(actions, "_hits_interface", lambda *a, **k: False)
    monkeypatch.setattr(actions, "_hits_credential", lambda *a, **k: False)
    return ran


def window_open():
    from iface import state

    state.Heartbeat(pid=os.getpid(), ts=time.time(), hwnd=4242).save()


def keep_window_open(stop: threading.Event):
    while not stop.is_set():
        window_open()
        time.sleep(0.2)


def run_cli(argv, capsys):
    from iface.cli import main

    code = main(argv)
    out = capsys.readouterr().out.strip().splitlines()
    return code, json.loads(out[-1]) if out else {}


def test_batch_parse_rejects_paste_and_unknown():
    from iface.batch import BatchError, parse_steps

    steps = parse_steps('[{"kind":"key","keys":"enter"},{"kind":"sleep","seconds":0}]')
    assert steps[0]["kind"] == "key" and steps[0]["keys"] == "enter"
    with pytest.raises(BatchError, match="paste cannot run"):
        parse_steps([{"kind": "paste", "text": "secret"}])
    with pytest.raises(BatchError, match="unknown kind"):
        parse_steps([{"kind": "format_disk"}])
    with pytest.raises(BatchError, match="JSON array"):
        parse_steps("{}")


def test_cli_batch_runs_steps(no_real_input, capsys):
    window_open()
    code, out = run_cli(
        ["batch", "--steps", json.dumps([
            {"kind": "key", "keys": "ctrl+s"},
            {"kind": "sleep", "seconds": 0},
            {"kind": "annotate", "shape": "clear"},
        ])],
        capsys,
    )
    assert code == 0 and out["ok"] is True and out["completed"] == 3
    assert no_real_input[0][0] == "key"


def test_cli_batch_stops_on_pause(no_real_input, capsys, monkeypatch):
    from iface import actions, state

    window_open()
    calls = {"n": 0}

    def fake_run(kind, a, *, should_cancel, out="", screen_points=None):
        calls["n"] += 1
        if calls["n"] == 1:
            state.Control(paused=True).save()
        return {"done": f"fake {kind}"}

    monkeypatch.setattr(actions, "run", fake_run)
    code, out = run_cli(
        ["batch", "--steps", json.dumps([{"kind": "key", "keys": "a"}, {"kind": "key", "keys": "b"}])],
        capsys,
    )
    assert code == 2 and out["stopped"] is True and out["completed"] == 1
    assert "paused" in out["reason"]


def test_cli_batch_stops_on_kill_and_mouse_pause(no_real_input, capsys):
    from iface import state

    window_open()
    state.Control(killed=True).save()
    code, out = run_cli(["batch", "--steps", '[{"kind":"sleep","seconds":0}]'], capsys)
    assert code == 2 and "kill switch" in (out.get("refused") or out.get("reason") or "")

    state.Control(paused=True).save()
    window_open()
    code, out = run_cli(["batch", "--steps", '[{"kind":"sleep","seconds":0}]'], capsys)
    assert code == 2 and "paused" in (out.get("refused") or out.get("reason") or "")


def test_cli_batch_hit_test_refusal(capsys, monkeypatch):
    from iface import actions

    window_open()
    monkeypatch.setattr(actions, "_hits_interface", lambda x, y, beat: True)
    code, out = run_cli(
        ["batch", "--steps", json.dumps([{"kind": "click", "x": 10, "y": 10, "screen": True}])],
        capsys,
    )
    assert code == 2
    assert "Interface window" in (out.get("error") or out.get("reason") or out.get("refused") or "")


def test_cli_batch_approve_each_waits_and_honors_deny(approval_loopback, capsys):
    from iface.approvals import ApprovalOffice

    office: ApprovalOffice = approval_loopback
    office.approve_each = True
    window_open()
    stop = threading.Event()
    beat = threading.Thread(target=keep_window_open, args=(stop,), daemon=True)
    beat.start()
    result: dict = {}

    def worker():
        from iface.cli import main
        import io
        from contextlib import redirect_stdout

        buf = io.StringIO()
        with redirect_stdout(buf):
            result["code"] = main(["batch", "--steps", '[{"kind":"key","keys":"enter"}]'])
        result["out"] = json.loads(buf.getvalue().strip().splitlines()[-1])

    thread = threading.Thread(target=worker)
    thread.start()
    deadline = time.time() + 3
    pending = []
    while time.time() < deadline:
        pending = office.pending()
        if pending:
            break
        time.sleep(0.05)
    assert pending and pending[0]["kind"] == "batch"
    office.decide(pending[0]["nonce"], False, "denied by the user")
    thread.join(3)
    stop.set()
    assert result["code"] == 2
    assert result["out"]["stopped"] is True
    assert result["out"]["completed"] == 0


def test_cli_batch_wait_timeout(capsys, monkeypatch):
    from iface.batch import run_batch
    from iface.wait import WaitTimeout

    window_open()

    def boom(step, should_cancel):
        raise WaitTimeout(0.2)

    with pytest.raises(Exception) as caught:
        run_batch(
            [{"kind": "wait", "window": "Nope", "timeout": 0.2, "interval": 0.05}],
            should_cancel=lambda: False,
            run_wait=boom,
        )
    assert caught.value.code == 3


def test_confirm_validate_and_countdown():
    from iface.confirm import ConfirmCanceled, ConfirmError, decide, start, validate, wait_for_decision

    spec = validate("Send email to Bob?", 0, "wait")
    assert spec["mode"] == "wait" and spec["seconds"] == 0
    assert validate("Go?", None, "countdown")["seconds"] == 8
    with pytest.raises(ConfirmError):
        validate("", 1, "wait")

    record = start(spec)
    decide("continued", "ok")
    clock = {"t": 0.0}

    def now():
        return clock["t"]

    def sleep(dt):
        clock["t"] += dt

    done = wait_for_decision(record, should_stop=lambda: None, sleep=sleep, now=now)
    assert done["status"] == "continued"

    record = start(validate("Sure?", 1, "countdown"))
    clock["t"] = 0.0
    done = wait_for_decision(record, should_stop=lambda: None, sleep=sleep, now=now, poll=0.5)
    assert done["status"] == "continued"

    record = start(validate("Sure?", 0, "wait"))
    decide("canceled", "canceled by Esc")
    with pytest.raises(ConfirmCanceled, match="Esc"):
        wait_for_decision(record, should_stop=lambda: None, sleep=sleep, now=now)


def test_cli_confirm_continue_and_cancel(capsys):
    from iface import confirm

    window_open()
    stop = threading.Event()
    beat = threading.Thread(target=keep_window_open, args=(stop,), daemon=True)
    beat.start()
    result: dict = {}

    def worker():
        from iface.cli import main
        import io
        from contextlib import redirect_stdout

        buf = io.StringIO()
        with redirect_stdout(buf):
            result["code"] = main(["confirm", "--message", "Send email to Bob?"])
        result["out"] = json.loads(buf.getvalue().strip().splitlines()[-1])

    thread = threading.Thread(target=worker)
    thread.start()
    deadline = time.time() + 3
    while time.time() < deadline and not confirm.pending():
        time.sleep(0.05)
    assert confirm.pending()
    confirm.decide("continued", "continued by the user")
    thread.join(3)
    assert result["code"] == 0 and result["out"]["done"] == "continued"

    result.clear()
    thread = threading.Thread(target=worker)
    thread.start()
    deadline = time.time() + 3
    while time.time() < deadline and not confirm.pending():
        time.sleep(0.05)
    confirm.decide("canceled", "canceled by the user")
    thread.join(3)
    stop.set()
    assert result["code"] == 2 and result["out"]["canceled"] is True


def test_speed_presets_and_glide():
    from iface.speed import glide_points, parse_speed, save, timing

    assert parse_speed("slow") == "deliberate"
    assert timing("fast")["move_steps"] == 1
    assert timing("deliberate")["type_delay"] > timing("fast")["type_delay"]
    path = glide_points((0, 0), (10, 0), 5)
    assert path[0][0] > 0 and path[-1] == (10, 0)
    assert save("fast") == "fast"
    assert timing()["move_steps"] == 1


def test_voice_fallback_and_injected_runner():
    from iface.voice import VoiceError, dictate

    assert dictate(runner=lambda _s: "hello bot") == "hello bot"
    with pytest.raises(VoiceError):
        dictate(runner=lambda _s: "")
    if sys.platform != "win32":
        with pytest.raises(VoiceError, match="Windows"):
            dictate()


def test_hud_prompt_writes_bridge_and_reads_reply(home):
    from iface.bridge_client import pending, read_reply, reply, submit_user_prompt

    window_open()
    rid = submit_user_prompt("open notepad")
    reqs = pending()
    assert reqs and reqs[0]["id"] == rid
    assert reqs[0]["messages"][0]["content"] == "open notepad"
    assert read_reply(rid) is None
    reply(rid, "Opening Notepad now.")
    assert read_reply(rid) == "Opening Notepad now."


def test_window_confirm_toast_and_prompt(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from iface import confirm, state
    from iface.bridge_client import pending, reply
    from iface.gui import InterfaceWindow

    app = QApplication.instance() or QApplication([])
    win = InterfaceWindow()
    win.show()
    app.processEvents()
    confirm.start(confirm.validate("Delete the draft?", 0, "wait"))
    win.poll()
    assert win.confirm_panel.isVisible()
    win.answer_confirm(True)
    assert confirm.load()["status"] == "continued"

    win.set_speed("deliberate")
    assert win.speed == "deliberate"
    win.prompt_edit.setText("summarize the page")
    win.submit_prompt()
    reqs = pending()
    assert reqs and "summarize the page" in reqs[0]["messages"][0]["content"]
    reply(reqs[0]["id"], "The page is a draft.")
    win._poll_prompt()
    assert "draft" in win.prompt_reply
    win.show_compact_hud()
    win.toggle_prompt()
    assert win.hud.prompt_open
    win.close()
    app.processEvents()
    assert not state.Heartbeat.load().alive()
