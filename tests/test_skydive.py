"""HUD, annotate, Esc-Esc kill, and mouse-takeover helpers. No real input."""
from __future__ import annotations

import json
import os
import sys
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


def window_open():
    from iface import state

    state.Heartbeat(pid=os.getpid(), ts=time.time(), hwnd=4242).save()


def run_cli(argv, capsys):
    from iface.cli import main

    code = main(argv)
    out = capsys.readouterr().out.strip().splitlines()
    return code, json.loads(out[-1]) if out else {}


# --- HUD placement -----------------------------------------------------------


def test_hud_defaults_to_top_center_and_snaps():
    from iface.hud import hud_position, nearest_anchor, normalize_anchor

    screen = (0, 0, 1920, 1080)
    assert hud_position(screen, (420, 52), "top-center") == (750, 14)
    assert hud_position(screen, (420, 52), "top-left") == (14, 14)
    assert hud_position(screen, (420, 52), "top-right") == (1486, 14)
    assert nearest_anchor(screen, (20, 14, 420, 52)) == "top-left"
    assert nearest_anchor(screen, (750, 14, 420, 52)) == "top-center"
    assert nearest_anchor(screen, (1480, 14, 420, 52)) == "top-right"
    assert normalize_anchor("TOP_RIGHT") == "top-right"


def test_hud_status_mentions_mouse_pause():
    from iface.hud import status_text

    text, color = status_text(killed=False, paused=True, pause_reason="mouse")
    assert text == "PAUSED · mouse" and color == "#f5c97a"
    assert status_text(killed=False, paused=False, approve_each=False)[0] == "ARMED · unattended"


# --- hotkey ------------------------------------------------------------------


def test_hotkey_parse_and_fallback_when_taken():
    from iface.hotkey import HotkeyError, hotkey_candidates, parse_hotkey, register_with_fallback

    mods, vk, label = parse_hotkey("Ctrl+Space")
    assert label == "ctrl+space" and vk == 0x20 and mods & 0x0002
    with pytest.raises(HotkeyError):
        parse_hotkey("space")
    assert hotkey_candidates("ctrl+space")[0] == "ctrl+space"
    taken = {"ctrl+space"}

    def register(_hwnd, mods, vk):
        # Reconstruct a label from vk: space=0x20
        if vk == 0x20 and not (mods & 0x0004) and not (mods & 0x0001):
            return False
        return True

    chosen, tried = register_with_fallback(1, "ctrl+space", register=register)
    assert chosen == "ctrl+shift+space"
    assert tried[0] == "ctrl+space"
    assert "ctrl+space" in taken


# --- Esc Esc and mouse takeover ---------------------------------------------


def test_hook_ctypes_signatures_are_64bit_safe():
    import ctypes
    from ctypes import wintypes

    from iface.hooks import bind_hook_apis, hook_module_handle

    class Fn:
        argtypes = None
        restype = None

    class Dll:
        def __init__(self, *names):
            for name in names:
                setattr(self, name, Fn())

    user32 = Dll("SetWindowsHookExW", "CallNextHookEx", "UnhookWindowsHookEx")
    kernel32 = Dll("GetModuleHandleW")
    factory = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
    proc = factory(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
    bind_hook_apis(user32, kernel32, proc)

    assert kernel32.GetModuleHandleW.argtypes == [wintypes.LPCWSTR]
    assert kernel32.GetModuleHandleW.restype is wintypes.HMODULE
    assert user32.SetWindowsHookExW.argtypes == [
        ctypes.c_int,
        proc,
        wintypes.HINSTANCE,
        wintypes.DWORD,
    ]
    assert user32.SetWindowsHookExW.restype is wintypes.HHOOK
    assert user32.CallNextHookEx.argtypes == [
        wintypes.HHOOK,
        ctypes.c_int,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    assert user32.CallNextHookEx.restype is ctypes.c_ssize_t
    assert user32.UnhookWindowsHookEx.argtypes == [wintypes.HHOOK]
    assert user32.UnhookWindowsHookEx.restype is wintypes.BOOL
    assert ctypes.sizeof(wintypes.HMODULE) == ctypes.sizeof(ctypes.c_void_p)
    assert ctypes.sizeof(wintypes.HHOOK) == ctypes.sizeof(ctypes.c_void_p)
    assert ctypes.sizeof(ctypes.c_ssize_t) == ctypes.sizeof(ctypes.c_void_p)

    class Kernel:
        def GetModuleHandleW(self, _name):
            return 0x7FF629D50000

    assert hook_module_handle(Kernel()) == 0x7FF629D50000

    hooks_src = (ROOT / "iface" / "hooks.py").read_text(encoding="utf-8")
    gui_src = (ROOT / "iface" / "gui.py").read_text(encoding="utf-8")
    assert "bind_hook_apis" in hooks_src
    assert "GetModuleHandleW" not in gui_src
    assert "install_hooks" in gui_src and "hooked is False" in gui_src
    iface = ROOT / "iface"
    for path in iface.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        if path.name == "hooks.py":
            continue
        assert "SetWindowsHookExW" not in text
        assert "CallNextHookEx" not in text
        assert "UnhookWindowsHookEx" not in text
        assert "GetModuleHandleW" not in text


def test_double_esc_kills_only_inside_the_window():
    from iface.hooks import DoubleEscDetector

    det = DoubleEscDetector(window_s=0.5)
    assert det.on_esc(1.00, True) is False
    assert det.on_esc(1.05, False) is False
    assert det.on_esc(1.40, True) is True
    det.reset()
    assert det.on_esc(2.00, True) is False
    assert det.on_esc(2.05, False) is False
    assert det.on_esc(2.70, True) is False  # too slow: this is a new first tap
    det.reset()
    assert det.on_esc(3.00, True, injected=True) is False
    assert det.on_esc(3.10, True, injected=True) is False
    det.reset()
    assert det.on_esc(4.00, True) is False
    assert det.on_esc(4.10, True) is False  # key repeat, still held


def test_mouse_takeover_ignores_injected_and_jitter():
    from iface.hands import INPUT_EXTRA
    from iface.hooks import MouseTakeoverDetector, should_watch_mouse

    det = MouseTakeoverDetector(threshold=5)
    assert det.on_move(100, 100) is False
    assert det.on_move(102, 101) is False  # 1-2 px desk vibration
    assert det.on_move(110, 100) is True
    det.reset(110, 100)
    assert det.on_move(200, 200, extra=INPUT_EXTRA) is False
    assert det.on_move(201, 200) is False
    assert det.on_move(210, 200, injected=True) is False
    assert should_watch_mouse(enabled=True, killed=False, paused=False, approve_each=False, executing=False)
    assert should_watch_mouse(enabled=True, killed=False, paused=False, approve_each=True, executing=True)
    assert not should_watch_mouse(enabled=True, killed=False, paused=False, approve_each=True, executing=False)
    assert not should_watch_mouse(enabled=False, killed=False, paused=False, approve_each=False, executing=True)
    assert not should_watch_mouse(enabled=True, killed=True, paused=False, approve_each=False, executing=True)


# --- annotate ----------------------------------------------------------------


def test_annotate_validate_aliases_and_store(home):
    from iface.annotate import apply, load_store, validate
    from iface.annotate import AnnotateError

    circle = validate("ring", {"x": 10, "y": 20, "screen": True, "id": "save", "color": "amber", "ttl": 2})
    assert circle["kind"] == "circle" and circle["color"] == "#f5c97a" and circle["id"] == "save"
    store = apply(circle, now=1000.0)
    assert store["items"][0]["sx"] == 10 and store["items"][0]["expires"] == 1002.0
    moved = validate("circle", {"x": 30, "y": 40, "screen": True, "id": "save"})
    store = apply(moved, now=1001.0)
    assert len(store["items"]) == 1 and store["items"][0]["sx"] == 30
    apply(validate("remove", {"id": "save"}))
    assert load_store()["items"] == []
    apply(validate("box", {"x": 1, "y": 2, "x2": 8, "y2": 9, "screen": True, "id": "r1"}))
    apply(validate("clear", {}))
    assert load_store()["items"] == []
    with pytest.raises(AnnotateError, match="label needs"):
        validate("label", {"x": 1, "y": 2, "screen": True})
    with pytest.raises(AnnotateError, match="--screen or --space"):
        validate("point", {"x": 1, "y": 2, "screen": True, "space": "100x100"})


def test_annotate_maps_screenshot_coords():
    from iface.annotate import resolve_item, validate

    shot = {"vx": 0, "vy": 0, "vw": 2560, "vh": 1440, "iw": 1280, "ih": 720}
    item = resolve_item(validate("point", {"x": 640, "y": 360}), shot)
    assert (item["sx"], item["sy"]) == (1280, 720)


def test_cli_annotate_is_read_only_and_needs_the_window(home, capsys):
    from iface import state

    code, out = run_cli(["annotate", "circle", "10", "20", "--screen"], capsys)
    assert code == 2 and "not open" in out["refused"]
    window_open()
    code, out = run_cli(["annotate", "label", "40", "50", "--screen", "--text", "Save", "--id", "tip"], capsys)
    assert code == 0 and out["id"] == "tip" and out["count"] == 1
    stored = json.loads((state.home() / "annotations.json").read_text(encoding="utf-8"))
    assert stored["items"][0]["text"] == "Save"
    code, out = run_cli(["annotate", "clear"], capsys)
    assert code == 0 and out["count"] == 0
    state.Control(paused=True).save()
    code, out = run_cli(["annotate", "point", "1", "1", "--screen"], capsys)
    assert code == 2 and "paused" in out["refused"]


def test_overlay_hwnd_is_not_an_interface_hit(monkeypatch):
    from iface.actions import _is_interface_hwnd
    from iface.state import Heartbeat

    beat = Heartbeat(pid=70, ts=time.time(), hwnd=4242, overlay_hwnd=7777)
    monkeypatch.setattr("iface.hands.root_hwnd", lambda hwnd: int(hwnd))
    monkeypatch.setattr("iface.hands.window_process_id", lambda hwnd: 70)
    assert _is_interface_hwnd(7777, beat) is False
    assert _is_interface_hwnd(4242, beat) is True
    assert _is_interface_hwnd(8888, beat) is True  # another window in the Interface process


def test_overlay_rect_prefers_monitor_then_virtual():
    from iface.annotate import overlay_rect

    monitors = [
        {"left": -1920, "top": 0, "width": 1920, "height": 1080, "primary": False, "dpi": 96, "device": "A"},
        {"left": 0, "top": 0, "width": 2560, "height": 1440, "primary": True, "dpi": 96, "device": "B"},
    ]
    assert overlay_rect(monitor="primary", monitors=monitors) == (0, 0, 2560, 1440)
    assert overlay_rect(monitors=monitors) == (-1920, 0, 4480, 1440)


# --- window compact HUD ------------------------------------------------------


def test_compact_hud_keeps_heartbeat_and_approvals(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from iface import state
    from iface.approvals import build_payload
    from iface.gui import InterfaceWindow

    app = QApplication.instance() or QApplication([])
    win = InterfaceWindow()
    win.show()
    app.processEvents()
    win.show_compact_hud()
    app.processEvents()
    win.heartbeat()
    beat = state.Heartbeat.load()
    assert beat.alive() and beat.compact is True
    assert win.compact and not win.isVisible()
    payload = build_payload("key", {"keys": "enter"}, "key enter", 30)
    win.office.submit(payload)
    win.poll()
    assert win.current and win.hud.approve_btn.isVisible()
    win.hud.approve_btn.click()
    granted = win.office.try_result(payload["nonce"])
    assert granted and granted["approved"] is True
    win.pause_from_mouse()
    assert win.paused and win.pause_reason == "mouse"
    assert "mouse" in win.state_lab.text()
    win.toggle_pause()
    assert not win.paused
    win.show_full_window()
    app.processEvents()
    assert win.isVisible() and not win.compact
    win.close()
    app.processEvents()
    assert not state.Heartbeat.load().alive()
