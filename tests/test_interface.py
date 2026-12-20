"""Interface checks that run anywhere (no real mouse, keyboard, or screen).

    python -m pytest tests -q
"""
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

    state.Control(approve_each=False).save()
    yield tmp_path


REAL_RUN = None
_FOCUS_BLOCKED = None


_office_box: dict = {}


@pytest.fixture(autouse=True)
def approval_loopback(monkeypatch):
    """Approvals stay in memory. Hello is stubbed so Linux can exercise the CLI."""
    from iface import approvals, hello

    office = approvals.ApprovalOffice()
    office.approve_each = False  # GUI memory, not control.json
    _office_box["office"] = office

    def transact(payload, timeout):
        office.submit(payload)
        if not approvals.settle(office, payload):
            return approvals.wait_for_decision(office, payload, timeout)
        return office.try_result(str(payload["nonce"]))

    monkeypatch.setattr(approvals, "transact", transact)
    monkeypatch.setattr(hello, "confirm_for_window", lambda *_args, **_kwargs: None)


@pytest.fixture(autouse=True)
def no_real_input(monkeypatch):
    """Never touch the real mouse, keyboard, or screen, even when run on Windows."""
    global REAL_RUN
    from iface import actions

    REAL_RUN = REAL_RUN or actions.run
    ran: list = []

    def fake_run(kind, a, *, should_cancel, out="", screen_points=None):
        ran.append((kind, a))
        return {"done": f"fake {kind}"}

    monkeypatch.setattr(actions, "run", fake_run)
    # Production refuses a missing foreground after a short retry (N5). CLI
    # tests stub the keyboard guard so they can run without a mocked user32.
    global _FOCUS_BLOCKED
    if _FOCUS_BLOCKED is None:
        _FOCUS_BLOCKED = actions._focus_blocked
    monkeypatch.setattr(actions, "foreground_hwnd", lambda: 8)
    monkeypatch.setattr(actions, "_focus_blocked", lambda *a, **k: None)
    return ran


def window_open(rect=None, hwnd=4242):
    from iface import state

    state.Heartbeat(pid=os.getpid(), ts=time.time(), hwnd=hwnd, rect=rect).save()


def keep_window_open(stop: threading.Event):
    while not stop.is_set():
        window_open()
        time.sleep(0.5)


def run_cli(argv, capsys):
    from iface.cli import main

    code = main(argv)
    out = capsys.readouterr().out.strip().splitlines()
    return code, json.loads(out[-1]) if out else {}


# --- validation --------------------------------------------------------------


def test_validate_click_and_double():
    from iface.actions import validate

    a = validate("click", {"x": "10.4", "y": 20, "double": True})
    assert (a["x"], a["y"], a["clicks"], a["button"]) == (10, 20, 2, "left")
    assert validate("click", {"x": 1, "y": 2, "button": "RIGHT"})["button"] == "right"


@pytest.mark.parametrize(
    "kind,args,msg",
    [
        ("click", {"x": "a", "y": 1}, "x must be a number"),
        ("click", {"x": 1, "y": 1, "button": "side"}, "button"),
        ("type", {"text": ""}, "needs text"),
        ("type", {"text": "x" * 2001}, "over 2000"),
        ("key", {"keys": " + "}, "empty keys"),
        ("focus", {"title": "  "}, "needs a window title"),
        ("scroll", {"x": 1}, "both x and y"),
        ("format_disk", {}, "unknown action"),
    ],
)
def test_validate_rejects(kind, args, msg):
    from iface.actions import ActionError, validate

    with pytest.raises(ActionError, match=msg):
        validate(kind, args)


def test_validate_clamps_scroll_and_normalizes_keys():
    from iface.actions import validate

    assert validate("scroll", {"dy": -50})["dy"] == -10
    assert validate("key", {"keys": "Ctrl + S"})["keys"] == "ctrl+s"


def test_summaries_are_readable():
    from iface.actions import summarize, validate

    assert summarize("click", validate("click", {"x": 5, "y": 6, "button": "right"})) == "right click at image (5,6)"
    assert summarize("drag", validate("drag", {"x": 1, "y": 2, "x2": 3, "y2": 4, "screen": True})) == "drag screen (1,2) -> (3,4)"
    assert "type 5 chars" in summarize("type", validate("type", {"text": "hello"}))


# --- coordinates -------------------------------------------------------------


SHOT = {"vx": -1920, "vy": 0, "vw": 3840, "vh": 1080, "iw": 1280, "ih": 360}


def test_image_to_screen_uses_last_shot():
    from iface.actions import to_screen

    assert to_screen(0, 0, screen=False, shot=SHOT) == (-1920, 0)
    assert to_screen(640, 180, screen=False, shot=SHOT) == (0, 540)
    assert to_screen(77, 88, screen=True, shot=None) == (77, 88)


def test_image_point_outside_shot_or_no_shot():
    from iface.actions import ActionError, to_screen

    with pytest.raises(ActionError, match="outside the last screenshot"):
        to_screen(1280, 10, screen=False, shot=SHOT)
    with pytest.raises(ActionError, match="no screenshot yet"):
        to_screen(1, 1, screen=False, shot=None)


def test_self_guard_blocks_clicks_on_interface_and_keys_when_focused(monkeypatch):
    from iface import actions
    from iface.actions import ActionError, guard_self
    from iface.state import Heartbeat

    if _FOCUS_BLOCKED is not None:
        monkeypatch.setattr(actions, "_focus_blocked", _FOCUS_BLOCKED)
    beat = Heartbeat(pid=1, ts=time.time(), hwnd=99, rect=(100, 100, 600, 700))
    # Click refusal is decided by the window under the point, not the rect.
    monkeypatch.setattr(actions, "_hits_interface", lambda x, y, _beat: (x, y) == (300, 300))
    monkeypatch.setattr(actions, "_hits_credential", lambda *a, **k: False)
    monkeypatch.setattr(actions, "_is_interface_hwnd", lambda hwnd, beat: int(hwnd or 0) == int(beat.hwnd or 0))
    monkeypatch.setattr(actions, "_hwnd_is_credential", lambda hwnd: False)
    with pytest.raises(ActionError, match="on the Interface window"):
        guard_self("click", [(300, 300)], beat, foreground=1)
    with pytest.raises(ActionError, match="keyboard focus"):
        guard_self("key", [], beat, foreground=99)
    guard_self("click", [(900, 300)], beat, foreground=99)  # elsewhere is fine
    guard_self("key", [], beat, foreground=5)


# --- gate --------------------------------------------------------------------


def test_gate_fails_closed():
    from iface.state import Control, Heartbeat, gate

    now = time.time()
    live = Heartbeat(pid=1, ts=now)
    assert "not open" in gate(Control(), Heartbeat(), now)
    assert "not open" in gate(Control(), Heartbeat(pid=1, ts=now - 30), now)
    assert "kill switch" in gate(Control(killed=True), live, now)
    assert "paused" in gate(Control(paused=True), live, now)
    assert gate(Control(), live, now) is None


def test_control_defaults_to_approve_each(home):
    from iface import state

    (state.home() / "control.json").unlink()
    assert state.Control.load().approve_each is True


def test_log_offsets(home):
    from iface import state

    state.log_event("click", "done", "one")
    entries, off = state.read_log(0)
    assert [e["detail"] for e in entries] == ["one"]
    state.log_event("key", "done", "two", {"text": "z" * 999})
    entries, off2 = state.read_log(off)
    assert [e["detail"] for e in entries] == ["two"] and off2 > off
    assert len(entries[0]["args"]["text"]) < 400


# --- CLI ---------------------------------------------------------------------


def test_cli_parsing_maps_to_actions():
    from iface.cli import action_args, build_parser

    p = build_parser()
    assert action_args(p.parse_args(["click", "10", "20", "--double", "--button", "right"])) == (
        "click", {"x": 10.0, "y": 20.0, "button": "right", "double": True, "screen": False, "space": None})
    assert action_args(p.parse_args(["drag", "1", "2", "3", "4", "--screen"]))[1]["screen"] is True
    assert action_args(p.parse_args(["scroll", "--dy", "5", "--at", "7", "8"]))[1] == {"dy": 5, "screen": False, "space": None, "x": 7.0, "y": 8.0}
    assert action_args(p.parse_args(["key", "ctrl+s"])) == ("key", {"keys": "ctrl+s"})
    assert action_args(p.parse_args(["screenshot", "--window", "Notepad", "--controls"]))[1]["window"] == "Notepad"
    assert action_args(p.parse_args(["focus", "PCSX2"])) == ("focus", {"title": "PCSX2"})
    assert action_args(p.parse_args(["click", "5", "6", "--space", "1024x576"]))[1]["space"] == "1024x576"
    assert action_args(p.parse_args(["screenshot", "--max-width", "1024"]))[1]["max_width"] == 1024
    assert action_args(p.parse_args(["screenshot", "--scale", "0.8"]))[1]["scale"] == 0.8


def test_cli_type_from_file(tmp_path):
    from iface.cli import action_args, build_parser

    f = tmp_path / "t.txt"
    f.write_text("héllo\nworld", encoding="utf-8")
    assert action_args(build_parser().parse_args(["type", "--text-file", str(f)]))[1]["text"] == "héllo\nworld"


def test_cli_bad_args_exit_nonzero(capsys):
    from iface.cli import main

    assert main(["click", "nope"]) == 2  # argparse usage error
    assert main([]) == 2


def test_cli_refuses_without_window(capsys):
    code, out = run_cli(["key", "enter"], capsys)
    assert code == 2 and "not open" in out["refused"]


def test_cli_refuses_when_killed(capsys):
    from iface import state

    window_open()
    # The file says the kill is off. The window memory is what refuses.
    state.Control(killed=False, paused=False, approve_each=False).save()
    _office_box["office"].killed = True
    code, out = run_cli(["key", "enter"], capsys)
    assert code == 2 and "kill switch" in out["refused"]
    assert state.Control.load().killed is False


def test_cli_click_needs_a_screenshot_first(capsys):
    window_open()
    code, out = run_cli(["click", "5", "5"], capsys)
    assert code == 1 and "no screenshot yet" in out["error"]


def _rect_hit_test(monkeypatch):
    """Hit-test by the heartbeat rectangle, as if Interface were the window on top.

    The real test uses WindowFromPoint, which has no Interface window to find
    in a test run, so these CLI tests stand in for it on every platform.
    """
    from iface import actions

    def hits(x, y, beat):
        rect = beat.rect
        return bool(rect) and rect[0] <= x < rect[2] and rect[1] <= y < rect[3]

    monkeypatch.setattr(actions, "_hits_interface", hits)
    monkeypatch.setattr(actions, "_hits_credential", lambda *a, **k: False)


def test_cli_refuses_click_on_interface_window(capsys, monkeypatch):
    _rect_hit_test(monkeypatch)
    window_open(rect=(0, 0, 500, 500))
    code, out = run_cli(["click", "10", "10", "--screen"], capsys)
    assert code == 2 and "Interface window" in out["error"]


def test_cli_gate_passes_and_runs(no_real_input, capsys):
    window_open()
    code, out = run_cli(["key", "Ctrl+S"], capsys)
    assert code == 0 and out["done"] == "fake key"
    assert no_real_input == [("key", {"keys": "ctrl+s", "screen": False})]


@pytest.mark.skipif(sys.platform == "win32", reason="checks the non-Windows path")
def test_real_run_needs_windows():
    from iface.actions import ActionError

    with pytest.raises(ActionError, match="needs Windows"):
        REAL_RUN("key", {"keys": "enter"}, should_cancel=lambda: False)


def test_click_maps_through_last_screenshot(no_real_input, capsys, monkeypatch):
    from iface import actions, state

    monkeypatch.setattr(actions, "_hits_interface", lambda *a, **k: False)
    monkeypatch.setattr(actions, "_hits_credential", lambda *a, **k: False)

    window_open(rect=(5000, 5000, 5100, 5100))
    state.save_last_shot(dict(SHOT, path="x.png"))
    code, out = run_cli(["click", "640", "180", "--double"], capsys)
    assert code == 0
    kind, a = no_real_input[0]
    assert kind == "click" and a["clicks"] == 2 and (a["x"], a["y"]) == (640, 180)


# --- screenshot size and coordinate spaces ------------------------------------

SHOT_720 = {"vx": 0, "vy": 0, "vw": 2560, "vh": 1440, "iw": 1280, "ih": 720}


@pytest.mark.parametrize(
    "vw,vh,kw,want",
    [
        (2560, 1440, {}, (1280, 720)),                      # default: long edge 1280, like hands_on
        (2560, 1440, {"max_width": 1024}, (1024, 576)),
        (2560, 1440, {"scale": 0.8}, (1024, 576)),
        (1920, 1080, {"max_width": 1000}, (1000, 562)),     # width is exact, height keeps aspect
        (1920, 1080, {"max_width": 4000}, (1920, 1080)),    # never larger than the physical capture
        (1920, 1080, {"scale": 3.0}, (1920, 1080)),
        (3840, 1080, {"max_width": 1024, "scale": 0.5}, (640, 180)),  # both: the smaller wins
        (800, 1200, {"max_width": 400}, (400, 600)),        # portrait window
        (1920, 1200, {}, (1280, 800)),                      # 16:10, long edge 1280
    ],
)
def test_shot_size(vw, vh, kw, want):
    from iface.actions import shot_size

    assert shot_size(vw, vh, **kw) == want


def test_validate_screenshot_size_options():
    from iface.actions import ActionError, validate

    a = validate("screenshot", {"max_width": 1024, "scale": 0})
    assert a["max_width"] == 1024 and "scale" not in a
    assert validate("screenshot", {"scale": "0.8"})["scale"] == 0.8
    for bad in ({"max_width": 10}, {"max_width": 99999}, {"scale": 0}, {"scale": 9}, {"scale": "x"}):
        if bad == {"scale": 0}:
            assert "scale" not in validate("screenshot", bad)
            continue
        with pytest.raises(ActionError):
            validate("screenshot", bad)


def test_parse_space():
    from iface.actions import ActionError, parse_space

    assert parse_space("1024x576") == (1024, 576)
    assert parse_space(" 1024X576 ") == (1024, 576)
    assert parse_space([800, 450]) == (800, 450)
    for bad in ("1024", "axb", "0x5", "1024x576x2"):
        with pytest.raises(ActionError):
            parse_space(bad)


def test_space_maps_viewer_coords_to_the_saved_image():
    from iface.actions import ActionError, to_screen

    # the viewer showed the 1280x720 shot at 1024x576: viewer (512,288) == image (640,360)
    assert to_screen(512, 288, screen=False, shot=SHOT_720, space="1024x576") == to_screen(
        640, 360, screen=False, shot=SHOT_720
    ) == (1280, 720)
    assert to_screen(1023, 575, screen=False, shot=SHOT_720, space=(1024, 576)) == (2558, 1438)
    # the original bug: viewer coords used as image coords land in the wrong place
    assert to_screen(512, 288, screen=False, shot=SHOT_720) == (1024, 576)
    with pytest.raises(ActionError, match="aspect ratio"):
        to_screen(10, 10, screen=False, shot=SHOT_720, space="1024x768")
    with pytest.raises(ActionError, match="outside the 1024x576 space"):
        to_screen(1024, 10, screen=False, shot=SHOT_720, space="1024x576")
    with pytest.raises(ActionError, match="no screenshot yet"):
        to_screen(1, 1, screen=False, shot=None, space="1024x576")


def test_space_and_screen_are_exclusive(capsys):
    from iface.actions import ActionError, validate

    with pytest.raises(ActionError, match="not both"):
        validate("click", {"x": 1, "y": 1, "screen": True, "space": "10x10"})
    from iface.cli import main

    window_open()
    assert main(["click", "1", "1", "--screen", "--space", "10x10"]) == 2  # argparse usage error


def test_cli_click_and_drag_with_space(no_real_input, capsys, monkeypatch):
    from iface import actions, state

    monkeypatch.setattr(actions, "_hits_interface", lambda *a, **k: False)
    monkeypatch.setattr(actions, "_hits_credential", lambda *a, **k: False)

    window_open(rect=(5000, 5000, 5100, 5100))
    state.save_last_shot(dict(SHOT_720, path="x.png"))
    code, out = run_cli(["click", "512", "288", "--space", "1024x576"], capsys)
    assert code == 0
    kind, a = no_real_input[-1]
    assert kind == "click" and a["space"] == [1024, 576]
    assert actions.points_of(kind, a, state.load_last_shot()) == [(1280, 720)]
    code, out = run_cli(["drag", "0", "0", "512", "288", "--space", "1024x576"], capsys)
    assert code == 0
    kind, a = no_real_input[-1]
    assert actions.points_of(kind, a, state.load_last_shot()) == [(0, 0), (1280, 720)]
    assert "1024x576" in actions.summarize(kind, a)
    code, out = run_cli(["scroll", "--dy", "-2", "--at", "512", "288", "--space", "1024x576"], capsys)
    assert code == 0 and actions.points_of("scroll", no_real_input[-1][1], state.load_last_shot()) == [(1280, 720)]


def test_cli_space_self_guard_uses_mapped_point(capsys, monkeypatch):
    from iface import state

    _rect_hit_test(monkeypatch)

    window_open(rect=(1200, 650, 1400, 800))  # Interface sits where viewer (512,288) maps to
    state.save_last_shot(dict(SHOT_720, path="x.png"))
    code, out = run_cli(["click", "512", "288", "--space", "1024x576"], capsys)
    assert code == 2 and "Interface window" in out["error"]


def test_cli_screenshot_passes_size_options(no_real_input, capsys):
    window_open()
    code, out = run_cli(["screenshot", "--max-width", "1024"], capsys)
    assert code == 0
    assert no_real_input[-1] == ("screenshot", {"window": "", "no_cursor": False, "controls": False,
                                                "max_width": 1024, "include_overlay": False, "screen": False})
    code, out = run_cli(["screenshot", "--scale", "0.8"], capsys)
    assert no_real_input[-1][1]["scale"] == 0.8 and "max_width" not in no_real_input[-1][1]


def test_screenshot_run_records_the_saved_size(home, monkeypatch):
    """The real run() path, with only the screen grab faked: last_shot must match the saved image."""
    from iface import actions, hands as H, state

    monkeypatch.setattr(actions, "_need_windows", lambda: None)
    seen = {}

    def fake_capture(region=None, mark_cursor=True, size_for=None):
        vw, vh = 2560, 1440
        iw, ih = size_for(vw, vh) if size_for else (1280, 720)
        seen["size"] = (iw, ih)
        p = home / f"cap-{iw}.png"
        p.write_bytes(b"png")
        return H.Shot({"path": str(p)}, 0, 0, vw, vh, iw, ih)

    monkeypatch.setattr(H, "capture_screen", fake_capture)
    out = home / "s.png"
    res = REAL_RUN("screenshot", actions.validate("screenshot", {"max_width": 1024}),
                   should_cancel=lambda: False, out=str(out))
    assert seen["size"] == (1024, 576) and out.exists()
    shot = state.load_last_shot()
    assert (shot["iw"], shot["ih"], shot["space"], shot["max_width"]) == (1024, 576, "1024x576", 1024)
    assert res["space"] == "1024x576"
    # image coords now refer to the 1024x576 image
    assert actions.to_screen(512, 288, screen=False, shot=shot) == (1280, 720)
    REAL_RUN("screenshot", actions.validate("screenshot", {}), should_cancel=lambda: False, out=str(out))
    shot = state.load_last_shot()
    assert (shot["iw"], shot["ih"], shot["max_width"], shot["scale"]) == (1280, 720, None, None)


def _answer_first(approved: bool, stop: threading.Event):
    office = _office_box["office"]
    while not stop.is_set():
        window_open()
        reqs = office.pending()
        if reqs:
            office.decide(reqs[0]["nonce"], approved, "approved" if approved else "denied by the user")
            return
        time.sleep(0.05)


@pytest.mark.parametrize("approved", [True, False])
def test_cli_approve_each(approved, no_real_input, capsys):
    from iface import state

    window_open()
    state.Control(approve_each=True).save()
    _office_box["office"].approve_each = True
    stop = threading.Event()
    t = threading.Thread(target=_answer_first, args=(approved, stop))
    t.start()
    code, out = run_cli(["--approve-timeout", "10", "key", "alt+tab"], capsys)
    stop.set()
    t.join()
    if approved:
        assert code == 0 and no_real_input
    else:
        assert code == 2 and "denied" in out["refused"] and not no_real_input
    kinds = [e["status"] for e in state.tail_log(10)]
    assert "asking" in kinds


def test_cli_approval_times_out(capsys):
    from iface import state

    window_open()
    state.Control(approve_each=True).save()
    _office_box["office"].approve_each = True
    code, out = run_cli(["--approve-timeout", "0.3", "key", "enter"], capsys)
    assert code == 2 and "timeout" in out["refused"]
    decisions = state.home() / "decisions"
    assert not decisions.is_dir() or not any(decisions.glob("*.json"))


def test_kill_during_approval_refuses(capsys):
    from iface import state

    window_open()
    state.Control(approve_each=True).save()
    _office_box["office"].approve_each = True

    def killer():
        time.sleep(0.3)
        _office_box["office"].killed = True

    t = threading.Thread(target=killer)
    t.start()
    code, out = run_cli(["--approve-timeout", "5", "key", "enter"], capsys)
    t.join()
    assert code == 2 and "kill switch" in out["refused"]


def test_status_reports_state(capsys):
    window_open()
    code, out = run_cli(["status"], capsys)
    assert code == 0 and out["window_open"] and out["ready"] and not out["killed"]


# --- bridge provider ---------------------------------------------------------


def test_bridge_round_trip_through_cli(home, capsys):
    from iface import bridge_client
    from iface.hands import HANDS_SYS
    from iface.media import save_encoded

    window_open()
    stop = threading.Event()
    keeper = threading.Thread(target=keep_window_open, args=(stop,))
    keeper.start()
    img = save_encoded(b"\x89PNG fake", "image/png", "hands.png")
    result: dict = {}

    def client_side():
        result["r"] = bridge_client.chat_stream(
            [{"role": "system", "content": HANDS_SYS}, {"role": "user", "content": "plan...", "attachments": [img]}],
            options={}, timeout=30,
        )

    t = threading.Thread(target=client_side)
    t.start()
    try:
        code, out = run_cli(["bridge", "pull", "--wait", "5"], capsys)
        assert code == 0 and out["request"]["kind"] == "hands"
        req = out["request"]
        shot = req["messages"][1]["images"][0]
        assert Path(shot).read_bytes() == b"\x89PNG fake"
        code, out = run_cli(["bridge", "reply", "--id", req["id"], "--text", '{"action":"click","n":1}'], capsys)
        assert code == 0, out
        t.join(10)
    finally:
        stop.set()
        keeper.join()
    assert result["r"]["message"]["content"] == '{"action":"click","n":1}'
    assert not list((home / "iface" / "bridge").glob("*"))  # mailbox cleaned up


def test_bridge_refuses_without_interface():
    from iface import bridge_client

    with pytest.raises(RuntimeError, match="not open"):
        bridge_client.ask([{"role": "user", "content": "hi"}], timeout=1)


def test_bridge_kill_ends_wait(home):
    from iface import state
    from iface import bridge_client

    window_open()
    errors = []

    def wait():
        try:
            bridge_client.ask([{"role": "user", "content": "hi"}], timeout=30)
        except RuntimeError as e:
            errors.append(str(e))

    t = threading.Thread(target=wait)
    t.start()
    time.sleep(0.5)
    state.Control(killed=True).save()
    t.join(5)
    assert errors and "kill switch" in errors[0]


def test_bridge_reply_needs_open_request(capsys):
    window_open()
    code, out = run_cli(["bridge", "reply", "--id", "abcdef012345", "--text", "x"], capsys)
    assert code == 1 and "no open bridge request" in out["error"]


# --- window (offscreen Qt) ---------------------------------------------------


def test_window_heartbeat_approval_and_kill(home, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from iface import state
    from iface.gui import InterfaceWindow

    app = QApplication.instance() or QApplication([])
    win = InterfaceWindow()
    win.show()
    app.processEvents()
    assert state.Heartbeat.load().alive()
    from iface.approvals import build_payload

    planted = state.home() / "pending"
    planted.mkdir(exist_ok=True)
    (planted / "abcdef012345.json").write_text(
        '{"id":"abcdef012345","summary":"FORGED","ts":1,"approved":true}', encoding="utf-8"
    )
    payload = build_payload("key", {"keys": "enter"}, "key enter", 30)
    win.office.submit(payload)
    win.poll()
    assert win.current and win.current["id"] == payload["id"] and win.ask_panel.isVisible()
    assert "FORGED" not in win.ask_text.text()
    win.answer(True)
    granted = win.office.try_result(payload["nonce"])
    assert granted and granted["approved"] is True
    assert not (state.home() / "decisions" / f"{payload['id']}.json").exists()
    payload2 = build_payload("key", {"keys": "enter"}, "key enter", 30)
    win.office.submit(payload2)
    win.poll()
    win.kill()
    assert state.Control.load().killed
    denied = win.office.try_result(payload2["nonce"])
    assert denied and denied["approved"] is False and "killed" in denied["note"]
    assert not win.approve_btn.focusPolicy().value  # NoFocus: keyboard cannot press it
    assert win.windowTitle() == "Interface"
    assert not win.windowIcon().isNull()
    from PySide6.QtWidgets import QLabel

    brand = win.findChild(QLabel, "Brand")
    assert brand is not None and brand.text().startswith("Interface")
    win.rearm()
    _pump(app)
    assert not state.Control.load().killed
    raw = json.loads((state.home() / "control.json").read_text(encoding="utf-8"))
    raw["killed"] = False
    raw["paused"] = False
    (state.home() / "control.json").write_text(json.dumps(raw), encoding="utf-8")
    win.kill()
    win.poll()
    assert win.killed and win.office.killed
    assert win.state_lab.text() == "KILLED"
    raw["killed"] = False
    (state.home() / "control.json").write_text(json.dumps(raw), encoding="utf-8")
    win.poll()
    assert win.killed and win.state_lab.text() == "KILLED"
    win.close()
    app.processEvents()
    assert not state.Heartbeat.load().alive()


def test_pause_cancels_a_pending_request(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from iface.approvals import build_payload
    from iface.gui import InterfaceWindow

    app = QApplication.instance() or QApplication([])
    win = InterfaceWindow()
    win.show()
    app.processEvents()
    payload = build_payload("key", {"keys": "enter"}, "key enter", 30)
    win.office.submit(payload)
    win.poll()
    assert win.current is not None
    win.toggle_pause()
    result = win.office.try_result(payload["nonce"])
    assert result and result["approved"] is False and "paused" in result["note"]
    assert win.state_lab.text() == "PAUSED"
    win.close()
    app.processEvents()


def test_a_new_window_starts_unkilled(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from iface import state
    from iface.gui import InterfaceWindow

    state.Control(killed=True, paused=True, approve_each=False).save()
    app = QApplication.instance() or QApplication([])
    win = InterfaceWindow()
    win.show()
    app.processEvents()
    assert win.killed is False and win.paused is False and win.approve_each is True
    assert win.state_lab.text() == "ARMED"
    assert state.Control.load().killed is False
    win.close()
    app.processEvents()


def test_hello_is_not_started_twice_for_one_request(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from iface.approvals import build_payload
    from iface.gui import InterfaceWindow
    import iface.hello as hello

    calls = []

    def confirm(_hwnd, message):
        calls.append(message)
        time.sleep(0.15)

    monkeypatch.setattr(hello, "confirm_for_window", confirm)
    app = QApplication.instance() or QApplication([])
    win = InterfaceWindow()
    win.show()
    app.processEvents()
    payload = build_payload("paste", {"text": "hi"}, "paste hi", 30)
    win.office.submit(payload)
    win.poll()
    win.answer(True)
    win.answer(True)
    win.poll()
    assert win.ask_panel.isHidden() or win.current is None or win.current.get("nonce") != payload["nonce"]
    _pump(app, 0.6)
    assert calls == ["paste hi"]
    win.close()
    app.processEvents()


def _pump(app, seconds: float = 1.0) -> None:
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def test_rearm_and_approve_all_fail_closed_without_hello(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from iface import hello, state
    from iface.gui import InterfaceWindow

    def deny(*_args, **_kwargs):
        raise hello.HelloUnavailable("Windows Hello is not set up, so this action was refused")

    monkeypatch.setattr(hello, "confirm_for_window", deny)
    app = QApplication.instance() or QApplication([])
    win = InterfaceWindow()
    win.show()
    app.processEvents()
    win.kill()
    epoch = win._epoch
    win.rearm()
    _pump(app)
    assert state.Control.load().killed
    assert not win.hello_lab.isHidden()
    assert "hello_opt_out" not in (state.home() / "control.json").read_text(encoding="utf-8")
    win._epoch = epoch  # the worker finished; a kill during Hello bumps this
    win.kill()
    win.rearm()
    win._epoch += 1  # window closed or kill landed while Hello was in flight
    _pump(app)
    assert state.Control.load().killed
    win._opt_out_hello()
    assert win._hello_opt_out and win.office.hello_opt_out
    win.rearm()
    _pump(app)
    assert not state.Control.load().killed
    win.approve_box.setChecked(False)
    _pump(app)
    assert win.approve_box.isChecked() is False
    assert state.Control.load().approve_each is False
    win.close()
    app.processEvents()
