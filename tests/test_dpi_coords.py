"""Physical monitor bounds and the 1280x800 image-space mapping.

125% is 120 DPI and 150% is 144 DPI (96 DPI is 100%). A 16:10 panel whose
logical size is 1280x800 is 1600x1000 at 125% and 1920x1200 at 150%. The
saved image stays 1280x800; clicks map that image onto the physical
rectangle, including a negative virtual-desktop origin.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def physical_size(width: int, height: int, dpi: int) -> tuple[int, int]:
    scale = dpi / 96.0
    return int(round(width * scale)), int(round(height * scale))


LEFT = {"left": -1920, "top": -40, "width": 1920, "height": 1200, "primary": False, "dpi": 144, "device": "\\\\.\\DISPLAY2"}
PRIMARY = {"left": 0, "top": 0, "width": 2560, "height": 1440, "primary": True, "dpi": 96, "device": "\\\\.\\DISPLAY1"}
RIGHT = {"left": 2560, "top": 200, "width": 1600, "height": 1000, "primary": False, "dpi": 120, "device": "\\\\.\\DISPLAY3"}
MONITORS = [RIGHT, LEFT, PRIMARY]


def test_dpi_fallback_order():
    from iface.dpi import choose_dpi_awareness

    calls: list[tuple] = []

    def context(value: int) -> bool:
        calls.append(("context", value))
        return value == -4

    assert choose_dpi_awareness(context, lambda level: calls.append(("shcore", level)) or 0, lambda: False) == "per_monitor_v2"
    assert calls == [("context", -4)]

    calls.clear()

    def context_v1(value: int) -> bool:
        calls.append(("context", value))
        return value == -3

    assert choose_dpi_awareness(context_v1, None, None) == "per_monitor"
    assert calls == [("context", -4), ("context", -3)]

    calls.clear()

    def missing(_value: int) -> bool:
        calls.append("missing")
        raise AttributeError("SetProcessDpiAwarenessContext")

    assert choose_dpi_awareness(missing, lambda level: 0, lambda: True) == "per_monitor_shcore"
    assert calls == ["missing"]

    calls.clear()
    assert choose_dpi_awareness(
        lambda _value: False,
        lambda _level: 0x80070005,
        lambda: calls.append("system") or True,
    ) == "system"
    assert calls == ["system"]

    # False == 0, but a failed BOOL must not count as an HRESULT success.
    assert choose_dpi_awareness(lambda _value: False, lambda _level: False, lambda: False) is None
    assert choose_dpi_awareness(None, None, None) is None


def test_set_process_dpi_aware_is_a_noop_off_windows(monkeypatch):
    from iface import dpi

    monkeypatch.setattr(dpi.sys, "platform", "linux")
    assert dpi.set_process_dpi_aware() is None


@pytest.mark.parametrize(
    "dpi,physical",
    [
        (96, (1280, 800)),
        (120, (1600, 1000)),
        (144, (1920, 1200)),
        (192, (2560, 1600)),
    ],
)
def test_scaled_16_by_10_image_stays_1280x800(dpi, physical):
    from iface.actions import shot_size, to_screen
    from iface.hands import image_to_screen

    assert physical_size(1280, 800, dpi) == physical
    assert shot_size(*physical) == (1280, 800)
    vx, vy = -physical[0], -40
    center = image_to_screen(640, 400, vx=vx, vy=vy, vw=physical[0], vh=physical[1], iw=1280, ih=800)
    assert center == (vx + physical[0] // 2, vy + physical[1] // 2)
    assert image_to_screen(0, 0, vx=vx, vy=vy, vw=physical[0], vh=physical[1], iw=1280, ih=800) == (vx, vy)
    shot = {"vx": vx, "vy": vy, "vw": physical[0], "vh": physical[1], "iw": 1280, "ih": 800}
    assert to_screen(640, 400, screen=False, shot=shot) == center
    assert to_screen(center[0], center[1], screen=True, shot=None) == center


def test_virtual_bounds_include_negative_origins_and_gaps():
    from iface.dpi import describe_monitors, order_monitors, select_monitor, virtual_bounds

    # Union: left -1920, top -40, right 4160, bottom 1440.
    assert virtual_bounds(MONITORS) == (-1920, -40, 6080, 1480)
    ordered = order_monitors(MONITORS)
    assert [(m["index"], m["left"]) for m in ordered] == [(1, -1920), (2, 0), (3, 2560)]
    assert select_monitor(MONITORS, 1)["dpi"] == 144
    assert select_monitor(MONITORS, "primary")["width"] == 2560
    assert select_monitor(MONITORS, 3)["height"] == 1000
    shown = describe_monitors(MONITORS)
    assert "-1920" in shown and "150%" in shown and "primary" in shown
    with pytest.raises(ValueError, match="not on this PC") as exc:
        select_monitor(MONITORS, 4)
    assert "-1920" in str(exc.value)
    with pytest.raises(ValueError, match="no monitors"):
        virtual_bounds([])
    with pytest.raises(ValueError, match="no monitors"):
        select_monitor([], "primary")


def test_mirrored_primary_sorts_first_and_empty_rects_drop():
    from iface.dpi import order_monitors

    monitors = [
        {"left": 0, "top": 0, "width": 100, "height": 100, "primary": False, "device": "B"},
        {"left": 0, "top": 0, "width": 0, "height": 100, "primary": True, "device": "gone"},
        {"left": 0, "top": 0, "width": 200, "height": 200, "primary": True, "device": "A"},
    ]
    ordered = order_monitors(monitors)
    assert len(ordered) == 2
    assert ordered[0]["primary"] is True and ordered[0]["device"] == "A"
    assert ordered[0]["index"] == 1


def test_window_rect_and_monitor_rect_share_image_space():
    """A window capture and a monitor capture of the same physical rect map alike."""
    from iface.actions import to_screen
    from iface.dpi import monitor_rect, select_monitor
    from iface.hands import image_to_screen

    chosen = select_monitor(MONITORS, 1)
    rect = monitor_rect(chosen)
    assert rect == (-1920, -40, 1920, 1200)
    shot = {"vx": rect[0], "vy": rect[1], "vw": rect[2], "vh": rect[3], "iw": 1280, "ih": 800}
    window_point = image_to_screen(0, 0, vx=rect[0], vy=rect[1], vw=rect[2], vh=rect[3], iw=1280, ih=800)
    assert window_point == (-1920, -40)
    assert to_screen(0, 0, screen=False, shot=shot) == window_point


def test_parse_monitor_and_cli_flag(capsys):
    from iface.actions import ActionError, parse_monitor, summarize, validate
    from iface.cli import action_args, build_parser, main

    assert parse_monitor("primary") == "primary"
    assert parse_monitor(" 2 ") == 2
    assert parse_monitor(1) == 1
    for bad in ("0", "33", "left", "", None, True, "1.5"):
        with pytest.raises(ActionError):
            parse_monitor(bad)
    with pytest.raises(ActionError, match="not both"):
        validate("screenshot", {"window": "Notepad", "monitor": "1"})
    cleaned = validate("screenshot", {"monitor": "primary", "window": ""})
    assert cleaned["monitor"] == "primary" and cleaned["window"] == ""
    assert "monitor primary" in summarize("screenshot", cleaned)
    parser = build_parser()
    assert action_args(parser.parse_args(["screenshot", "--monitor", "2"]))[1]["monitor"] == "2"
    assert main(["screenshot", "--window", "Notepad", "--monitor", "1"]) == 2
    assert "not allowed with argument" in capsys.readouterr().err


def test_screenshot_monitor_uses_physical_bounds(tmp_path, monkeypatch):
    monkeypatch.setenv("INTERFACE_HOME", str(tmp_path / "iface"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    from iface import actions, state
    from iface import hands as H

    monkeypatch.setattr(actions, "_need_windows", lambda: None)
    monkeypatch.setattr(H, "list_monitors", lambda: list(MONITORS))
    seen = {}

    def fake_capture(region=None, mark_cursor=True, size_for=None):
        seen["region"] = region
        vx, vy, vw, vh = region
        iw, ih = size_for(vw, vh) if size_for else actions.shot_size(vw, vh)
        path = tmp_path / "cap.png"
        path.write_bytes(b"png")
        return H.Shot({"path": str(path)}, vx, vy, vw, vh, iw, ih)

    monkeypatch.setattr(H, "capture_screen", fake_capture)
    out = tmp_path / "s.png"
    res = actions.run(
        "screenshot",
        actions.validate("screenshot", {"monitor": "1"}),
        should_cancel=lambda: False,
        out=str(out),
    )
    assert seen["region"] == (-1920, -40, 1920, 1200)
    shot = state.load_last_shot()
    assert (shot["vx"], shot["vy"], shot["vw"], shot["vh"], shot["iw"], shot["ih"], shot["monitor"]) == (
        -1920, -40, 1920, 1200, 1280, 800, 1,
    )
    assert res["monitor"] == 1
    assert actions.to_screen(640, 400, screen=False, shot=shot) == (-960, 560)
    with pytest.raises(actions.ActionError, match="not on this PC"):
        actions.run(
            "screenshot",
            actions.validate("screenshot", {"monitor": "9"}),
            should_cancel=lambda: False,
        )
