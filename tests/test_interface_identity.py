"""Identity, data folder, packaging, security model, and CLI protocol.

These run on any OS. The Windows mutex is mocked; a real single-instance
check still has to be confirmed on Windows.
"""
from __future__ import annotations

import ast
import json
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CURRENT = "Local\\Interface.single"


def test_identity_strings():
    from iface.identity import (
        APP_USER_MODEL_ID,
        COMPANY_NAME,
        ERROR_ALREADY_EXISTS,
        SINGLE_INSTANCE_MUTEX,
        SINGLE_INSTANCE_MUTEXES,
    )

    assert APP_USER_MODEL_ID == "Interface.App.1"
    assert SINGLE_INSTANCE_MUTEX == CURRENT
    assert SINGLE_INSTANCE_MUTEXES == (CURRENT,)
    assert COMPANY_NAME == "Interface"
    assert ERROR_ALREADY_EXISTS == 183


def test_version_resource_company_is_interface():
    text = (ROOT / "interface_version_info.txt").read_text(encoding="utf-8")
    assert "StringStruct(u'CompanyName', u'Interface')" in text
    assert "MIT License" in text
    assert "StringStruct(u'ProductName', u'Interface')" in text


def test_gui_uses_the_shared_identity_and_icon():
    text = (ROOT / "iface" / "gui.py").read_text(encoding="utf-8")
    assert "acquire_single_instance" in text
    assert "APP_USER_MODEL_ID" in text
    assert "load_app_icon" in text


def test_packaging_spec_uses_interface_icon_and_pyside6():
    text = (ROOT / "interface.spec").read_text(encoding="utf-8")
    assert "assets/interface.ico" in text
    assert "assets/interface.png" in text
    for name in ("iface.hands", "iface.media", "iface.paths", "iface.bridge_client", "iface.identity", "iface.usage", "iface.stdio", "iface.dpi", "iface.wait", "iface.hud", "iface.overlay", "iface.annotate", "iface.hooks", "iface.hotkey", "iface.batch", "iface.confirm", "iface.speed", "iface.voice", "iface.cursor", "iface.settings", "iface.direct_agent"):
        assert name in text
    assert "rth_boot.py" in text
    assert "PySide6.QtWidgets" in text
    assert "collect_data_files" in text
    assert 'collect_data_files("faster_whisper")' in text
    assert "faster_whisper" in text


def test_icon_files_are_a_png_and_a_multi_size_ico():
    png = (ROOT / "assets" / "interface.png").read_bytes()
    ico = (ROOT / "assets" / "interface.ico").read_bytes()
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    reserved, kind, count = struct.unpack_from("<HHH", ico, 0)
    assert (reserved, kind) == (0, 1)
    assert count >= 4
    sizes = []
    for i in range(count):
        w, h, _c, _r, _p, bpp, size, offset = struct.unpack_from("<BBBBHHII", ico, 6 + 16 * i)
        sizes.append(256 if w == 0 else w)
        blob = ico[offset:offset + size]
        assert blob.startswith(b"\x89PNG"), sizes[-1]
        assert bpp == 32
    assert {16, 32, 48, 256}.issubset(set(sizes))


def _surface(parser):
    import argparse

    options = []
    positionals = []
    commands = {}
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, sub in action.choices.items():
                commands[name] = _surface(sub)
            continue
        flags = tuple(flag for flag in action.option_strings if flag not in ("-h", "--help"))
        if flags:
            options.append(flags)
        elif action.dest != "help":
            positionals.append(action.dest)
    return {"options": options, "positionals": positionals, "commands": commands}


def test_cli_protocol_surface_is_unchanged():
    from iface.cli import EXIT_ERR, EXIT_OK, EXIT_REFUSED, EXIT_TIMEOUT, build_parser

    assert (EXIT_OK, EXIT_ERR, EXIT_REFUSED, EXIT_TIMEOUT) == (0, 1, 2, 3)
    parser = build_parser()
    assert parser.prog == "interface-cli"
    assert _surface(parser) == {
        "options": [("--approve-timeout",), ("--speed",)],
        "positionals": [],
        "commands": {
            "status": {"options": [], "positionals": [], "commands": {}},
            "log": {"options": [("-n",)], "positionals": [], "commands": {}},
            "usage": {
                "options": [],
                "positionals": [],
                "commands": {
                    "set": {"options": [("--resets",), ("--label",)], "positionals": ["percent"], "commands": {}},
                    "clear": {"options": [], "positionals": [], "commands": {}},
                    "show": {"options": [], "positionals": [], "commands": {}},
                },
            },
            "screenshot": {
                "options": [("--out",), ("--window",), ("--monitor",), ("--no-cursor",), ("--controls",), ("--max-width",), ("--scale",), ("--include-overlay",)],
                "positionals": [],
                "commands": {},
            },
            "windows": {"options": [], "positionals": [], "commands": {}},
            "click": {"options": [("--screen",), ("--space",), ("--button",), ("--double",)], "positionals": ["x", "y"], "commands": {}},
            "move": {"options": [("--screen",), ("--space",)], "positionals": ["x", "y"], "commands": {}},
            "drag": {"options": [("--screen",), ("--space",)], "positionals": ["x", "y", "x2", "y2"], "commands": {}},
            "scroll": {"options": [("--dy",), ("--at",), ("--screen",), ("--space",)], "positionals": [], "commands": {}},
            "type": {"options": [("--text-file",), ("--stdin",)], "positionals": ["text"], "commands": {}},
            "paste": {"options": [("--text-file",), ("--stdin",)], "positionals": ["text"], "commands": {}},
            "key": {"options": [], "positionals": ["keys"], "commands": {}},
            "focus": {"options": [], "positionals": ["title"], "commands": {}},
            "wait": {
                "options": [
                    ("--window",),
                    ("--gone",),
                    ("--focused",),
                    ("--text",),
                    ("--in",),
                    ("--timeout",),
                    ("--interval",),
                    ("--regex",),
                    ("--exact",),
                ],
                "positionals": [],
                "commands": {},
            },
            "annotate": {
                "options": [],
                "positionals": [],
                "commands": {
                    "circle": {"options": [("--screen",), ("--space",), ("--color",), ("--ttl",), ("--id",), ("--monitor",), ("--radius",)], "positionals": ["x", "y"], "commands": {}},
                    "ring": {"options": [("--screen",), ("--space",), ("--color",), ("--ttl",), ("--id",), ("--monitor",), ("--radius",)], "positionals": ["x", "y"], "commands": {}},
                    "rect": {"options": [("--screen",), ("--space",), ("--color",), ("--ttl",), ("--id",), ("--monitor",)], "positionals": ["x", "y", "x2", "y2"], "commands": {}},
                    "box": {"options": [("--screen",), ("--space",), ("--color",), ("--ttl",), ("--id",), ("--monitor",)], "positionals": ["x", "y", "x2", "y2"], "commands": {}},
                    "arrow": {"options": [("--screen",), ("--space",), ("--color",), ("--ttl",), ("--id",), ("--monitor",)], "positionals": ["x", "y", "x2", "y2"], "commands": {}},
                    "point": {"options": [("--screen",), ("--space",), ("--color",), ("--ttl",), ("--id",), ("--monitor",)], "positionals": ["x", "y"], "commands": {}},
                    "ripple": {"options": [("--screen",), ("--space",), ("--color",), ("--ttl",), ("--id",), ("--monitor",)], "positionals": ["x", "y"], "commands": {}},
                    "label": {"options": [("--screen",), ("--space",), ("--color",), ("--ttl",), ("--id",), ("--monitor",), ("--text",)], "positionals": ["x", "y"], "commands": {}},
                    "callout": {"options": [("--screen",), ("--space",), ("--color",), ("--ttl",), ("--id",), ("--monitor",), ("--text",)], "positionals": ["x", "y"], "commands": {}},
                    "remove": {"options": [("--id",)], "positionals": [], "commands": {}},
                    "clear": {"options": [], "positionals": [], "commands": {}},
                },
            },
            "batch": {
                "options": [("--file",), ("--stdin",), ("--steps",)],
                "positionals": [],
                "commands": {},
            },
            "confirm": {
                "options": [("--message",), ("--seconds",), ("--mode",)],
                "positionals": [],
                "commands": {},
            },
            "bridge": {
                "options": [],
                "positionals": [],
                "commands": {
                    "list": {"options": [], "positionals": [], "commands": {}},
                    "pull": {"options": [("--wait",), ("--last",)], "positionals": [], "commands": {}},
                    "reply": {"options": [("--id",), ("--text",), ("--text-file",), ("--stdin",)], "positionals": [], "commands": {}},
                },
            },
        },
    }


def test_status_json_keys_and_home(tmp_path, monkeypatch, capsys):
    home = tmp_path / "iface-home"
    monkeypatch.setenv("INTERFACE_HOME", str(home))
    from iface.cli import main

    code = main(["status"])
    line = capsys.readouterr().out.strip()
    payload = json.loads(line)
    assert code == 0
    assert set(payload) == {"ok", "window_open", "paused", "killed", "approve_each", "ready", "home", "last_shot", "pause_reason", "compact", "speed"}
    assert payload["ok"] is True and payload["window_open"] is False and payload["ready"] is False
    assert payload["home"] == str(home)
    assert payload["approve_each"] is True


def test_default_data_folder_is_localappdata_interface(tmp_path, monkeypatch):
    monkeypatch.delenv("INTERFACE_HOME", raising=False)
    local = tmp_path / "LocalAppData"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    from iface import state

    assert state.home() == local / "Interface"
    assert (local / "Interface" / "bridge").is_dir()
    assert (local / "Interface" / "shots").is_dir()
    assert {p.name for p in local.iterdir()} == {"Interface"}


def test_interface_home_override(tmp_path, monkeypatch):
    custom = tmp_path / "custom"
    monkeypatch.setenv("INTERFACE_HOME", str(custom))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "ignored"))
    from iface import state

    assert state.home() == custom
    assert (custom / "shots").is_dir() and (custom / "bridge").is_dir()
    assert not (custom / "decisions").exists()


def test_existing_install_is_left_in_place(tmp_path, monkeypatch):
    monkeypatch.delenv("INTERFACE_HOME", raising=False)
    local = tmp_path / "Local"
    folder = local / "Interface"
    folder.mkdir(parents=True)
    (folder / "control.json").write_text(
        '{"paused": true, "killed": false, "approve_each": true, "extra": 1}\n',
        encoding="utf-8",
    )
    (folder / "log.jsonl").write_text('{"kind":"kept"}\n', encoding="utf-8")
    (folder / "user-file.txt").write_text("keep", encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    from iface import state

    assert state.home() == folder
    loaded = state.Control.load()
    assert loaded.paused is True and loaded.killed is False and loaded.approve_each is True
    assert (folder / "user-file.txt").read_text(encoding="utf-8") == "keep"
    assert (folder / "log.jsonl").read_text(encoding="utf-8") == '{"kind":"kept"}\n'
    raw = json.loads((folder / "control.json").read_text(encoding="utf-8"))
    assert raw["extra"] == 1
    assert {p.name for p in local.iterdir()} == {"Interface"}


class _Mutexes:
    def __init__(self, held=()):
        self.held = set(held)
        self.calls: list[str] = []

    def create(self, name):
        self.calls.append(name)
        if name in self.held:
            return 50 + len(self.calls), 183
        self.held.add(name)
        return len(self.calls), 0


def test_new_instance_holds_the_mutex():
    from iface.identity import acquire_single_instance

    api = _Mutexes()
    status, handles = acquire_single_instance(api.create)
    assert status == "ok"
    assert api.calls == [CURRENT]
    assert handles == [1]
    assert CURRENT in api.held


def test_held_mutex_blocks_a_second_instance():
    from iface.identity import acquire_single_instance

    api = _Mutexes([CURRENT])
    status, handles = acquire_single_instance(api.create)
    assert status == "running"
    assert api.calls == [CURRENT]
    assert handles == []


def test_access_denied_means_already_running():
    """An elevated holder returns ERROR_ACCESS_DENIED to a later unelevated open."""
    from iface.identity import ERROR_ACCESS_DENIED, acquire_single_instance

    def create(_name):
        return 0, ERROR_ACCESS_DENIED

    status, handles = acquire_single_instance(create)
    assert ERROR_ACCESS_DENIED == 5
    assert status == "running" and handles == []


def test_unexpected_mutex_error_refuses_to_start():
    from iface.identity import acquire_single_instance

    def create(_name):
        return 0, 87

    status, handles = acquire_single_instance(create)
    assert status == "unavailable" and handles == []


def test_missing_mutex_handle_refuses_to_start():
    from iface.identity import acquire_single_instance

    def create(_name):
        return None, 0

    status, handles = acquire_single_instance(create)
    assert status == "unavailable" and handles == []


def test_already_exists_with_a_null_handle_still_counts():
    from iface.identity import acquire_single_instance

    def create(_name):
        return 0, 183

    status, handles = acquire_single_instance(create)
    assert status == "running" and handles == []


@pytest.mark.skipif(sys.platform.startswith("win"), reason="this path would take the real mutex")
def test_claim_single_instance_is_open_off_windows():
    pytest.importorskip("PySide6")
    from iface.gui import claim_single_instance

    assert claim_single_instance() is True


def test_iface_package_is_self_contained():
    for path in sorted((ROOT / "iface").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            for name in names:
                assert name != "src" and not name.startswith("src."), (path.name, name)


def test_hands_helpers_behave():
    from iface import bridge_client as iface_bridge
    from iface import hands as iface_hands
    from iface import media as iface_media
    from iface import paths as iface_paths

    assert iface_hands.MAX_EDGE == 1280
    assert iface_hands.parse_keys("Ctrl + S") == ["ctrl", "s"]
    # A 3840x1080 virtual desktop that starts at x=-1920, shown at 1280x360.
    point = dict(x=10, y=20, vx=-1920, vy=0, vw=3840, vh=1080, iw=1280, ih=360)
    assert iface_hands.image_to_screen(**point) == (-1920 + 30, 60)
    message = {"attachments": [{"path": "shot.png", "name": "shot.png"}]}
    assert iface_media.attachments_of(message) == message["attachments"]
    assert iface_paths.app_dir() == ROOT
    assert iface_bridge.MODEL_NAME == "grok-bot"
    hands_msgs = [{"role": "system", "content": iface_hands.HANDS_SYS}, {"role": "user", "content": "go"}]
    plan_msgs = [{"role": "system", "content": iface_hands.PLAN_SYS}]
    chat_msgs = [{"role": "user", "content": "hello"}]
    assert iface_bridge.request_kind(hands_msgs) == "hands"
    assert iface_bridge.request_kind(plan_msgs) == "plan"
    assert iface_bridge.request_kind(chat_msgs) == "chat"


def test_user_data_is_the_interface_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("INTERFACE_HOME", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    from iface.paths import user_data

    assert user_data() == tmp_path / "Interface"


def test_asset_finds_the_interface_icon():
    from iface.paths import asset

    found = asset("assets", "interface.ico")
    assert found is not None and found.is_file()
    assert found.name == "interface.ico"


def test_bridge_mailbox_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("INTERFACE_HOME", str(tmp_path / "home"))
    from iface import bridge_client
    from iface import state

    folder = state.home() / "bridge"
    rid = "abc123abc123"
    req = bridge_client.build_request(rid, [{"role": "user", "content": "hi"}], None, folder)
    state.write_json(folder / f"req-{rid}.json", req)
    found = bridge_client.pending()
    assert [item["id"] for item in found] == [rid]
    assert found[0]["messages"][0]["content"] == "hi"
    bridge_client.reply(rid, "pong")
    assert bridge_client.pending() == []
    reply = state.read_json(folder / f"reply-{rid}.json")
    assert reply["id"] == rid and reply["text"] == "pong"


def _slow_bgra_to_rgb(raw: bytes, w: int, h: int, flip: bool) -> bytes:
    """Reference per-pixel loop for the fast converter."""
    out = bytearray()
    rows = range(h - 1, -1, -1) if flip else range(h)
    for y in rows:
        for x in range(w):
            i = (y * w + x) * 4
            out += bytes([raw[i + 2], raw[i + 1], raw[i]])
    return bytes(out)


def test_bgra_to_rgb_matches_the_reference_loop():
    from iface.hands import _bgra_to_rgb as fast

    slow = _slow_bgra_to_rgb
    assert fast(bytes([1, 2, 3, 4]), 1, 1, False) == slow(bytes([1, 2, 3, 4]), 1, 1, False) == bytes([3, 2, 1])
    rows = bytes([10, 20, 30, 40, 50, 60, 70, 80, 9, 8, 7, 6, 5, 4, 3, 2])
    assert fast(rows, 2, 2, False) == slow(rows, 2, 2, False)
    assert fast(rows, 2, 2, True) == slow(rows, 2, 2, True)
    # Trailing bytes past the image are ignored.
    wide = rows + b"\xff" * 16
    assert fast(wide, 2, 2, True) == slow(wide, 2, 2, True)
    pattern = bytes((i * 17 + 3) % 256 for i in range(48 * 36 * 4))
    assert fast(pattern, 48, 36, False) == slow(pattern, 48, 36, False)
    assert fast(pattern, 48, 36, True) == slow(pattern, 48, 36, True)


def test_windows_extended_paths_compare_equal():
    from iface.state import same_path

    assert same_path(r"\\?\C:\Users\a\Interface", r"C:\Users\a\Interface")
    assert same_path(r"\\?\UNC\server\share\Interface", r"\\server\share\Interface")
    assert not same_path(r"C:\Users\a\Interface", r"C:\Users\a\Elsewhere")


def test_status_refuses_a_linked_home(tmp_path, monkeypatch, capsys):
    import json

    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    monkeypatch.setenv("INTERFACE_HOME", str(link))
    from iface.cli import main

    code = main(["status"])
    out = json.loads(capsys.readouterr().out)
    assert code == 1 and out["ok"] is False and "escapes through a link" in out["error"]
    assert not (real / "control.json").exists()


def test_interface_home_symlink_is_refused(tmp_path, monkeypatch):
    from iface import state

    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    monkeypatch.setenv("INTERFACE_HOME", str(link))
    with pytest.raises(state.StateError, match="escapes through a link"):
        state.home()
    assert not (real / "shots").exists()
    assert not (real / "control.json").exists()


def test_interface_home_parent_junction_is_refused(tmp_path, monkeypatch):
    from iface import state

    outside = tmp_path / "outside"
    outside.mkdir()
    parent = tmp_path / "parent"
    parent.mkdir()
    escape = parent / "escape"
    escape.symlink_to(outside, target_is_directory=True)
    monkeypatch.setenv("INTERFACE_HOME", str(escape / "Interface"))
    with pytest.raises(state.StateError, match="escapes through a link"):
        state.home()
    assert not (outside / "Interface").exists()


@pytest.mark.skipif(sys.platform.startswith("win"), reason="checks POSIX mode bits; Windows keeps the folder private with an ACL")
def test_data_folder_is_private_to_the_user(tmp_path, monkeypatch):
    import stat

    monkeypatch.setenv("INTERFACE_HOME", str(tmp_path / "iface"))
    from iface import state

    base = state.home()
    assert stat.S_IMODE(base.stat().st_mode) == 0o700
    assert stat.S_IMODE((base / "shots").stat().st_mode) == 0o700
    assert stat.S_IMODE((base / "bridge").stat().st_mode) == 0o700


def test_only_old_decision_files_are_removed(tmp_path, monkeypatch):
    monkeypatch.setenv("INTERFACE_HOME", str(tmp_path / "iface"))
    from iface import state

    base = state.home()
    decisions = base / "decisions"
    decisions.mkdir()
    (decisions / "abcdef012345.json").write_text('{"approved": true, "id": "abcdef012345"}', encoding="utf-8")
    (decisions / "notes.txt").write_text("keep", encoding="utf-8")
    (decisions / "secrets.json").write_text("keep", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("keep", encoding="utf-8")
    link = decisions / "012345abcdef.json"
    link.symlink_to(outside)
    state.home()
    assert not (decisions / "abcdef012345.json").exists()
    assert (decisions / "notes.txt").read_text(encoding="utf-8") == "keep"
    assert (decisions / "secrets.json").read_text(encoding="utf-8") == "keep"
    assert outside.read_text(encoding="utf-8") == "keep"
    assert link.is_symlink()


def test_mutex_api_uses_captured_last_error():
    text = (ROOT / "iface" / "identity.py").read_text(encoding="utf-8")
    gui = (ROOT / "iface" / "gui.py").read_text(encoding="utf-8")
    assert "use_last_error=True" in text
    assert "ctypes.get_last_error()" in text
    assert "windows_mutex" in gui
    assert "GetLastError" not in gui


def test_sddl_uses_the_real_user_sid(monkeypatch):
    from iface import account
    from iface.account import AccountError, folder_sddl, pipe_sddl
    from iface.approvals import (
        CLIENT_OPEN_FLAGS,
        FILE_FLAG_FIRST_PIPE_INSTANCE,
        PIPE_MAX_INSTANCES,
        PIPE_MODE,
        PIPE_OPEN_MODE,
        PIPE_REJECT_REMOTE_CLIENTS,
        SECURITY_IDENTIFICATION,
        SECURITY_SQOS_PRESENT,
    )

    sid = "S-1-5-21-100-200-300-400"
    monkeypatch.setattr(account, "current_user_sid", lambda: sid)
    folder = folder_sddl()
    pipe = pipe_sddl()
    assert folder == f"D:P(A;OICI;FA;;;{sid})(A;OICI;FA;;;SY)"
    assert pipe == f"D:P(A;;GA;;;{sid})"
    assert "SY" not in pipe
    assert "CU" not in folder and "CU" not in pipe
    assert "WD" not in folder and "AU" not in folder and "AN" not in folder
    with pytest.raises(AccountError):
        folder_sddl("CU")
    assert FILE_FLAG_FIRST_PIPE_INSTANCE == 0x00080000
    assert PIPE_MAX_INSTANCES == 1
    assert PIPE_OPEN_MODE & FILE_FLAG_FIRST_PIPE_INSTANCE
    assert PIPE_MODE & PIPE_REJECT_REMOTE_CLIENTS
    assert CLIENT_OPEN_FLAGS == (SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION)
    assert SECURITY_SQOS_PRESENT == 0x00100000
    assert SECURITY_IDENTIFICATION == 0x00010000


def test_peer_image_must_be_this_install(tmp_path):
    from iface.approvals import image_matches_install

    install = tmp_path / "dist" / "Interface"
    install.mkdir(parents=True)
    gui = install / "Interface.exe"
    cli = install / "interface-cli.exe"
    gui.write_bytes(b"gui")
    cli.write_bytes(b"cli")
    other = tmp_path / "other" / "Interface.exe"
    other.parent.mkdir()
    other.write_bytes(b"gui")
    assert image_matches_install(str(gui), str(gui), frozen=True)
    assert image_matches_install(str(cli), str(gui), frozen=True)
    assert not image_matches_install(str(other), str(gui), frozen=True)
    python = install / "python.exe"
    python.write_bytes(b"py")
    assert image_matches_install(str(python), str(gui), frozen=False)
    assert not image_matches_install(str(python), str(gui), frozen=True)
    link = tmp_path / "linked.exe"
    link.symlink_to(gui)
    assert not image_matches_install(str(link), str(gui), frozen=True)


def test_approval_nonce_is_one_time_and_bound_to_the_action():
    import time

    from iface.approvals import ApprovalError, ApprovalOffice, build_payload, hash_material, verify_grant

    office = ApprovalOffice()
    payload = build_payload("key", {"keys": "enter", "screen": False}, "key enter", 30)
    office.submit(payload)
    assert office.decide(payload["nonce"], True, "approved")
    assert office.decide(payload["nonce"], True, "again") is False
    ok, note = verify_grant(payload, office.try_result(payload["nonce"]))
    assert ok and note == "approved"
    again, note = verify_grant(payload, office.try_result(payload["nonce"]))
    assert again is False and "already used" in note

    mismatched = dict(office.try_result(payload["nonce"]))
    fresh = build_payload("key", {"keys": "enter", "screen": False}, "key enter", 30)
    mismatched["id"] = fresh["id"]
    mismatched["nonce"] = fresh["nonce"]
    mismatched["action_hash"] = "0" * 64
    ok, note = verify_grant(fresh, mismatched)
    assert ok is False and "does not match this action" in note

    expired = build_payload("click", {"x": 1, "y": 2}, "click", 30)
    ok, note = verify_grant(
        expired,
        {"v": 1, "id": expired["id"], "nonce": expired["nonce"], "action_hash": expired["action_hash"], "approved": True},
        now=expired["exp"] + 1,
    )
    assert ok is False and "expired" in note
    with pytest.raises(ApprovalError):
        office.submit(expired, now=expired["exp"] + 1)
    far = dict(build_payload("click", {"x": 1, "y": 2}, "click", 30))
    far["nonce"] = "ab" * 16
    far["exp"] = time.time() + 9999
    from iface.approvals import hash_material

    far["screen"] = []
    far["out"] = ""
    far["action_hash"] = hash_material(far["kind"], far["args"], [], "")
    with pytest.raises(ApprovalError):
        office.submit(far)
    capped = build_payload("move", {"x": 1, "y": 2}, "move", 1000)
    assert capped["exp"] - time.time() <= 91


def test_forged_files_cannot_approve(tmp_path, monkeypatch, capsys):
    import json
    import os
    import time

    monkeypatch.setenv("INTERFACE_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("INTERFACE_HOME", raising=False)
    monkeypatch.setenv("INTERFACE_HOME", str(tmp_path / "home"))
    from iface import actions, state
    from iface.cli import main

    # This test is about forged approval files, not the keyboard guard.
    monkeypatch.setattr(actions, "_focus_blocked", lambda *a, **k: None)

    home = state.home()
    state.Heartbeat(pid=os.getpid(), ts=time.time(), hwnd=1, rect=None).save()
    state.Control(approve_each=True, paused=False, killed=False).save()
    (home / "control.json").write_text(
        '{"paused": false, "killed": false, "approve_each": true, "approved": true}\n',
        encoding="utf-8",
    )
    gui = json.loads((home / "gui.json").read_text(encoding="utf-8"))
    gui["approved"] = True
    (home / "gui.json").write_text(json.dumps(gui), encoding="utf-8")
    monkeypatch.setattr(state, "_cleanup_stale_requests", lambda _base, _name: None)
    decisions = home / "decisions"
    decisions.mkdir()
    (decisions / "abcdef012345.json").write_text('{"id":"abcdef012345","approved":true,"note":"approved"}', encoding="utf-8")
    code = main(["key", "enter"])
    out = json.loads(capsys.readouterr().out)
    assert code == 2 and out["ok"] is False
    assert "refused" in out and "not accepting approvals" in out["refused"]
    assert "done" not in out
    assert (decisions / "abcdef012345.json").is_file()
    assert state.Control.load().approve_each is True
    assert state.Control.load().paused is False


def test_hello_is_not_required_for_clicks_or_typing():
    from iface.hello import HelloUnavailable, confirm_for_window, needs_hello

    for kind in ("click", "key", "type", "move", "drag", "scroll", "focus", "screenshot", "status", "windows", "log", "usage"):
        assert needs_hello(kind) is False
    for kind in ("rearm", "approve_each", "paste", "bridge_reply"):
        assert needs_hello(kind) is True
    with pytest.raises(HelloUnavailable):
        confirm_for_window(0, "re-arm")


def test_forged_approve_each_false_still_asks_the_window(tmp_path, monkeypatch, capsys):
    import json
    import os
    import time

    monkeypatch.setenv("INTERFACE_HOME", str(tmp_path / "home"))
    from iface import state
    from iface.cli import main

    state.Heartbeat(pid=os.getpid(), ts=time.time(), hwnd=1).save()
    state.Control(approve_each=False, paused=False, killed=False).save()
    code = main(["screenshot"])
    out = json.loads(capsys.readouterr().out)
    assert code == 2 and out["ok"] is False
    assert "not accepting approvals" in out["refused"]
    assert "needs Windows" not in json.dumps(out)


def test_approval_hash_binds_screen_points_and_out():
    from iface.actions import points_of
    from iface.approvals import hash_material

    shot = {"vx": 0, "vy": 0, "vw": 2560, "vh": 1440, "iw": 1280, "ih": 720}
    args = {"x": 512, "y": 288, "screen": False, "space": [1024, 576], "button": "left", "clicks": 1}
    points = [list(point) for point in points_of("click", args, shot)]
    assert points == [[1280, 720]]
    base = hash_material("click", args, points, r"C:\shots\one.png")
    assert base != hash_material("click", args, [[1, 1]], r"C:\shots\one.png")
    assert base != hash_material("click", args, points, r"C:\shots\other.png")
    assert base == hash_material("click", args, points, r"C:\shots\one.png")


def test_client_rejects_a_server_with_the_wrong_sid_or_session(tmp_path):
    from iface.approvals import server_matches

    install = tmp_path / "Interface"
    install.mkdir()
    window = install / "Interface.exe"
    window.write_bytes(b"gui")
    cli = install / "interface-cli.exe"
    cli.write_bytes(b"cli")
    sid = "S-1-5-21-100-200-300-400"
    assert server_matches(str(window), sid, 3, sid, 3, str(window), frozen=True)
    assert not server_matches(str(cli), sid, 3, sid, 3, str(window), frozen=True)
    assert not server_matches(str(window), "S-1-5-21-9-9-9-9", 3, sid, 3, str(window), frozen=True)
    assert not server_matches(str(window), sid, 4, sid, 3, str(window), frozen=True)
    assert not server_matches(str(window), "CU", 3, "CU", 3, str(window), frozen=True)


def test_gate_after_hello_stops_the_grant(tmp_path, monkeypatch):
    import os
    import time

    monkeypatch.setenv("INTERFACE_HOME", str(tmp_path / "home"))
    from iface import state
    from iface.approvals import ApprovalOffice, build_payload, settle

    state.Heartbeat(pid=os.getpid(), ts=time.time(), hwnd=1).save()
    office = ApprovalOffice()
    office.approve_each = False
    office.hello_opt_out = False
    payload = build_payload("paste", {"text": "hello"}, "paste hello", 30)
    office.submit(payload)

    def boom(*_args, **_kwargs):
        office.killed = True

    import iface.hello as hello

    original = hello.confirm_for_window
    hello.confirm_for_window = boom
    try:
        assert settle(office, payload) is True
    finally:
        hello.confirm_for_window = original
    result = office.try_result(payload["nonce"])
    assert result["approved"] is False and "kill switch" in result["note"]


def test_home_permissions_are_cached_and_pending_files_are_cleaned(tmp_path, monkeypatch):
    monkeypatch.setenv("INTERFACE_HOME", str(tmp_path / "iface"))
    from iface import state

    calls = []
    real = state._restrict_to_user

    def wrapped(path):
        calls.append(str(path))
        return real(path)

    monkeypatch.setattr(state, "_restrict_to_user", wrapped)
    base = state.home()
    first = len(calls)
    assert first >= 1
    pending = base / "pending"
    pending.mkdir()
    (pending / "abcdef012345.json").write_text("{}", encoding="utf-8")
    (pending / "notes.txt").write_text("keep", encoding="utf-8")
    state.home()
    assert len(calls) == first
    assert not (pending / "abcdef012345.json").exists()
    assert (pending / "notes.txt").read_text(encoding="utf-8") == "keep"


def test_bridge_id_rejects_path_escape(tmp_path, monkeypatch, capsys):
    import json

    monkeypatch.setenv("INTERFACE_HOME", str(tmp_path / "home"))
    from iface.bridge_client import reply, valid_bridge_id
    from iface.cli import main

    assert valid_bridge_id("abcdef012345")
    assert not valid_bridge_id(r"..\..\windows")
    assert not valid_bridge_id("../secret")
    assert not valid_bridge_id("ABCDEF012345")
    assert not valid_bridge_id("abc123")
    with pytest.raises(ValueError, match="12 lowercase hex"):
        reply(r"..\..\windows", "x")
    outside = tmp_path / "escaped.txt"
    code = main(["bridge", "reply", "--id", r"..\..\windows", "--text", "x"])
    out = json.loads(capsys.readouterr().out)
    assert code == 1 and "12 lowercase hex" in out["error"]
    assert not outside.exists()
    assert not any(tmp_path.rglob("escaped.txt"))


def test_message_mode_more_data_keeps_the_bytes():
    import struct

    from iface.approvals import ERROR_MORE_DATA, read_framed_message

    body = b'{"ok":true}'
    frame = struct.pack("<I", len(body)) + body
    chunks = [(frame[:4], ERROR_MORE_DATA), (frame[4:], 0)]
    cursor = {"i": 0}

    def read_chunk():
        item = chunks[cursor["i"]]
        cursor["i"] += 1
        return item

    assert read_framed_message(read_chunk) == body
    assert read_framed_message(lambda: (frame, 0)) == body
    assert ERROR_MORE_DATA == 234


def test_more_data_buffer_stops_at_the_frame_cap():
    from iface.approvals import FRAME_CAP, ApprovalError, read_framed_message

    calls = {"n": 0}

    def read_chunk():
        calls["n"] += 1
        return (b"a" * 4096, 234)

    with pytest.raises(ApprovalError, match="too large"):
        read_framed_message(read_chunk)
    assert calls["n"] <= (FRAME_CAP // 4096) + 1
    assert calls["n"] < 30


def test_trailing_bytes_are_rejected():
    import struct

    from iface.approvals import ApprovalError, read_framed_message

    body = b"{}"
    frame = struct.pack("<I", len(body)) + body + b"!"
    with pytest.raises(ApprovalError, match="trailing"):
        read_framed_message(lambda: (frame, 0))


def test_byte_mode_read_loops_for_the_whole_frame():
    import struct

    from iface.approvals import read_byte_frame

    body = b'{"ok":1}'
    frame = struct.pack("<I", len(body)) + body
    parts = [frame[:1], frame[1:4], frame[4:6], frame[6:]]
    cursor = {"i": 0}

    def read_some(count):
        part = parts[cursor["i"]]
        cursor["i"] += 1
        return part[:count]

    assert read_byte_frame(read_some) == body
    assert cursor["i"] == 4


def test_connect_232_disconnects_before_the_next_listen():
    from iface.approvals import ERROR_NO_DATA, apply_connect, named_pipe_connect_action

    assert ERROR_NO_DATA == 232
    assert named_pipe_connect_action(False, 232) == "disconnect"
    assert named_pipe_connect_action(False, 535) == "connected"
    assert named_pipe_connect_action(True, 0) == "connected"
    disconnected = []
    assert apply_connect(False, 232, lambda: disconnected.append("off")) is False
    assert disconnected == ["off"]


def test_one_failed_session_does_not_stop_the_pipe():
    from iface.approvals import ApprovalError, run_pipe_sessions

    attempts = {"n": 0}
    errors = []
    recycled = []

    def connect(_handle):
        return attempts["n"] < 2

    def serve(_handle):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise ApprovalError("the client is gone")

    def recycle(handle):
        recycled.append(handle)

    served = run_pipe_sessions(
        "pipe",
        lambda: attempts["n"] >= 2,
        connect,
        serve,
        recycle,
        on_error=errors.append,
    )
    assert served == 1
    assert attempts["n"] == 2
    assert len(errors) == 1
    assert recycled == ["pipe", "pipe"]


def test_pipe_handle_is_reused_across_connections():
    from iface.approvals import run_pipe_sessions

    created = []
    recycled = []
    closed = []
    seen = {"n": 0}

    def create():
        created.append("pipe")
        return "pipe"

    def connect(_handle):
        return seen["n"] < 2

    def serve(_handle):
        seen["n"] += 1

    def recycle(handle):
        recycled.append(handle)

    def close(handle):
        closed.append(handle)

    handle = create()
    served = run_pipe_sessions(handle, lambda: seen["n"] >= 2, connect, serve, recycle)
    close(handle)
    assert served == 2
    assert created == ["pipe"]
    assert recycled == ["pipe", "pipe"]
    assert closed == ["pipe"]


def test_approval_text_includes_out_path():
    from iface.cli import describe_approval

    text = describe_approval("screenshot of whole desktop", [], r"C:\shots\one.png")
    assert "out C:\\shots\\one.png" in text
    click = describe_approval("click at image (1,2)", [[10, 20]], "")
    assert "screen (10,20)" in click
    assert "out " not in click


def test_hello_result_iid_matches_the_sdk():
    from iface.hello import HelloAPIError, _winrt_piid

    signature = (
        "pinterface({9fc2b0bb-e446-44e2-aa61-9cab8f636af2};"
        "enum(Windows.Security.Credentials.UI.UserConsentVerificationResult;i4))"
    )
    assert str(_winrt_piid(signature)) == "fd596ffd-2318-558f-9dbe-d21df43764a5"
    api = HelloAPIError("Windows Hello could not be called (0x80004005).")
    assert "not set up" not in str(api)
    assert "could not be called" in str(api)



def test_trust_guid_builds_the_wintrust_action_id():
    import ctypes
    import uuid

    from iface.approvals import _trust_guid

    action = _trust_guid()
    raw = ctypes.string_at(ctypes.byref(action), 16)
    assert uuid.UUID(bytes_le=raw) == uuid.UUID("00aac56b-cd44-11d0-8cc2-00c04fc295ee")


def test_iface_functions_import_wintypes_before_use():
    missing: list[tuple[str, int]] = []
    for path in sorted((ROOT / "iface").glob("*.py")):
        missing.extend(_wintypes_uses_without_import(path))
    assert missing == [], missing


def _wintypes_uses_without_import(path: Path) -> list[tuple[str, int]]:
    class Checker(ast.NodeVisitor):
        def __init__(self) -> None:
            self.scopes: list[set[str]] = [set()]
            self.missing: list[tuple[str, int]] = []

        def visit_Import(self, node: ast.Import) -> None:
            for alias in node.names:
                self.scopes[-1].add(alias.asname or alias.name.split(".")[0])

        def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
            for alias in node.names:
                self.scopes[-1].add(alias.asname or alias.name)

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            self._visit_function(node)

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            self._visit_function(node)

        def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
            bound: set[str] = set()
            for arg in list(node.args.posonlyargs) + list(node.args.args) + list(node.args.kwonlyargs):
                bound.add(arg.arg)
            if node.args.vararg:
                bound.add(node.args.vararg.arg)
            if node.args.kwarg:
                bound.add(node.args.kwarg.arg)
            self.scopes.append(bound)
            for stmt in node.body:
                self.visit(stmt)
            self.scopes.pop()

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            self.scopes.append(set())
            for stmt in node.body:
                self.visit(stmt)
            self.scopes.pop()

        def visit_Name(self, node: ast.Name) -> None:
            if isinstance(node.ctx, ast.Store):
                self.scopes[-1].add(node.id)
            elif isinstance(node.ctx, ast.Load) and node.id == "wintypes":
                if not any("wintypes" in scope for scope in self.scopes):
                    self.missing.append((path.name, node.lineno))

        def visit_Assign(self, node: ast.Assign) -> None:
            self.visit(node.value)
            for target in node.targets:
                self.visit(target)

        def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
            if node.value is not None:
                self.visit(node.value)
            self.visit(node.target)

        def visit_For(self, node: ast.For) -> None:
            self.visit(node.iter)
            self.visit(node.target)
            for stmt in node.body + node.orelse:
                self.visit(stmt)

        def visit_With(self, node: ast.With) -> None:
            for item in node.items:
                self.visit(item.context_expr)
                if item.optional_vars is not None:
                    self.visit(item.optional_vars)
            for stmt in node.body:
                self.visit(stmt)

        def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
            if node.type is not None:
                self.visit(node.type)
            if node.name:
                self.scopes[-1].add(node.name)
            for stmt in node.body:
                self.visit(stmt)

    checker = Checker()
    checker.visit(ast.parse(path.read_text(encoding="utf-8")))
    return checker.missing


def _fake_clipboard(monkeypatch, order, handles, sizes):
    import ctypes

    from iface import hands

    got = []
    sized = []
    locked = []
    closed = {"n": 0}

    class User32:
        def OpenClipboard(self, _hwnd):
            return 1

        def CloseClipboard(self):
            closed["n"] += 1
            return 1

        def EnumClipboardFormats(self, fmt):
            fmt = int(fmt)
            if fmt == 0:
                return order[0] if order else 0
            index = order.index(fmt)
            return order[index + 1] if index + 1 < len(order) else 0

        def GetClipboardData(self, fmt):
            fmt = int(fmt)
            got.append(fmt)
            return handles[fmt]

    class Kernel32:
        def GlobalSize(self, handle):
            handle = int(handle)
            sized.append(handle)
            return sizes[handle]

        def GlobalLock(self, handle):
            locked.append(int(handle))
            return handle

        def GlobalUnlock(self, _handle):
            return 1

    monkeypatch.setattr(hands, "_clipboard_open", lambda: (User32(), Kernel32()))
    return got, sized, locked, closed, ctypes


def test_clipboard_snapshot_skips_gdi_handles_and_empty_memory(monkeypatch):
    import ctypes

    from iface import hands

    unicode_text = b"h\x00i\x00\x00\x00"
    dib = b"dib-bytes"
    unicode_buf = ctypes.create_string_buffer(unicode_text)
    dib_buf = ctypes.create_string_buffer(dib)
    unicode_handle = ctypes.addressof(unicode_buf)
    dib_handle = ctypes.addressof(dib_buf)
    empty_handle = 0x300

    order = [2, 13, 0x0300, 0xC000, 8, 0x8E]
    handles = {
        2: 0x100,
        13: unicode_handle,
        0x0300: 0x200,
        0xC000: empty_handle,
        8: dib_handle,
        0x8E: 0x400,
    }
    sizes = {unicode_handle: len(unicode_text), empty_handle: 0, dib_handle: len(dib)}
    got, sized, locked, closed, _ctypes = _fake_clipboard(monkeypatch, order, handles, sizes)

    items = hands.clipboard_snapshot()
    assert items == [(13, unicode_text), (8, dib)]
    assert got == [13, 0xC000, 8]
    assert 0x100 not in sized and 0x200 not in sized and 0x400 not in sized
    assert sized == [unicode_handle, empty_handle, dib_handle]
    assert locked == [unicode_handle, dib_handle]
    assert closed["n"] == 1


@pytest.mark.parametrize(
    "fmt",
    [2, 3, 9, 14, 0x82, 0x83, 0x8E, 0x0300, 0x0380, 0x03FF],
)
def test_clipboard_snapshot_skips_each_gdi_format(fmt, monkeypatch):
    from iface import hands

    got, sized, locked, closed, _ctypes = _fake_clipboard(monkeypatch, [fmt], {fmt: 0x100}, {0x100: 16})
    items = hands.clipboard_snapshot()
    assert items == []
    assert got == []
    assert sized == []
    assert locked == []
    assert closed["n"] == 1


def test_clipboard_snapshot_keeps_memory_formats_outside_the_gdi_range(monkeypatch):
    import ctypes

    from iface import hands

    payload = b"private"
    buf = ctypes.create_string_buffer(payload)
    handle = ctypes.addressof(buf)
    # 0x02FF is CF_PRIVATELAST; 0x0400 is just after CF_GDIOBJLAST.
    order = [0x02FF, 0x0400]
    handles = {0x02FF: handle, 0x0400: handle}
    sizes = {handle: len(payload)}
    got, _sized, locked, closed, _ctypes = _fake_clipboard(monkeypatch, order, handles, sizes)

    items = hands.clipboard_snapshot()
    assert items == [(0x02FF, payload), (0x0400, payload)]
    assert got == order
    assert locked == [handle, handle]
    assert closed["n"] == 1


def test_clipboard_snapshot_still_refuses_an_unreadable_memory_format(monkeypatch):
    from iface import hands

    _got, _sized, _locked, closed, _ctypes = _fake_clipboard(monkeypatch, [13], {13: 0}, {})
    with pytest.raises(RuntimeError, match="clipboard format 13 could not be read"):
        hands.clipboard_snapshot()
    assert closed["n"] == 1


def test_clipboard_snapshot_still_refuses_a_lock_failure(monkeypatch):
    from iface import hands

    got, sized, locked, closed, _ctypes = _fake_clipboard(monkeypatch, [13], {13: 0x50}, {0x50: 4})

    class Kernel32:
        def GlobalSize(self, handle):
            sized.append(int(handle))
            return 4

        def GlobalLock(self, handle):
            locked.append(int(handle))
            return 0

        def GlobalUnlock(self, _handle):
            raise AssertionError("unlock should not run when lock failed")

    user32, _kernel32 = hands._clipboard_open()
    monkeypatch.setattr(hands, "_clipboard_open", lambda: (user32, Kernel32()))
    with pytest.raises(RuntimeError, match="clipboard format 13 could not be locked"):
        hands.clipboard_snapshot()
    assert got == [13]
    assert closed["n"] == 1
