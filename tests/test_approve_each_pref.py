"""Persisted approve-each preference: DPAPI-protected, GUI-only, fail closed to ON."""
from __future__ import annotations

import ast
import hashlib
import hmac
import json
import os
import struct
import sys
import threading
import time
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TEST_SID = "S-1-5-21-100-200-300-1001"
OTHER_SID = "S-1-5-21-9-9-9-9"
_MOCK_MAGIC = b"IFACE-MOCK-DPAPI\0"


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("INTERFACE_HOME", str(tmp_path / "iface"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    from iface import state

    state._home_cache = None
    yield tmp_path / "iface"
    state._home_cache = None


def _mock_protect(plain: bytes, entropy: bytes, description: str) -> bytes:
    desc = (description or "").encode("utf-8")
    entropy = bytes(entropy or b"")
    plain = bytes(plain)
    mac = hmac.new(entropy, desc + b"\0" + plain, hashlib.sha256).digest()
    return (
        _MOCK_MAGIC
        + struct.pack(">I", len(desc))
        + desc
        + struct.pack(">I", len(entropy))
        + entropy
        + mac
        + struct.pack(">I", len(plain))
        + plain
    )


def _mock_unprotect(blob: bytes, entropy: bytes) -> bytes:
    from iface.prefs import PrefError

    raw = bytes(blob or b"")
    if not raw.startswith(_MOCK_MAGIC):
        raise PrefError("CryptUnprotectData failed")
    pos = len(_MOCK_MAGIC)
    if len(raw) < pos + 4:
        raise PrefError("CryptUnprotectData failed")

    def _take() -> bytes:
        nonlocal pos
        if pos + 4 > len(raw):
            raise PrefError("CryptUnprotectData failed")
        (n,) = struct.unpack_from(">I", raw, pos)
        pos += 4
        if n < 0 or pos + n > len(raw):
            raise PrefError("CryptUnprotectData failed")
        chunk = raw[pos : pos + n]
        pos += n
        return chunk

    desc = _take()
    stored_entropy = _take()
    if pos + 32 > len(raw):
        raise PrefError("CryptUnprotectData failed")
    mac = raw[pos : pos + 32]
    pos += 32
    if pos + 4 > len(raw):
        raise PrefError("CryptUnprotectData failed")
    (n,) = struct.unpack_from(">I", raw, pos)
    pos += 4
    if n < 0 or pos + n > len(raw):
        raise PrefError("CryptUnprotectData failed")
    plain = raw[pos : pos + n]
    if stored_entropy != bytes(entropy or b""):
        raise PrefError("CryptUnprotectData failed")
    expected = hmac.new(stored_entropy, desc + b"\0" + plain, hashlib.sha256).digest()
    if not hmac.compare_digest(mac, expected):
        raise PrefError("CryptUnprotectData failed")
    return plain


def install_mock_dpapi(monkeypatch, sid: str = TEST_SID) -> None:
    from iface import prefs

    monkeypatch.setattr(prefs, "crypto_ready", lambda: True)
    monkeypatch.setattr(prefs, "current_sid", lambda: sid)
    monkeypatch.setattr(prefs, "protect", _mock_protect)
    monkeypatch.setattr(prefs, "unprotect", _mock_unprotect)


def test_missing_pref_is_on(home):
    from iface import prefs

    assert prefs.load_approve_each() is True
    assert not prefs.pref_path().exists()


def test_without_dpapi_always_on_and_saves_nothing(home, monkeypatch):
    from iface import prefs

    monkeypatch.setattr(prefs, "crypto_ready", lambda: False)
    assert prefs.load_approve_each() is True
    assert prefs.save_approve_each(False) is False
    assert not prefs.pref_path().exists()
    assert prefs.load_approve_each() is True


def test_round_trip_with_mocked_dpapi(home, monkeypatch):
    from iface import prefs

    install_mock_dpapi(monkeypatch)
    assert prefs.save_approve_each(False) is True
    path = prefs.pref_path()
    assert path.is_file()
    raw = path.read_bytes()
    assert raw.startswith(_MOCK_MAGIC)
    # The on-disk file is not a plaintext JSON preference.
    with pytest.raises(Exception):
        json.loads(raw.decode("utf-8"))
    assert prefs.load_approve_each() is False
    assert prefs.save_approve_each(True) is True
    assert prefs.load_approve_each() is True


def test_tampered_blob_falls_back_to_on(home, monkeypatch):
    from iface import prefs

    install_mock_dpapi(monkeypatch)
    assert prefs.save_approve_each(False) is True
    path = prefs.pref_path()
    blob = bytearray(path.read_bytes())
    blob[-1] ^= 0xFF
    path.write_bytes(bytes(blob))
    assert prefs.load_approve_each() is True


def test_truncated_file_falls_back_to_on(home, monkeypatch):
    from iface import prefs

    install_mock_dpapi(monkeypatch)
    assert prefs.save_approve_each(False) is True
    path = prefs.pref_path()
    path.write_bytes(path.read_bytes()[:8])
    assert prefs.load_approve_each() is True


def test_garbage_file_falls_back_to_on(home, monkeypatch):
    from iface import prefs

    install_mock_dpapi(monkeypatch)
    prefs.pref_path().write_bytes(b"this is not a dpapi blob")
    assert prefs.load_approve_each() is True


def test_wrong_purpose_falls_back_to_on(home, monkeypatch):
    from iface import prefs

    install_mock_dpapi(monkeypatch)
    other = "Interface.something_else"
    blob = prefs.protect(
        prefs._payload(False, TEST_SID, other),
        prefs._entropy(other, TEST_SID),
        other,
    )
    prefs.pref_path().write_bytes(blob)
    assert prefs.load_approve_each() is True


def test_wrong_sid_in_payload_falls_back_to_on(home, monkeypatch):
    from iface import prefs

    install_mock_dpapi(monkeypatch)
    # Same DPAPI entropy as the current user, but a foreign SID inside.
    blob = prefs.protect(
        prefs._payload(False, OTHER_SID, prefs.PURPOSE),
        prefs._entropy(prefs.PURPOSE, TEST_SID),
        prefs.PURPOSE,
    )
    prefs.pref_path().write_bytes(blob)
    assert prefs.load_approve_each() is True


def test_wrong_sid_entropy_falls_back_to_on(home, monkeypatch):
    from iface import prefs

    install_mock_dpapi(monkeypatch)
    blob = prefs.protect(
        prefs._payload(False, OTHER_SID, prefs.PURPOSE),
        prefs._entropy(prefs.PURPOSE, OTHER_SID),
        prefs.PURPOSE,
    )
    prefs.pref_path().write_bytes(blob)
    assert prefs.load_approve_each() is True


def test_dpapi_exception_falls_back_to_on(home, monkeypatch):
    from iface import prefs

    install_mock_dpapi(monkeypatch)
    assert prefs.save_approve_each(False) is True

    def boom(*_args, **_kwargs):
        raise prefs.PrefError("CryptUnprotectData failed")

    monkeypatch.setattr(prefs, "unprotect", boom)
    assert prefs.load_approve_each() is True


def test_control_json_cannot_change_the_pref(home, monkeypatch):
    from iface import prefs, state

    install_mock_dpapi(monkeypatch)
    assert prefs.save_approve_each(True) is True
    state.Control(approve_each=False, paused=False, killed=False).save()
    (state.home() / "control.json").write_text(
        '{"paused": false, "killed": false, "approve_each": false}\n',
        encoding="utf-8",
    )
    assert prefs.load_approve_each() is True
    assert prefs.save_approve_each(False) is True
    (state.home() / "control.json").write_text(
        '{"paused": false, "killed": false, "approve_each": true, "approved": true}\n',
        encoding="utf-8",
    )
    assert prefs.load_approve_each() is False


def test_cli_source_cannot_change_the_setting():
    """The CLI must not import the preference module or name the pref file."""
    cli = (ROOT / "iface" / "cli.py").read_text(encoding="utf-8")
    assert "approve_each.dpapi" not in cli
    assert "prefs" not in cli
    assert "direct_api.dpapi" not in cli
    assert "settings" not in cli
    tree = ast.parse(cli)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert "prefs" not in alias.name
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            assert module != "prefs" and not module.endswith(".prefs")
            for alias in node.names:
                assert alias.name != "prefs"
    # And no other non-GUI iface module should import it either.
    for path in sorted((ROOT / "iface").glob("*.py")):
        if path.name in {"prefs.py", "gui.py", "settings.py"}:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert "prefs" not in alias.name, path.name
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                assert module != "prefs" and not module.endswith(".prefs"), path.name
                for alias in node.names:
                    assert alias.name != "prefs", path.name


def _pump(app, seconds: float = 0.8) -> None:
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def _assert_off_banner(text: str, saved_at: float | None = None) -> None:
    from iface import prefs

    if saved_at is None:
        assert text.startswith("Approve-each OFF since "), text
        assert text.endswith("(saved setting)"), text
    else:
        assert text == prefs.off_banner_text(saved_at)


def test_turning_off_without_hello_does_not_save(home, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from iface import hello, prefs
    from iface.gui import InterfaceWindow

    install_mock_dpapi(monkeypatch)

    def deny(*_args, **_kwargs):
        raise hello.HelloError("Windows Hello did not verify this action (cancelled)")

    monkeypatch.setattr(hello, "confirm_for_window", deny)
    app = QApplication.instance() or QApplication([])
    win = InterfaceWindow()
    win.show()
    app.processEvents()
    assert win.approve_each is True
    win.approve_box.setChecked(False)
    _pump(app)
    assert win.approve_each is True
    assert win.approve_box.isChecked() is True
    assert prefs.load_approve_each() is True
    assert not prefs.pref_path().exists() or prefs.load_approve_each() is True
    win.close()
    app.processEvents()


def test_hello_opt_out_turns_off_for_the_session_only(home, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from iface import prefs
    from iface.gui import InterfaceWindow

    install_mock_dpapi(monkeypatch)
    app = QApplication.instance() or QApplication([])
    win = InterfaceWindow()
    win.show()
    app.processEvents()
    win._opt_out_hello()
    win.approve_box.setChecked(False)
    _pump(app, 0.3)
    assert win.approve_each is False
    assert prefs.load_approve_each() is True
    assert not prefs.pref_path().exists()
    win.close()
    app.processEvents()


def test_turning_on_saves_without_hello(home, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from iface import hello, prefs
    from iface.gui import InterfaceWindow

    install_mock_dpapi(monkeypatch)
    assert prefs.save_approve_each(False) is True

    def boom(*_args, **_kwargs):
        raise hello.HelloError("Hello should not run when turning approve-each on")

    monkeypatch.setattr(hello, "confirm_for_window", boom)
    app = QApplication.instance() or QApplication([])
    win = InterfaceWindow()
    win.show()
    app.processEvents()
    assert win.approve_each is False
    win.approve_box.setChecked(True)
    _pump(app, 0.3)
    assert win.approve_each is True
    assert prefs.load_approve_each() is True
    assert win.pref_lab.isHidden()
    win.close()
    app.processEvents()


def test_turning_off_after_hello_saves(home, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from iface import hello, prefs
    from iface.gui import InterfaceWindow

    install_mock_dpapi(monkeypatch)
    monkeypatch.setattr(hello, "confirm_for_window", lambda *_args, **_kwargs: None)
    app = QApplication.instance() or QApplication([])
    win = InterfaceWindow()
    win.show()
    app.processEvents()
    win.approve_box.setChecked(False)
    _pump(app)
    assert win.approve_each is False
    assert prefs.load_approve_each() is False
    assert not win.pref_lab.isHidden()
    _assert_off_banner(win.pref_lab.text())
    win.close()
    app.processEvents()


def test_window_restores_saved_off_and_shows_banner(home, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from iface import prefs, state
    from iface.gui import InterfaceWindow

    install_mock_dpapi(monkeypatch)
    assert prefs.save_approve_each(False) is True
    # A leftover kill in control.json still must not come back.
    state.Control(killed=True, paused=True, approve_each=True).save()
    app = QApplication.instance() or QApplication([])
    win = InterfaceWindow()
    win.show()
    app.processEvents()
    assert win.approve_each is False and win.office.approve_each is False
    assert win.killed is False and win.paused is False
    assert win.approve_box.isChecked() is False
    assert not win.pref_lab.isHidden()
    loaded = prefs.load_pref()
    _assert_off_banner(win.pref_lab.text(), loaded.saved_at)
    entries, _ = state.read_log(0)
    assert any(
        e.get("kind") == "interface"
        and e.get("status") == "setting"
        and str(e.get("detail")) == prefs.off_banner_text(loaded.saved_at)
        for e in entries
    )
    assert loaded.saved_at is not None
    win.close()
    app.processEvents()


def test_forged_control_json_does_not_restore_off(home, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from iface import prefs, state
    from iface.gui import InterfaceWindow

    install_mock_dpapi(monkeypatch)
    state.Control(killed=False, paused=False, approve_each=False).save()
    app = QApplication.instance() or QApplication([])
    win = InterfaceWindow()
    win.show()
    app.processEvents()
    assert win.approve_each is True and win.office.approve_each is True
    assert win.pref_lab.isHidden()
    assert prefs.load_approve_each() is True
    win.close()
    app.processEvents()


def test_symlink_pref_falls_back_to_on(home, monkeypatch):
    from iface import prefs

    install_mock_dpapi(monkeypatch)
    assert prefs.save_approve_each(False) is True
    real = prefs.pref_path().with_name("real.bin")
    prefs.pref_path().rename(real)
    os.symlink(real, prefs.pref_path())
    assert prefs.load_approve_each() is True


def test_unlink_pref_clears_readonly_and_retries(home, monkeypatch):
    from iface import prefs

    install_mock_dpapi(monkeypatch)
    assert prefs.save_approve_each(False) is True
    path = prefs.pref_path()
    os.chmod(path, 0o444)
    real = Path.unlink

    def checked(self, *a, **k):
        if self == path and not (self.stat().st_mode & 0o200):
            raise PermissionError("readonly")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "unlink", checked)
    assert prefs._unlink_pref(path) is True
    assert not path.exists()
    assert prefs.load_approve_each() is True


def test_failed_on_save_warns_when_off_remains(home, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from iface import prefs, state
    from iface.gui import InterfaceWindow

    install_mock_dpapi(monkeypatch)
    assert prefs.save_approve_each(False) is True
    app = QApplication.instance() or QApplication([])
    win = InterfaceWindow()
    win.show()
    app.processEvents()
    assert win.approve_each is False

    def deny(*_a, **_k):
        raise PermissionError("access denied")

    with monkeypatch.context() as m:
        fake_os = types.SimpleNamespace(**{k: getattr(os, k) for k in dir(os) if not k.startswith("__")})
        fake_os.replace = deny
        m.setattr(prefs, "os", fake_os)
        target = prefs.pref_path()
        real_unlink = Path.unlink
        m.setattr(Path, "unlink", lambda self, *a, **k: deny() if self == target else real_unlink(self, *a, **k))
        m.setattr(prefs, "time", types.SimpleNamespace(sleep=lambda s: None, time=time.time, strftime=time.strftime, localtime=time.localtime))
        win.approve_box.setChecked(True)
        _pump(app, 0.2)
        assert win.approve_each is True
        assert not win.pref_lab.isHidden()
        assert "could not clear saved OFF" in win.pref_lab.text()
        assert "next launch will be OFF" in win.pref_lab.text()
        assert win._saved_approve_each_off is True
        entries, _ = state.read_log(0)
        assert any("could not clear saved OFF" in str(e.get("detail")) for e in entries)
    assert prefs.load_approve_each() is False
    win.close()
    app.processEvents()


def test_reenable_during_hello_does_not_save_off(home, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from iface import hello, prefs
    from iface.gui import InterfaceWindow

    install_mock_dpapi(monkeypatch)
    gate = threading.Event()
    monkeypatch.setattr(hello, "confirm_for_window", lambda *_a, **_k: gate.wait(5))
    app = QApplication.instance() or QApplication([])
    win = InterfaceWindow()
    win.show()
    app.processEvents()
    win.approve_box.setChecked(False)
    _pump(app, 0.1)
    win.approve_box.setChecked(True)
    _pump(app, 0.1)
    assert win.approve_each is True and prefs.load_approve_each() is True
    gate.set()
    _pump(app, 0.5)
    assert win.approve_each is True
    assert prefs.load_approve_each() is True
    assert win.approve_box.isChecked() is True
    win.close()
    app.processEvents()


def test_kill_persists_on_so_a_restart_is_attended(home, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from iface import prefs
    from iface.gui import InterfaceWindow

    install_mock_dpapi(monkeypatch)
    assert prefs.save_approve_each(False) is True
    app = QApplication.instance() or QApplication([])
    win = InterfaceWindow()
    win.show()
    app.processEvents()
    assert win.approve_each is False
    win.kill()
    _pump(app, 0.2)
    assert win.killed is True
    assert win.approve_each is True
    assert prefs.load_approve_each() is True
    win.close()
    app.processEvents()
    win2 = InterfaceWindow()
    win2.show()
    app.processEvents()
    assert win2.killed is False and win2.paused is False
    assert win2.approve_each is True and win2.office.approve_each is True
    assert win2.pref_lab.isHidden()
    win2.close()
    app.processEvents()


def test_save_swallows_pref_path_errors(home, monkeypatch):
    from iface import prefs, state

    install_mock_dpapi(monkeypatch)
    monkeypatch.setattr(state, "home", lambda: (_ for _ in ()).throw(state.StateError("linked")))
    assert prefs.save_approve_each(True) is False
    assert prefs.save_approve_each(False) is False


def test_failed_off_save_is_shown_and_logged(home, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from iface import hello, prefs, state
    from iface.gui import InterfaceWindow

    install_mock_dpapi(monkeypatch)
    monkeypatch.setattr(hello, "confirm_for_window", lambda *_a, **_k: None)
    app = QApplication.instance() or QApplication([])
    win = InterfaceWindow()
    win.show()
    app.processEvents()

    def deny(*_a, **_k):
        raise PermissionError("access denied")

    with monkeypatch.context() as m:
        fake_os = types.SimpleNamespace(**{k: getattr(os, k) for k in dir(os) if not k.startswith("__")})
        fake_os.replace = deny
        m.setattr(prefs, "os", fake_os)
        m.setattr(prefs, "time", types.SimpleNamespace(sleep=lambda s: None, time=time.time, strftime=time.strftime, localtime=time.localtime))
        win.approve_box.setChecked(False)
        _pump(app)
        assert win.approve_each is False
        assert prefs.load_approve_each() is True
        assert not win.pref_lab.isHidden()
        assert "not saved" in win.pref_lab.text()
        entries, _ = state.read_log(0)
        assert any("not saved" in str(e.get("detail")) for e in entries)
    win.close()
    app.processEvents()


def test_bool_version_is_rejected(home, monkeypatch):
    from iface import prefs

    install_mock_dpapi(monkeypatch)
    blob = prefs.protect(
        json.dumps(
            {"v": True, "sid": TEST_SID, "purpose": prefs.PURPOSE, "value": "off"},
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8"),
        prefs._entropy(prefs.PURPOSE, TEST_SID),
        prefs.PURPOSE,
    )
    prefs.pref_path().write_bytes(blob)
    assert prefs.load_approve_each() is True


def test_slow_hello_saves_off_despite_refresh(home, monkeypatch):
    """Hello takes longer than the 250 ms poll. The box stays unticked and OFF is saved."""
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from iface import hello, prefs
    from iface.gui import InterfaceWindow

    install_mock_dpapi(monkeypatch)
    monkeypatch.setattr(hello, "confirm_for_window", lambda *_a, **_k: time.sleep(1.0))
    app = QApplication.instance() or QApplication([])
    win = InterfaceWindow()
    win.show()
    app.processEvents()
    win.approve_box.setChecked(False)
    _pump(app, 0.5)
    assert win._pending_off_token
    assert win.approve_box.isChecked() is False
    assert win.approve_each is True
    _pump(app, 1.2)
    assert win.approve_each is False
    assert prefs.load_approve_each() is False
    assert win.approve_box.isChecked() is False
    assert not win.pref_lab.isHidden()
    _assert_off_banner(win.pref_lab.text())
    win.close()
    app.processEvents()


def _forge_saved_at(prefs, saved_at_json: str) -> None:
    body = '{"purpose":"Interface.approve_each","saved_at":%s,"sid":"%s","v":1,"value":"off"}' % (
        saved_at_json,
        TEST_SID,
    )
    path = prefs.pref_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_mock_protect(body.encode(), prefs._entropy(prefs.PURPOSE, TEST_SID), prefs.PURPOSE))


@pytest.mark.parametrize("raw", ["NaN", "Infinity", "-Infinity", "1e300", "-1e18", "-1"])
def test_saved_at_out_of_range_is_no_timestamp(home, monkeypatch, raw):
    from iface import prefs

    install_mock_dpapi(monkeypatch)
    _forge_saved_at(prefs, raw)
    pref = prefs.load_pref()
    assert pref.approve_each is False
    assert pref.saved_at is None
    assert prefs.off_banner_text(pref.saved_at) == "Approve-each OFF (saved setting)"
    assert prefs.off_banner_text(float(raw)) == "Approve-each OFF (saved setting)"


def test_nan_saved_at_does_not_break_window_launch(home, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from iface import prefs
    from iface.gui import InterfaceWindow

    install_mock_dpapi(monkeypatch)
    _forge_saved_at(prefs, "NaN")
    app = QApplication.instance() or QApplication([])
    win = InterfaceWindow()
    win.show()
    app.processEvents()
    assert win.approve_each is False
    assert win.pref_lab.text() == "Approve-each OFF (saved setting)"
    win.close()
    app.processEvents()
