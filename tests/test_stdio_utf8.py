"""CLI output must survive characters the ANSI code page cannot encode.

Windows pipes (and the frozen PyInstaller build, which ignores
PYTHONIOENCODING) use cp1252. Printing a window title that contains U+FF08
used to raise UnicodeEncodeError after the action had already run.
"""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TITLE = "*turbo_snail_v5（Personal Mode）😀"


class _Rigid:
    """A stream whose reconfigure is refused. Optional buffer and encoder."""

    def __init__(self, encoding="cp1252", buffer=None):
        self.encoding = encoding
        self.errors = "strict"
        self.buffer = buffer
        self.parts: list[str] = []

    def reconfigure(self, **_kwargs):
        raise io.UnsupportedOperation("encoding is fixed")

    def write(self, text):
        if self.buffer is None:
            text.encode(self.encoding, self.errors)
        self.parts.append(text)
        return len(text)

    def flush(self):
        if self.buffer is not None:
            self.buffer.flush()


def test_cp1252_strict_cannot_encode_the_title():
    buf = io.BytesIO()
    stream = io.TextIOWrapper(buf, encoding="cp1252", errors="strict")
    with pytest.raises(UnicodeEncodeError):
        stream.write(TITLE + "\n")
        stream.flush()


def test_emit_reconfigures_cp1252_stdout_to_utf8():
    from iface.stdio import emit_json

    buf = io.BytesIO()
    stream = io.TextIOWrapper(buf, encoding="cp1252", errors="strict")
    old = sys.stdout
    sys.stdout = stream
    try:
        payload = {"ok": True, "windows": [{"hwnd": 1, "title": TITLE}]}
        emit_json(payload)
        stream.flush()
        raw = buf.getvalue()
    finally:
        sys.stdout = old
    assert TITLE.encode("utf-8") in raw
    assert json.loads(raw.decode("utf-8")) == payload


def test_emit_writes_utf8_bytes_when_reconfigure_is_refused(monkeypatch):
    from iface.stdio import emit_json

    buf = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", _Rigid(buffer=buf))
    payload = {"ok": True, "title": TITLE}
    emit_json(payload)
    assert json.loads(buf.getvalue().decode("utf-8")) == payload
    assert "（".encode("utf-8") in buf.getvalue()


def test_emit_falls_back_to_ascii_json_when_utf8_is_impossible(monkeypatch):
    from iface.stdio import emit_json

    stream = _Rigid(encoding="ascii")
    monkeypatch.setattr(sys, "stdout", stream)
    emit_json({"ok": True, "title": TITLE})
    text = "".join(stream.parts)
    assert text.isascii()
    assert json.loads(text)["title"] == TITLE


def test_configure_stdio_covers_stderr_and_missing_streams(monkeypatch):
    from iface.stdio import configure_stdio

    err = io.BytesIO()
    wrapped = io.TextIOWrapper(err, encoding="cp1252", errors="strict")
    monkeypatch.setattr(sys, "stderr", wrapped)
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stdin", None)
    configure_stdio()
    print(TITLE, file=sys.stderr)
    sys.stderr.flush()
    assert json.loads(json.dumps(TITLE)) == TITLE
    assert TITLE.encode("utf-8") in err.getvalue()


def _cp1252_pipe(monkeypatch):
    out_buf = io.BytesIO()
    err_buf = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(out_buf, encoding="cp1252", errors="strict"))
    monkeypatch.setattr(sys, "stderr", io.TextIOWrapper(err_buf, encoding="cp1252", errors="strict"))
    return out_buf


def test_log_round_trips_a_non_cp1252_title(tmp_path, monkeypatch):
    monkeypatch.setenv("INTERFACE_HOME", str(tmp_path / "iface"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    from iface import state
    from iface.cli import main

    state.log_event("focus", "done", f"focused {TITLE}", {"title": TITLE})
    out_buf = _cp1252_pipe(monkeypatch)
    assert main(["log", "-n", "5"]) == 0
    sys.stdout.flush()
    logged = json.loads(out_buf.getvalue().decode("utf-8"))
    assert logged["ok"] is True
    assert TITLE in json.dumps(logged["entries"], ensure_ascii=False)


def test_status_round_trips_a_non_cp1252_home(tmp_path, monkeypatch):
    home = tmp_path / "界面（home）"
    monkeypatch.setenv("INTERFACE_HOME", str(home))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    from iface.cli import main

    out_buf = _cp1252_pipe(monkeypatch)
    assert main(["status"]) == 0
    sys.stdout.flush()
    status = json.loads(out_buf.getvalue().decode("utf-8"))
    assert Path(status["home"]).name == "界面（home）"


def test_stdin_utf8_is_readable_from_a_cp1252_pipe(monkeypatch):
    from iface.stdio import configure_stdio

    raw = io.BytesIO(TITLE.encode("utf-8"))
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(raw, encoding="cp1252", errors="strict"))
    configure_stdio()
    assert sys.stdin.read() == TITLE


def test_frozen_boot_hook_reconfigures_stdio_and_is_packaged(monkeypatch):
    buf = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(buf, encoding="cp1252", errors="strict"))
    monkeypatch.setattr(sys, "stderr", io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict"))
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict"))
    hook = (ROOT / "hooks" / "rth_boot.py").read_text(encoding="utf-8")
    assert "configure_stdio" in hook and "set_process_dpi_aware" in hook
    spec = (ROOT / "interface.spec").read_text(encoding="utf-8")
    assert "rth_boot.py" in spec
    exec(compile(hook, str(ROOT / "hooks" / "rth_boot.py"), "exec"), {"__name__": "rth_boot"})
    assert sys.stdout.encoding.lower().replace("-", "") == "utf8"
    sys.stdout.write(TITLE + "\n")
    sys.stdout.flush()
    assert TITLE.encode("utf-8") in buf.getvalue()
