"""UTF-8 stdio for the CLI and the window process.

A Windows pipe uses the ANSI code page (cp1252 on a US locale). The frozen
PyInstaller build sets that encoding itself and ignores PYTHONIOENCODING, so
``print`` raises UnicodeEncodeError on a window title such as U+FF08. The
action has already run by then. Reconfigure the streams in-process, and if a
stream still cannot take UTF-8, write UTF-8 bytes or ASCII ``\\u`` escapes so
the JSON stays valid and the process does not crash.
"""
from __future__ import annotations

import io
import json
import sys
from typing import Any

_UTF8_NAMES = frozenset({"utf8", "utf8sig", "cp65001", "u8"})


def _is_utf8(stream: Any) -> bool:
    encoding = getattr(stream, "encoding", None)
    if not isinstance(encoding, str) or not encoding:
        return False
    return encoding.lower().replace("-", "").replace("_", "") in _UTF8_NAMES


def configure_stream(stream: Any) -> None:
    """Ask one stream to speak UTF-8. Missing or fixed streams are left alone."""
    if stream is None:
        return
    reconfigure = getattr(stream, "reconfigure", None)
    if not callable(reconfigure):
        return
    try:
        reconfigure(encoding="utf-8", errors="backslashreplace")
    except (AttributeError, OSError, ValueError, io.UnsupportedOperation):
        return


def configure_stdio() -> None:
    """Reconfigure stdin, stdout, and stderr. Safe to call more than once."""
    for name in ("stdin", "stdout", "stderr"):
        configure_stream(getattr(sys, name, None))


def emit_json(obj: dict) -> None:
    """Write one JSON object and a newline to stdout.

    Preferred form is UTF-8 with the real characters. A stream that cannot be
    reconfigured still receives UTF-8 bytes when it has a buffer. The last
    resort is ASCII-only JSON (``ensure_ascii``), which ``json.loads`` turns
    back into the original text.
    """
    stream = sys.stdout
    if stream is None:
        return
    configure_stream(stream)
    line = json.dumps(obj, ensure_ascii=False) + "\n"
    if _is_utf8(stream):
        try:
            stream.write(line)
            stream.flush()
            return
        except UnicodeEncodeError:
            pass
    buffer = getattr(stream, "buffer", None)
    if buffer is not None:
        try:
            try:
                stream.flush()
            except UnicodeEncodeError:
                pass
            buffer.write(line.encode("utf-8", errors="backslashreplace"))
            buffer.flush()
            return
        except (AttributeError, TypeError, io.UnsupportedOperation):
            pass
    try:
        stream.write(line)
        stream.flush()
        return
    except UnicodeEncodeError:
        pass
    ascii_line = json.dumps(obj, ensure_ascii=True) + "\n"
    stream.write(ascii_line)
    stream.flush()
