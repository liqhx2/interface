"""Focus verification and click self-guard, with a mocked user32."""
from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

NOTEPAD = 100
ECHE = 200
ECHE_CHILD = 201
INTERFACE = 4242
INTERFACE_CHILD = 4243
OTHER = 9000
HELLO = 5555
TRAY_MENU = 4244
THIS_THREAD = 99
NOTEPAD_THREAD = 11
ECHE_THREAD = 22
INTERFACE_THREAD = 33
NOTEPAD_PID = 50
ECHE_PID = 60
INTERFACE_PID = 70
OTHER_PID = 80
HELLO_PID = 91
NOTEPAD_TITLE = "*tutorial.txt - Notepad"


class FakeUser32:
    def __init__(self) -> None:
        self.foreground = NOTEPAD
        self.minimized: set[int] = set()
        self.threads = {
            NOTEPAD: NOTEPAD_THREAD,
            ECHE: ECHE_THREAD,
            ECHE_CHILD: ECHE_THREAD,
            INTERFACE: INTERFACE_THREAD,
            INTERFACE_CHILD: INTERFACE_THREAD,
            OTHER: 44,
            HELLO: 55,
            TRAY_MENU: INTERFACE_THREAD,
        }
        self.pids = {
            NOTEPAD: NOTEPAD_PID,
            ECHE: ECHE_PID,
            ECHE_CHILD: ECHE_PID,
            INTERFACE: INTERFACE_PID,
            INTERFACE_CHILD: INTERFACE_PID,
            OTHER: OTHER_PID,
            HELLO: HELLO_PID,
            TRAY_MENU: INTERFACE_PID,
        }
        self.titles = {
            NOTEPAD: NOTEPAD_TITLE,
            ECHE: "Eche",
            INTERFACE: "Interface",
            OTHER: "Calculator",
            HELLO: "Windows Security",
            TRAY_MENU: "Interface",
        }
        self.classes = {
            NOTEPAD: "Notepad",
            ECHE: "Chrome_WidgetWin_1",
            ECHE_CHILD: "Chrome_WidgetWin_1",
            INTERFACE: "Qt5152QWindowIcon",
            INTERFACE_CHILD: "Qt5152QWindowIcon",
            OTHER: "CalcFrame",
            HELLO: "Credential Dialog Xaml Host",
            TRAY_MENU: "Qt5152QWindowToolSaveBits",
        }
        self.images = {
            NOTEPAD_PID: "notepad.exe",
            ECHE_PID: "eche.exe",
            INTERFACE_PID: "interface.exe",
            OTHER_PID: "calc.exe",
            HELLO_PID: "credentialuibroker.exe",
        }
        self.roots = {ECHE_CHILD: ECHE, INTERFACE_CHILD: INTERFACE}
        self.point_hwnd: dict[tuple[int, int], int] = {}
        self.cursor = (0, 0)
        self.cursor_calls: list[tuple[int, int]] = []
        self.mouse_events: list[tuple[int, int, int]] = []
        self.key_events: list[tuple[int, int, int]] = []
        self.send_extras: list[int] = []
        self.attach_calls: list[tuple[int, int, bool]] = []
        self.allow_calls: list[int] = []
        self.alt_events: list[tuple[int, int]] = []
        self.show_calls: list[tuple[int, int]] = []
        self.bring_calls: list[int] = []
        self.set_fg_ok = False
        self.set_fg_ok_on: int | None = None
        self.set_fg_calls = 0
        self.explode_set_fg = False
        self.explode_window_from_point = False
        self.explode_ancestor = False
        self.explode_cursor = False
        self.cursor_fail = False

    def GetForegroundWindow(self):
        return self.foreground

    def GetWindowThreadProcessId(self, hwnd, pid_ptr):
        hwnd = int(hwnd or 0)
        if pid_ptr is not None:
            value = int(self.pids.get(hwnd, 0))
            try:
                pid_ptr._obj.value = value
            except Exception:
                try:
                    pid_ptr[0] = value
                except Exception:
                    pass
        return int(self.threads.get(hwnd, 0))

    def AttachThreadInput(self, this, other, attach):
        self.attach_calls.append((int(this), int(other), bool(attach)))
        return 1

    def IsIconic(self, hwnd):
        return int(hwnd) in self.minimized

    def ShowWindow(self, hwnd, cmd):
        self.show_calls.append((int(hwnd), int(cmd)))
        if int(cmd) == 9:
            self.minimized.discard(int(hwnd))
        return 1

    def AllowSetForegroundWindow(self, pid):
        self.allow_calls.append(int(pid) & 0xFFFFFFFF)
        return 1

    def keybd_event(self, vk, scan, flags, extra):
        self.alt_events.append((int(vk), int(flags)))
        self.key_events.append((int(vk), int(flags), int(extra or 0)))
        return None

    def mouse_event(self, flags, dx, dy, data, extra):
        self.mouse_events.append((int(flags), int(data or 0), int(extra or 0)))
        return None

    def SetCursorPos(self, x, y):
        self.cursor = (int(x), int(y))
        self.cursor_calls.append(self.cursor)
        return 1

    def GetCursorPos(self, pt):
        if self.explode_cursor:
            raise OSError("GetCursorPos failed")
        if self.cursor_fail:
            return 0
        obj = getattr(pt, "_obj", pt)
        obj.x, obj.y = self.cursor
        return 1

    def GetClassNameW(self, hwnd, buf, n):
        text = self.classes.get(int(hwnd or 0), "")
        n = int(n or 0)
        if n <= 0:
            return 0
        clipped = text[: n - 1]
        try:
            buf.value = clipped
        except Exception:
            for i, ch in enumerate(clipped):
                buf[i] = ch
        return len(clipped)

    def SendInput(self, n, inputs, size):
        n = int(n)
        extra = -1
        for getter in (
            lambda: inputs._obj.union.ki.dwExtraInfo,
            lambda: inputs.contents.union.ki.dwExtraInfo,
            lambda: inputs[0].union.ki.dwExtraInfo,
        ):
            try:
                extra = int(getter())
                break
            except Exception:
                continue
        self.send_extras.append(extra)
        return n

    def GetMessageExtraInfo(self):
        return 0

    def SetForegroundWindow(self, hwnd):
        self.set_fg_calls += 1
        if self.explode_set_fg:
            raise OSError("SetForegroundWindow failed")
        ok = self.set_fg_ok or (self.set_fg_ok_on is not None and self.set_fg_calls >= self.set_fg_ok_on)
        if ok:
            self.foreground = int(hwnd)
            return 1
        return 0

    def BringWindowToTop(self, hwnd):
        self.bring_calls.append(int(hwnd))
        return 1

    def GetAncestor(self, hwnd, ga):
        if self.explode_ancestor:
            raise OSError("GetAncestor failed")
        hwnd = int(hwnd or 0)
        if int(ga) == 2:
            return int(self.roots.get(hwnd, hwnd))
        return 0

    def WindowFromPoint(self, pt):
        if self.explode_window_from_point:
            raise OSError("WindowFromPoint failed")
        x, y = int(getattr(pt, "x", 0)), int(getattr(pt, "y", 0))
        return int(self.point_hwnd.get((x, y), 0))

    def GetWindowTextLengthW(self, hwnd):
        return len(self.titles.get(int(hwnd or 0), ""))

    def GetWindowTextW(self, hwnd, buf, n):
        text = self.titles.get(int(hwnd or 0), "")
        n = int(n or 0)
        if n <= 0:
            return 0
        clipped = text[: n - 1]
        try:
            buf.value = clipped
        except Exception:
            for i, ch in enumerate(clipped):
                buf[i] = ch
        return len(clipped)


@pytest.fixture
def user32(monkeypatch, tmp_path):
    from iface import hands

    fake = FakeUser32()
    monkeypatch.setenv("INTERFACE_HOME", str(tmp_path / "iface"))
    monkeypatch.setattr(hands, "_user32", lambda: fake)
    monkeypatch.setattr(hands, "_current_thread_id", lambda: THIS_THREAD)
    monkeypatch.setattr(
        hands,
        "process_image_name",
        lambda pid: fake.images[int(pid)] if int(pid) in fake.images else (_ for _ in ()).throw(hands.InspectError("OpenProcess failed")),
    )
    monkeypatch.setattr(time, "sleep", lambda *_a, **_k: None)
    return fake


def test_focus_attaches_to_foreground_thread_and_detaches(user32):
    from iface import hands

    user32.set_fg_ok = True
    hands.focus_window(ECHE)
    assert user32.foreground == ECHE
    assert (THIS_THREAD, NOTEPAD_THREAD, True) in user32.attach_calls
    assert (THIS_THREAD, NOTEPAD_THREAD, False) in user32.attach_calls
    assert (THIS_THREAD, ECHE_THREAD, True) not in user32.attach_calls
    assert user32.allow_calls == []
    assert user32.alt_events == [(0xE8, 0), (0xE8, 0x0002)]
    assert all(extra == hands.INPUT_EXTRA for _vk, _fl, extra in user32.key_events)
    assert ECHE in user32.bring_calls
    attach_on = next(i for i, c in enumerate(user32.attach_calls) if c[2] is True)
    attach_off = next(i for i, c in enumerate(user32.attach_calls) if c[2] is False)
    assert attach_on < attach_off


def test_focus_detaches_if_setforeground_raises(user32):
    from iface import hands

    user32.explode_set_fg = True
    with pytest.raises(hands.FocusError, match=r"foreground is '\*tutorial.txt - Notepad'"):
        hands.focus_window(ECHE)
    assert user32.attach_calls
    assert any(c == (THIS_THREAD, NOTEPAD_THREAD, True) for c in user32.attach_calls)
    assert any(c == (THIS_THREAD, NOTEPAD_THREAD, False) for c in user32.attach_calls)
    # The unassigned VK is released before SetForegroundWindow, so a raise there
    # cannot leave a key down.
    assert (0xE8, 0x0002) in user32.alt_events
    assert (0x12, 0x0001) not in user32.alt_events


def test_focus_retries_then_fails_with_actual_title(user32):
    from iface import hands

    with pytest.raises(hands.FocusError) as caught:
        hands.focus_window(ECHE)
    assert caught.value.foreground == NOTEPAD_TITLE
    assert "foreground is '*tutorial.txt - Notepad'" in str(caught.value)
    assert user32.set_fg_calls == 3
    assert user32.foreground == NOTEPAD


def test_focus_succeeds_when_root_windows_match(user32):
    from iface import hands

    user32.foreground = ECHE_CHILD
    hands.focus_window(ECHE)
    # Already the same root, even if SetForegroundWindow did not change hwnd.
    assert user32.set_fg_ok is False


def test_focus_succeeds_on_retry(user32):
    from iface import hands

    user32.set_fg_ok_on = 2
    hands.focus_window(ECHE)
    assert user32.foreground == ECHE
    assert user32.set_fg_calls >= 2


def test_focus_restores_minimized_target(user32):
    from iface import hands

    user32.minimized.add(ECHE)
    user32.set_fg_ok = True
    hands.focus_window(ECHE)
    assert (ECHE, 9) in user32.show_calls  # SW_RESTORE
    assert ECHE not in user32.minimized
    assert user32.foreground == ECHE


def test_focus_action_reports_ok_false_with_foreground(user32, monkeypatch):
    from iface import actions, hands

    monkeypatch.setattr(actions, "_need_windows", lambda: None)
    monkeypatch.setattr(actions, "_find_window", lambda _title: (ECHE, "Eche"))
    with pytest.raises(actions.ActionError, match=r"could not focus 'Eche'; foreground is '\*tutorial.txt - Notepad'"):
        actions.run("focus", {"title": "Eche"}, should_cancel=lambda: False)


def test_focus_action_succeeds_when_foreground_changes(user32, monkeypatch):
    from iface import actions

    user32.set_fg_ok = True
    monkeypatch.setattr(actions, "_need_windows", lambda: None)
    monkeypatch.setattr(actions, "_find_window", lambda _title: (ECHE, "Eche"))
    result = actions.run("focus", {"title": "Eche"}, should_cancel=lambda: False)
    assert result["focused"] == "Eche" and result["hwnd"] == ECHE
    assert result["foreground"] == "Eche"


def test_guard_allows_click_over_interface_rect_when_another_window_is_on_top(user32):
    from iface.actions import guard_self
    from iface.state import Heartbeat

    # Interface spans 790-1652 x 159-1175; Eche's Settings button is at (1479, 177).
    beat = Heartbeat(pid=INTERFACE_PID, ts=time.time(), hwnd=INTERFACE, rect=(790, 159, 1652, 1175))
    user32.point_hwnd[(1479, 177)] = ECHE
    guard_self("click", [(1479, 177)], beat, foreground=ECHE)


def test_guard_refuses_when_root_is_interface_hwnd(user32):
    from iface.actions import ActionError, guard_self
    from iface.state import Heartbeat

    beat = Heartbeat(pid=INTERFACE_PID, ts=time.time(), hwnd=INTERFACE, rect=(790, 159, 1652, 1175))
    user32.point_hwnd[(800, 200)] = INTERFACE_CHILD
    with pytest.raises(ActionError, match="on the Interface window"):
        guard_self("click", [(800, 200)], beat, foreground=ECHE)


def test_guard_refuses_when_root_belongs_to_interface_process(user32):
    from iface.actions import ActionError, guard_self
    from iface.state import Heartbeat

    # A different top-level window still owned by the Interface process.
    owned = 4244
    user32.pids[owned] = INTERFACE_PID
    user32.roots[owned] = owned
    beat = Heartbeat(pid=INTERFACE_PID, ts=time.time(), hwnd=INTERFACE, rect=(0, 0, 10, 10))
    user32.point_hwnd[(100, 100)] = owned
    with pytest.raises(ActionError, match="on the Interface window"):
        guard_self("click", [(100, 100)], beat, foreground=ECHE)


def test_guard_fails_closed_when_windowfrompoint_raises(user32):
    from iface.actions import ActionError, guard_self
    from iface.state import Heartbeat

    beat = Heartbeat(pid=INTERFACE_PID, ts=time.time(), hwnd=INTERFACE, rect=(0, 0, 10, 10))
    user32.explode_window_from_point = True
    with pytest.raises(ActionError, match="on the Interface window"):
        guard_self("click", [(1479, 177)], beat, foreground=ECHE)


def test_guard_fails_closed_when_windowfrompoint_returns_zero(user32):
    from iface.actions import ActionError, guard_self
    from iface.state import Heartbeat

    beat = Heartbeat(pid=INTERFACE_PID, ts=time.time(), hwnd=INTERFACE, rect=(0, 0, 10, 10))
    with pytest.raises(ActionError, match="on the Interface window"):
        guard_self("click", [(1, 1)], beat, foreground=ECHE)


def test_guard_fails_closed_when_ancestor_raises(user32):
    from iface.actions import ActionError, guard_self
    from iface.state import Heartbeat

    beat = Heartbeat(pid=INTERFACE_PID, ts=time.time(), hwnd=INTERFACE, rect=(0, 0, 10, 10))
    user32.point_hwnd[(1, 1)] = OTHER
    user32.explode_ancestor = True
    with pytest.raises(ActionError, match="on the Interface window"):
        guard_self("click", [(1, 1)], beat, foreground=ECHE)


def _beat():
    from iface.state import Heartbeat

    return Heartbeat(pid=INTERFACE_PID, ts=time.time(), hwnd=INTERFACE, rect=(0, 0, 500, 500))


def _save_beat():
    beat = _beat()
    beat.save()
    return beat


# --- M1: re-check before button-down / drag release, and tagged input ------


def test_click_rechecks_after_cursor_move_and_refuses_if_interface_raised(user32, monkeypatch):
    from iface import actions, hands as H

    _save_beat()
    user32.point_hwnd[(100, 100)] = OTHER
    actions.guard_self("click", [(100, 100)], _beat(), foreground=NOTEPAD)
    monkeypatch.setattr(actions, "_need_windows", lambda: None)
    monkeypatch.setattr(H, "_set_cursor", lambda x, y: user32.point_hwnd.__setitem__((x, y), INTERFACE))
    with pytest.raises(actions.ActionError, match="on the Interface window"):
        actions.run("click", {"button": "left", "clicks": 1, "x": 100, "y": 100, "screen": True},
                    should_cancel=lambda: False, screen_points=[(100, 100)])
    assert user32.mouse_events == []


def test_click_rechecks_before_each_button_down(user32, monkeypatch):
    from iface import actions, hands as H

    _save_beat()
    user32.point_hwnd[(100, 100)] = OTHER
    downs = []

    def before_or_raise():
        downs.append(len(user32.mouse_events))
        if len(downs) == 2:
            user32.point_hwnd[(100, 100)] = INTERFACE

    orig = H._click_button

    def wrapped(button, times, before_down=None):
        def hook():
            before_or_raise()
            if before_down:
                before_down()
        return orig(button, times, before_down=hook)

    monkeypatch.setattr(actions, "_need_windows", lambda: None)
    monkeypatch.setattr(H, "_click_button", wrapped)
    with pytest.raises(actions.ActionError, match="on the Interface window"):
        actions.run("click", {"button": "left", "clicks": 2, "x": 100, "y": 100, "screen": True},
                    should_cancel=lambda: False, screen_points=[(100, 100)])
    # First click completed (down+up); second down was refused.
    assert len([e for e in user32.mouse_events if e[0] == H._LEFTDOWN]) == 1
    assert len([e for e in user32.mouse_events if e[0] == H._LEFTUP]) == 1


def test_drag_release_is_rechecked_and_aborts_back_at_start(user32, monkeypatch):
    from iface import actions, hands as H

    _save_beat()
    user32.point_hwnd[(10, 10)] = OTHER
    user32.point_hwnd[(200, 200)] = OTHER
    monkeypatch.setattr(actions, "_need_windows", lambda: None)

    def move(x, y):
        user32.cursor = (int(x), int(y))
        user32.cursor_calls.append((int(x), int(y)))
        if (int(x), int(y)) == (200, 200):
            user32.point_hwnd[(200, 200)] = INTERFACE

    monkeypatch.setattr(H, "_set_cursor", move)
    with pytest.raises(actions.ActionError, match="on the Interface window"):
        actions.run("drag", {"x": 10, "y": 10, "x2": 200, "y2": 200, "screen": True},
                    should_cancel=lambda: False, screen_points=[(10, 10), (200, 200)])
    assert user32.mouse_events[0][0] == H._LEFTDOWN
    assert user32.mouse_events[-1][0] == H._LEFTUP
    assert len([e for e in user32.mouse_events if e[0] == H._LEFTUP]) == 1
    assert user32.cursor_calls[-1] == (10, 10) or user32.cursor == (10, 10)
    # The last cursor move before LEFTUP must be back to the start.
    assert user32.cursor_calls[-1] == (10, 10)


def test_injected_mouse_and_keys_carry_the_marker(user32):
    from iface import hands as H

    H._mouse_event(H._LEFTDOWN)
    H._mouse_event(H._LEFTUP)
    H._tap_vk(0x41)
    H._tap_hold(0x11, [])
    H._send_unicode(0x61)
    assert user32.mouse_events and all(extra == H.INPUT_EXTRA for _f, _d, extra in user32.mouse_events)
    assert user32.key_events and all(extra == H.INPUT_EXTRA for _vk, _fl, extra in user32.key_events)
    assert user32.send_extras and all(extra == H.INPUT_EXTRA for extra in user32.send_extras)


def test_should_ignore_injected_only_for_tagged_input_messages():
    from iface import hands as H
    from iface.gui import should_eat_native_input

    extra = H.INPUT_EXTRA
    pointer_msgs = (0x0238, 0x0240, 0x0241, 0x0245, 0x0246, 0x024B, 0x024E, 0x024F, 0x0251)
    for msg in (0x0201, 0x00A1, 0x0100, 0x020A) + pointer_msgs:
        assert H.should_ignore_injected(msg, extra)
        # Qt delivers input as windows_generic_MSG; eat only when the MSG is current.
        assert should_eat_native_input(b"windows_generic_MSG", msg, extra, bound=True)
        assert should_eat_native_input(b"windows_dispatcher_MSG", msg, extra, bound=True)
        assert not should_eat_native_input(b"windows_generic_MSG", msg, extra, bound=False)
        assert not H.should_ignore_injected(msg, 0)
        assert not should_eat_native_input(b"windows_generic_MSG", msg, 0, bound=True)
    assert not H.is_input_message(0x0237)
    assert not H.is_input_message(0x0252)
    assert not H.should_ignore_injected(0x000F, extra)  # WM_PAINT
    assert not should_eat_native_input(b"windows_generic_MSG", 0x000F, extra, bound=True)
    assert not should_eat_native_input(b"other", 0x0201, extra, bound=True)


def test_native_message_id_reads_msg_pointer():
    from iface import hands as H

    msg = H._MSG()
    msg.message = 0x0201
    msg.wParam = 0x000A0003
    msg.time = 12345
    msg.pt.x, msg.pt.y = -80, 240
    assert H.native_message_id(ctypes.addressof(msg)) == 0x0201
    assert H.native_message_fields(ctypes.addressof(msg)) == (0x0201, 0x000A0003)
    assert H.native_message_record(ctypes.addressof(msg)) == (0x0201, 0x000A0003, 12345, (-80, 240))
    assert H.pointer_id_from_wparam(0x000A0003) == 3
    assert H.native_message_id(0) == 0
    assert H.native_message_id(None) == 0
    assert H.unpack_message_pos(0x000A0003) == (3, 10)


class _FalsyNativePtr:
    """Stand-in for PySide6 6.12 VoidPtr: falsy, but a real non-zero address."""

    def __init__(self, addr: int) -> None:
        self._addr = int(addr)

    def __bool__(self) -> bool:
        return False

    def __int__(self) -> int:
        return self._addr


def test_native_ptr_address_does_not_use_truthiness():
    from iface import hands as H

    msg = H._MSG()
    msg.message = 0x0312  # WM_HOTKEY
    msg.wParam = 0x1FCE
    msg.time = 7
    msg.pt.x, msg.pt.y = 3, 4
    addr = ctypes.addressof(msg)
    falsy = _FalsyNativePtr(addr)
    assert bool(falsy) is False
    assert (falsy or 0) == 0  # the old conversion dropped the pointer
    assert H.native_ptr_address(falsy) == addr
    assert H.native_message_record(falsy) == (0x0312, 0x1FCE, 7, (3, 4))
    assert H.native_message_record(ctypes.c_void_p(addr))[0] == 0x0312
    try:
        from shiboken6 import VoidPtr
    except Exception:
        VoidPtr = None
    if VoidPtr is not None:
        bare = VoidPtr(addr)  # size unset: bool() raises on 6.12
        assert H.native_ptr_address(bare) == addr
        assert H.native_message_id(bare) == 0x0312
        sized = VoidPtr(addr, ctypes.sizeof(msg))
        assert H.native_message_record(sized)[0] == 0x0312
    # Negative coordinates (a second monitor) are signed 16-bit words.
    packed = (ctypes.c_uint32((-200 & 0xFFFF) << 16 | (-100 & 0xFFFF))).value
    assert H.unpack_message_pos(packed) == (-100, -200)


# --- M2: unassigned VK pulse, no ASFW_ANY ---------------------------------


def test_focus_pulse_is_unassigned_vk_before_setforeground(user32):
    from iface import hands as H

    user32.set_fg_ok = True
    order = []
    orig_k, orig_s = user32.keybd_event, user32.SetForegroundWindow

    def keybd(vk, sc, fl, ex):
        order.append(("key", int(vk), int(fl), user32.foreground, int(ex)))
        return orig_k(vk, sc, fl, ex)

    def sfw(h):
        order.append(("sfw", int(h)))
        return orig_s(h)

    user32.keybd_event = keybd
    user32.SetForegroundWindow = sfw
    H.focus_window(OTHER)
    assert order[0][:4] == ("key", 0xE8, 0, NOTEPAD)
    assert order[1][:4] == ("key", 0xE8, 0x0002, NOTEPAD)
    assert order[2] == ("sfw", OTHER)
    assert all(item[0] != "key" or item[1] != 0x12 for item in order)
    assert all(item[4] == H.INPUT_EXTRA for item in order if item[0] == "key")
    assert user32.allow_calls == []


# --- M3: Windows Hello / credential UI ------------------------------------


def test_guard_refuses_click_on_credential_dialog_class(user32):
    from iface.actions import ActionError, guard_self

    user32.point_hwnd[(50, 50)] = HELLO
    with pytest.raises(ActionError, match="Windows Hello prompt"):
        guard_self("click", [(50, 50)], _beat(), foreground=NOTEPAD)


def test_guard_refuses_click_on_credentialuibroker_process(user32):
    from iface.actions import ActionError, guard_self

    broker = 5560
    user32.pids[broker] = HELLO_PID
    user32.classes[broker] = "SomeOtherHost"
    user32.images[HELLO_PID] = "credentialuibroker.exe"
    user32.point_hwnd[(60, 60)] = broker
    with pytest.raises(ActionError, match="Windows Hello prompt"):
        guard_self("click", [(60, 60)], _beat(), foreground=NOTEPAD)


def test_guard_refuses_keys_when_hello_is_foreground(user32):
    from iface.actions import ActionError, guard_self

    with pytest.raises(ActionError, match="Windows Hello prompt"):
        guard_self("key", [], _beat(), foreground=HELLO)
    with pytest.raises(ActionError, match="Windows Hello prompt"):
        guard_self("type", [], _beat(), foreground=HELLO)


def test_guard_hello_fails_closed_when_process_image_cannot_be_read(user32):
    from iface.actions import ActionError, guard_self

    unknown = 7777
    user32.pids[unknown] = 12345  # no image in fake.images
    user32.classes[unknown] = "Notepad"
    user32.point_hwnd[(70, 70)] = unknown
    with pytest.raises(ActionError, match="could not inspect the window"):
        guard_self("click", [(70, 70)], _beat(), foreground=NOTEPAD)
    with pytest.raises(ActionError, match="could not inspect the window"):
        guard_self("key", [], _beat(), foreground=unknown)


# --- LOW: scroll cursor, keyboard popups ----------------------------------


def test_scroll_without_point_checks_cursor_position(user32):
    from iface.actions import ActionError, guard_self

    user32.cursor = (80, 80)
    user32.point_hwnd[(80, 80)] = INTERFACE
    with pytest.raises(ActionError, match="on the Interface window"):
        guard_self("scroll", [], _beat(), foreground=NOTEPAD)
    user32.point_hwnd[(80, 80)] = OTHER
    guard_self("scroll", [], _beat(), foreground=NOTEPAD)


def test_scroll_without_point_fails_closed_if_cursor_unavailable(user32):
    from iface.actions import ActionError, guard_self

    user32.explode_cursor = True
    with pytest.raises(ActionError, match="on the Interface window"):
        guard_self("scroll", [], _beat(), foreground=NOTEPAD)


def test_keyboard_guard_refuses_interface_owned_popup(user32):
    from iface.actions import ActionError, guard_self

    guard_self("key", [], _beat(), foreground=NOTEPAD)
    with pytest.raises(ActionError, match="keyboard focus"):
        guard_self("key", [], _beat(), foreground=INTERFACE)
    with pytest.raises(ActionError, match="keyboard focus"):
        guard_self("key", [], _beat(), foreground=INTERFACE_CHILD)
    with pytest.raises(ActionError, match="keyboard focus"):
        guard_self("key", [], _beat(), foreground=TRAY_MENU)


def test_scroll_run_rechecks_cursor_when_no_point(user32, monkeypatch):
    from iface import actions, hands as H

    _save_beat()
    user32.cursor = (80, 80)
    user32.point_hwnd[(80, 80)] = INTERFACE
    monkeypatch.setattr(actions, "_need_windows", lambda: None)
    with pytest.raises(actions.ActionError, match="on the Interface window"):
        actions.run("scroll", {"dy": -2, "screen": True}, should_cancel=lambda: False, screen_points=[])
    assert user32.mouse_events == []
    user32.point_hwnd[(80, 80)] = OTHER
    result = actions.run("scroll", {"dy": -2, "screen": True}, should_cancel=lambda: False, screen_points=[])
    assert result["done"]
    assert any(e[0] == H._WHEEL for e in user32.mouse_events)
    assert all(e[2] == H.INPUT_EXTRA for e in user32.mouse_events)


def test_process_image_name_uses_queryfullprocessimagename(monkeypatch):
    from iface import hands as H

    class FakeKernel32:
        def __init__(self):
            self.closed = []

        def OpenProcess(self, access, inherit, pid):
            assert int(pid) == 91
            return 0x2000

        def QueryFullProcessImageNameW(self, handle, flags, buf, size_ptr):
            assert int(handle) == 0x2000
            buf.value = r"C:\\Windows\\System32\\CredentialUIBroker.exe"
            try:
                size_ptr._obj.value = len(buf.value)
            except Exception:
                pass
            return 1

        def CloseHandle(self, handle):
            self.closed.append(int(handle))
            return 1

    k32 = FakeKernel32()
    monkeypatch.setattr(H, "_kernel32", lambda: k32)
    assert H.process_image_name(91) == "credentialuibroker.exe"
    assert k32.closed == [0x2000]
    with pytest.raises(RuntimeError):
        H.process_image_name(0)


# --- N1: nativeEventFilter must return (bool, int) -------------------------


def test_native_event_filter_always_returns_a_tuple():
    from iface.gui import _InjectedInputFilter

    filt = _InjectedInputFilter()
    assert filt.nativeEventFilter(b"other", 0) == (False, 0)
    assert filt.nativeEventFilter(b"windows_generic_MSG", 0) == (False, 0)
    assert filt.nativeEventFilter(b"windows_dispatcher_MSG", 0) == (False, 0)


def test_injected_filter_survives_pumped_qt_events():
    """Q8 inverted: a bare False used to abort PySide6; (False, 0) must survive."""
    import os
    import shutil
    import subprocess

    code = (
        "import sys; sys.path.insert(0, '.')\n"
        "from PySide6.QtWidgets import QApplication, QPushButton\n"
        "from PySide6.QtCore import QTimer\n"
        "from iface.gui import _InjectedInputFilter\n"
        "app=QApplication([]); f=_InjectedInputFilter(); app.installNativeEventFilter(f)\n"
        "b=QPushButton('x'); b.show(); QTimer.singleShot(400, app.quit); app.exec(); print('SURVIVED')\n"
    )
    env = os.environ.copy()
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    p = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        cwd=str(ROOT),
    )
    out = p.stdout + p.stderr
    if "SURVIVED" not in out and shutil.which("xvfb-run"):
        env.pop("QT_QPA_PLATFORM", None)
        p = subprocess.run(
            ["xvfb-run", "-a", sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
            cwd=str(ROOT),
        )
        out = p.stdout + p.stderr
    assert "invalid result from _InjectedInputFilter.nativeEventFilter" not in out
    assert "SURVIVED" in out, out


# --- N6: filter windows_generic_MSG only when the MSG is current -----------


def _bound_msg(message=0x0201, time=100, pt=(10, 20), wparam=0):
    from iface import hands as H

    msg = H._MSG()
    msg.message = message
    msg.wParam = wparam
    msg.time = time
    msg.pt.x, msg.pt.y = pt
    return msg


def test_is_current_retrieved_message_matches_time_and_pos():
    from iface.hands import is_current_retrieved_message

    assert is_current_retrieved_message(100, (10, 20), 100, (10, 20))
    assert is_current_retrieved_message(100, (-80, 240), 100, (-80, 240))
    assert not is_current_retrieved_message(100, (10, 20), 101, (10, 20))  # stale time
    assert not is_current_retrieved_message(100, (10, 20), 100, (11, 20))  # stale pos
    assert not is_current_retrieved_message("x", (0, 0), 0, (0, 0))


def _signed32(value: int) -> int:
    return ctypes.c_int32(value).value


def test_Q12_fixed_time_compare_is_unsigned():
    """MSG.time is DWORD; GetMessageTime can appear signed after 2**31 ms (~24.8 days)."""
    from iface.hands import is_current_retrieved_message

    pt = (10, 20)
    for tick in (0x80000010, 0x80000000, 0xFFFFFFFF, 0xFFFFFFFE, 0x7FFFFFFF):
        signed = _signed32(tick)
        assert is_current_retrieved_message(tick, pt, signed, pt)
        assert is_current_retrieved_message(tick, pt, tick, pt)
    assert not is_current_retrieved_message(0x80000010, pt, _signed32(0x80000011), pt)
    assert not is_current_retrieved_message(0xFFFFFFFF, pt, _signed32(0xFFFFFFFE), pt)


def test_Q9_fixed_generic_msg_is_eaten_when_current(monkeypatch, tmp_path):
    """Original Q9: tagged WM_LBUTTONDOWN as windows_generic_MSG was not eaten.
    Qt's PeekMessage loop (qeventdispatcher_win.cpp) uses that eventType for input.
    After N6, a tagged generic message is eaten when it is the last retrieved MSG.
    """
    monkeypatch.setenv("INTERFACE_HOME", str(tmp_path / "iface"))
    from iface import gui, hands as H, state

    gui._reset_eaten_log()
    msg = _bound_msg()
    monkeypatch.setattr(H, "message_time", lambda: 100)
    monkeypatch.setattr(H, "message_pos", lambda: (10, 20))
    monkeypatch.setattr(H, "injected_extra_for_message", lambda _m, _w=0: H.INPUT_EXTRA)
    filt = gui._InjectedInputFilter()
    assert filt.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(msg)) == (True, 0)
    assert filt.nativeEventFilter(b"windows_dispatcher_MSG", ctypes.addressof(msg)) == (True, 0)
    assert filt.nativeEventFilter(b"windows_generic_MSG", _FalsyNativePtr(ctypes.addressof(msg))) == (True, 0)
    entries, _ = state.read_log()
    assert any("ignored tagged injected input (0x0201)" in e.get("detail", "") for e in entries)


def test_hotkey_filter_reads_falsy_voidptr(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from iface import gui, hands as H, hotkey

    seen = []

    class Host:
        def __init__(self) -> None:
            self._hotkey = hotkey.GlobalHotkey()
            self._hotkey.label = "ctrl+space"

        def toggle_hud(self) -> None:
            seen.append("hud")

        def toggle_prompt(self) -> None:
            seen.append("prompt")

    host = Host()
    filt = gui._HotkeyFilter(host)
    msg = H._MSG()
    msg.message = hotkey.WM_HOTKEY
    msg.wParam = hotkey.HOTKEY_ID
    assert filt.nativeEventFilter(b"windows_generic_MSG", _FalsyNativePtr(ctypes.addressof(msg))) == (True, 0)
    msg.wParam = hotkey.PROMPT_HOTKEY_ID
    assert filt.nativeEventFilter(b"windows_generic_MSG", _FalsyNativePtr(ctypes.addressof(msg))) == (True, 0)
    assert seen == ["hud", "prompt"]


def test_generic_msg_not_eaten_when_time_or_pos_is_stale(monkeypatch, tmp_path):
    monkeypatch.setenv("INTERFACE_HOME", str(tmp_path / "iface"))
    from iface import gui, hands as H, state

    msg = _bound_msg()
    monkeypatch.setattr(H, "injected_extra_for_message", lambda _m, _w=0: H.INPUT_EXTRA)
    filt = gui._InjectedInputFilter()
    monkeypatch.setattr(H, "message_time", lambda: 999)
    monkeypatch.setattr(H, "message_pos", lambda: (10, 20))
    assert filt.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(msg)) == (False, 0)
    monkeypatch.setattr(H, "message_time", lambda: 100)
    monkeypatch.setattr(H, "message_pos", lambda: (0, 0))
    assert filt.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(msg)) == (False, 0)
    entries, _ = state.read_log()
    assert not any("ignored tagged injected input" in e.get("detail", "") for e in entries)


def test_generic_msg_not_eaten_when_untagged_or_unbound():
    from iface.gui import should_eat_native_input
    from iface import hands as H

    assert should_eat_native_input(b"windows_generic_MSG", 0x0201, H.INPUT_EXTRA, bound=True)
    assert not should_eat_native_input(b"windows_generic_MSG", 0x0201, H.INPUT_EXTRA, bound=False)
    assert not should_eat_native_input(b"windows_generic_MSG", 0x0201, 0, bound=True)
    assert not should_eat_native_input(b"other", 0x0201, H.INPUT_EXTRA, bound=True)


def test_eaten_log_is_rate_limited_per_message_type(monkeypatch, tmp_path):
    monkeypatch.setenv("INTERFACE_HOME", str(tmp_path / "iface"))
    from iface import gui, state

    gui._reset_eaten_log()
    clock = [1000.0]
    monkeypatch.setattr(gui.time, "monotonic", lambda: clock[0])
    gui._log_eaten_input(0x0201)
    gui._log_eaten_input(0x0201)
    gui._log_eaten_input(0x0201)
    gui._log_eaten_input(0x0100)  # a different message id is logged immediately
    clock[0] += 0.999
    gui._log_eaten_input(0x0201)  # still inside the window
    clock[0] += 0.001
    gui._log_eaten_input(0x0201)  # next line includes the suppressed count
    details = [e["detail"] for e in state.read_log()[0]]
    assert details == [
        "ignored tagged injected input (0x0201)",
        "ignored tagged injected input (0x0100)",
        "ignored tagged injected input (0x0201) ×3",
    ]


def test_high_tick_count_is_still_current(monkeypatch, tmp_path):
    monkeypatch.setenv("INTERFACE_HOME", str(tmp_path / "iface"))
    from iface import gui, hands as H

    gui._reset_eaten_log()
    tick = 0x80000010
    msg = _bound_msg(time=tick)
    monkeypatch.setattr(H, "message_time", lambda: _signed32(tick))
    monkeypatch.setattr(H, "message_pos", lambda: (10, 20))
    monkeypatch.setattr(H, "injected_extra_for_message", lambda _m, _w=0: H.INPUT_EXTRA)
    filt = gui._InjectedInputFilter()
    assert filt.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(msg)) == (True, 0)
    wrap = 0xFFFFFFFF
    msg = _bound_msg(time=wrap)
    monkeypatch.setattr(H, "message_time", lambda: _signed32(wrap))
    assert filt.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(msg)) == (True, 0)


@pytest.mark.skipif(sys.platform != "win32", reason="needs a real Windows message pump")
def test_tagged_click_on_approve_box_is_eaten(tmp_path, monkeypatch):
    """Windows-only: a tagged click on the approve box is ignored; an untagged
    click on Always on top still toggles. Run supervised, with the real Interface closed.
    """
    import os
    import subprocess

    home = tmp_path / "iface"
    code = r"""
import os, sys
sys.path.insert(0, '.')
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QEventLoop, QTimer
from iface import gui, hands as H, state

def pump(ms=300):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()

app = QApplication.instance() or QApplication([])
gui.install_injected_input_filter(app)
win = gui.InterfaceWindow()
win.show()
pump()
box = win.approve_box
approve_toggled = []
box.toggled.connect(lambda v: approve_toggled.append(v))
assert box.isChecked()
center = box.mapToGlobal(box.rect().center())
H._set_cursor(int(center.x()), int(center.y()))
H._click_button('left', 1)
pump()
entries, _ = state.read_log()
eaten = any('ignored tagged injected input' in e.get('detail', '') for e in entries)
if not approve_toggled and box.isChecked() and eaten:
    print('EATEN')
else:
    print('APPROVE', 'checked=', box.isChecked(), 'eaten=', eaten, 'toggled=', approve_toggled)

top = win.top_box
top_toggled = []
top.toggled.connect(lambda v: top_toggled.append(v))
assert not top.isChecked()
center = top.mapToGlobal(top.rect().center())
H._set_cursor(int(center.x()), int(center.y()))
H._click_button('left', 1, _extra_for_tests=0)
pump()
if top_toggled and top.isChecked():
    print('TOGGLED')
else:
    print('TOP', 'checked=', top.isChecked(), 'toggled=', top_toggled)
"""
    env = os.environ.copy()
    env["INTERFACE_HOME"] = str(home)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    p = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        cwd=str(ROOT),
    )
    out = p.stdout + p.stderr
    assert p.returncode == 0, out
    assert "EATEN" in p.stdout, out
    assert "TOGGLED" in p.stdout, out


# --- N2: re-check focus before each character / chord / paste --------------


def test_type_rechecks_focus_before_each_character(user32, monkeypatch):
    from iface import actions, hands as H

    _save_beat()
    user32.foreground = NOTEPAD
    sent = []

    def send(c):
        sent.append((chr(c), user32.foreground))
        user32.foreground = HELLO

    monkeypatch.setattr(actions, "_need_windows", lambda: None)
    monkeypatch.setattr(H, "_send_unicode", send)
    monkeypatch.setattr(H, "_tap_vk", lambda vk: sent.append((vk, user32.foreground)))
    monkeypatch.setattr(H, "_abort_pressed", lambda: False)
    with pytest.raises(actions.ActionError, match="Windows Hello prompt"):
        actions.run("type", {"text": "12\n"}, should_cancel=lambda: False)
    assert sent == [("1", NOTEPAD)]


def test_key_rechecks_focus_before_chord(user32, monkeypatch):
    from iface import actions

    _save_beat()
    user32.foreground = HELLO
    before = list(user32.key_events)
    monkeypatch.setattr(actions, "_need_windows", lambda: None)
    with pytest.raises(actions.ActionError, match="Windows Hello prompt"):
        actions.run("key", {"keys": "enter"}, should_cancel=lambda: False)
    assert user32.key_events == before


def test_paste_rechecks_focus_before_ctrl_v(user32, monkeypatch):
    from iface import actions, hands as H

    _save_beat()
    user32.foreground = HELLO
    pressed = []
    monkeypatch.setattr(actions, "_need_windows", lambda: None)
    monkeypatch.setattr(H, "clipboard_snapshot", lambda: [])
    monkeypatch.setattr(H, "clipboard_set_text", lambda _t: None)
    monkeypatch.setattr(H, "clipboard_restore", lambda _s: None)
    monkeypatch.setattr(H, "_press_chord", lambda spec, **k: pressed.append(spec) or "key ctrl+v")
    with pytest.raises(actions.ActionError, match="Windows Hello prompt"):
        actions.run("paste", {"text": "secret"}, should_cancel=lambda: False)
    assert pressed == []


# --- N3: pointer extra info comes from GetPointerInfo + GetMessageExtraInfo


def test_pointer_extra_uses_getpointerinfo(user32):
    from iface import hands as H

    extras = []

    def get_pointer_info(pointer_id, info):
        extras.append(int(pointer_id))
        return 1

    def get_extra():
        return H.INPUT_EXTRA

    user32.GetPointerInfo = get_pointer_info
    user32.GetMessageExtraInfo = get_extra
    assert H.injected_extra_for_message(0x0246, 0x000A0007) == H.INPUT_EXTRA
    assert extras == [7]
    # Non-pointer messages do not call GetPointerInfo.
    extras.clear()
    user32.GetMessageExtraInfo = lambda: 0x11
    assert H.injected_extra_for_message(0x0201, 0) == 0x11
    assert extras == []


def test_pointer_extra_fails_open_when_getpointerinfo_fails(user32):
    from iface import hands as H

    user32.GetPointerInfo = lambda *a, **k: 0
    user32.GetMessageExtraInfo = lambda: H.INPUT_EXTRA
    # Do not use a possibly stale GetMessageExtraInfo when GetPointerInfo fails.
    assert H.injected_extra_for_message(0x0241, 1) == 0


# --- N5: no foreground window is retried, then refused ---------------------


def test_keyboard_guard_retries_then_refuses_when_foreground_is_zero(user32, monkeypatch):
    from iface.actions import ActionError, guard_self

    sleeps = []
    user32.foreground = 0
    monkeypatch.setattr(time, "sleep", lambda s: sleeps.append(s))
    with pytest.raises(ActionError, match="no foreground window"):
        guard_self("key", [], _beat(), foreground=0)
    assert 0.05 in sleeps


def test_keyboard_guard_zero_foreground_retry_sees_new_window(user32, monkeypatch):
    from iface.actions import ActionError, guard_self

    user32.foreground = 0

    def resume(_s):
        user32.foreground = NOTEPAD

    monkeypatch.setattr(time, "sleep", resume)
    guard_self("key", [], _beat(), foreground=0)
    user32.foreground = 0

    def raise_hello(_s):
        user32.foreground = HELLO

    monkeypatch.setattr(time, "sleep", raise_hello)
    with pytest.raises(ActionError, match="Windows Hello prompt"):
        guard_self("key", [], _beat(), foreground=0)


def test_event_type_accepts_a_qbytearray():
    """PySide6 hands the filter a QByteArray (or bytes) for the event type."""
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QByteArray

    from iface.gui import _InjectedInputFilter, is_windows_input_event_type

    assert is_windows_input_event_type(QByteArray(b"windows_generic_MSG"))
    assert not is_windows_input_event_type(QByteArray(b"xcb_generic_event_t"))
    assert _InjectedInputFilter().nativeEventFilter(QByteArray(b"windows_generic_MSG"), 0) == (False, 0)
