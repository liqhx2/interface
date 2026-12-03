"""Plan-usage CLI, persistence, staleness, and window-bar states."""
from __future__ import annotations

import json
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

    state.Control(approve_each=False).save()
    yield tmp_path / "iface"


def run_cli(argv, capsys):
    from iface.cli import main

    code = main(argv)
    out = capsys.readouterr().out.strip().splitlines()
    return code, json.loads(out[-1]) if out else {}


# --- parsing / validation ----------------------------------------------------


def test_parse_percent_accepts_edges_and_rejects_junk():
    from iface.usage import UsageError, parse_percent

    assert parse_percent("0") == 0.0
    assert parse_percent("100") == 100.0
    assert parse_percent(" 42 ") == 42.0
    assert parse_percent(42) == 42.0
    assert parse_percent("12.5") == 12.5
    for bad in ("", "  ", "nan", "inf", "-1", "101", "42%", "nope", True, False, None, "0x10", "+inf"):
        with pytest.raises(UsageError, match="0 to 100"):
            parse_percent(bad)


def test_parse_resets_accepts_iso8601_and_rejects_junk():
    from iface.usage import UsageError, parse_resets

    assert parse_resets("") is None
    assert parse_resets(None) is None
    assert parse_resets("  ") is None
    assert parse_resets("2026-12-07T09:00:00-05:00") == "2026-12-07T09:00:00-05:00"
    assert parse_resets("2026-12-07T14:00:00Z") == "2026-12-07T14:00:00Z"
    assert parse_resets("2026-12-07") == "2026-12-07"
    for bad in ("Monday", "2026/12/07", "not-a-date", 123, "2026-13-01"):
        with pytest.raises(UsageError, match="ISO 8601"):
            parse_resets(bad)


def test_parse_label_default_and_limits():
    from iface.usage import DEFAULT_LABEL, MAX_LABEL, UsageError, parse_label

    assert parse_label(None) == DEFAULT_LABEL
    assert parse_label("") == DEFAULT_LABEL
    assert parse_label("  Weekly  ") == "Weekly"
    with pytest.raises(UsageError, match="at most"):
        parse_label("x" * (MAX_LABEL + 1))
    with pytest.raises(UsageError, match="plain text"):
        parse_label("line\nbreak")
    with pytest.raises(UsageError, match="plain text"):
        parse_label("tab\there")


# --- persistence and CLI -----------------------------------------------------


def test_usage_set_show_and_clear_round_trip(home, capsys):
    from iface import state
    from iface.usage import load

    code, out = run_cli(
        ["usage", "set", "42", "--resets", "2026-12-07T09:00:00-05:00", "--label", "Grok Bot usage"],
        capsys,
    )
    assert code == 0 and out["ok"] is True
    rec = out["usage"]
    assert rec["percent"] == 42 and rec["stale"] is False
    assert rec["resets"] == "2026-12-07T09:00:00-05:00"
    assert rec["label"] == "Grok Bot usage"
    assert (home / "usage.json").is_file()
    stored = load()
    assert stored is not None and stored["percent"] == 42

    code, shown = run_cli(["usage", "show"], capsys)
    assert code == 0 and shown["usage"]["percent"] == 42

    entries = state.tail_log(5)
    assert any(e["kind"] == "usage" and e["status"] == "set" and "42%" in e["detail"] for e in entries)

    code, cleared = run_cli(["usage", "clear"], capsys)
    assert code == 0 and cleared["cleared"] is True
    assert load() is None
    assert not (home / "usage.json").exists()
    code, shown = run_cli(["usage", "show"], capsys)
    assert code == 0 and shown["usage"] is None
    entries = state.tail_log(5)
    assert any(e["kind"] == "usage" and e["status"] == "cleared" for e in entries)


def test_usage_set_validates_and_fails_closed(home, capsys):
    from iface.usage import load

    for argv in (
        ["usage", "set", "101"],
        ["usage", "set", "-1"],
        ["usage", "set", "nope"],
        ["usage", "set", "42%"],
        ["usage", "set", "nan"],
        ["usage", "set", "42", "--resets", "Monday morning"],
        ["usage", "set", "42", "--label", "x" * 41],
        ["usage", "set", "42", "--label", "bad\nlabel"],
    ):
        code, out = run_cli(argv, capsys)
        assert code == 2, argv
        assert out["ok"] is False and "error" in out
        assert load() is None
        assert not (home / "usage.json").exists()


def test_usage_needs_no_approval_and_no_open_window(capsys):
    """Same class as status/log: works while the Interface window is closed."""
    from iface import state

    assert not state.Heartbeat.load().alive()
    code, out = run_cli(["usage", "set", "10"], capsys)
    assert code == 0 and out["ok"] is True and out["usage"]["percent"] == 10
    code, out = run_cli(["usage", "show"], capsys)
    assert code == 0 and out["usage"]["percent"] == 10


def test_corrupt_or_forged_usage_file_is_ignored(home):
    from iface.usage import load, sanitize

    (home / "usage.json").write_text('{"percent": 200, "updated_at": 1}', encoding="utf-8")
    assert load() is None
    (home / "usage.json").write_text("not-json", encoding="utf-8")
    assert load() is None
    assert sanitize(None) is None
    assert sanitize({"percent": 50}) is None  # missing updated_at
    assert sanitize({"percent": 50, "updated_at": "soon"}) is None
    assert sanitize({"percent": 50, "updated_at": float("nan")}) is None


def test_usage_write_is_atomic(home):
    from iface.usage import build, load, save

    rec = build(7, now=1_700_000_000)
    save(rec)
    raw = json.loads((home / "usage.json").read_text(encoding="utf-8"))
    assert raw["percent"] == 7
    assert load()["percent"] == 7
    leftovers = [p for p in home.iterdir() if p.name.startswith(".usage.json")]
    assert leftovers == []


# --- staleness and presentation ---------------------------------------------


def test_present_formats_local_reset_and_updated_hint():
    from iface.usage import COLOR_AMBER, COLOR_GREEN, COLOR_RED, COLOR_STALE, STALE_AFTER, present

    from iface.usage import format_resets

    now = 1_700_000_000.0
    rec = {
        "percent": 42,
        "updated_at": now - 2 * 3600,
        "label": "Grok Bot usage",
        "resets": "2026-12-07T14:00:00Z",
    }
    view = present(rec, now)
    assert view.percent == 42
    assert view.stale is False
    assert view.color == COLOR_GREEN
    assert view.caption == "Grok Bot usage 42% · " + format_resets("2026-12-07T14:00:00Z")
    assert view.hint == "updated 2h ago"
    # A fixed offset must convert into the local clock.
    assert format_resets("2026-12-07T09:00:00-05:00") == format_resets("2026-12-07T14:00:00Z")

    rec74 = {**rec, "percent": 74}
    rec75 = {**rec, "percent": 75}
    rec89 = {**rec, "percent": 89}
    rec90 = {**rec, "percent": 90}
    assert present(rec74, now).color == COLOR_GREEN
    assert present(rec75, now).color == COLOR_AMBER
    assert present(rec89, now).color == COLOR_AMBER
    assert present(rec90, now).color == COLOR_RED

    stale_rec = {**rec, "updated_at": now - STALE_AFTER}
    stale = present(stale_rec, now)
    assert stale.stale is True
    assert stale.color == COLOR_STALE
    assert stale.text_color == COLOR_STALE
    assert stale.hint.startswith("stale · updated")

    almost = present({**rec, "updated_at": now - STALE_AFTER + 1}, now)
    assert almost.stale is False


def test_format_updated_buckets():
    from iface.usage import format_updated

    now = 1_000_000.0
    assert format_updated(now - 10, now) == "updated just now"
    assert format_updated(now - 60, now) == "updated 1m ago"
    assert format_updated(now - 3 * 60, now) == "updated 3m ago"
    assert format_updated(now - 3600, now) == "updated 1h ago"
    assert format_updated(now - 2 * 3600, now) == "updated 2h ago"
    assert format_updated(now - 48 * 3600, now) == "updated 2d ago"


def test_naive_resets_stay_in_local_clock():
    from iface.usage import format_resets

    # A naive ISO datetime is already local; do not shift it.
    text = format_resets("2026-12-07T09:00:00")
    assert text == "resets Mon 9:00 AM"


# --- window widget states ----------------------------------------------------


def _make_window(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from iface.gui import STYLE, InterfaceWindow

    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(STYLE)
    win = InterfaceWindow()
    win.show()
    app.processEvents()
    return app, win


def test_usage_bar_hidden_until_set_and_after_clear(home, monkeypatch):
    from iface.usage import build, clear, save

    app, win = _make_window(monkeypatch)
    win.refresh_usage()
    assert win.usage_panel.isHidden()

    save(build(42, resets="2026-12-07T09:00:00", now=time.time() - 2 * 3600))
    win.refresh_usage()
    assert not win.usage_panel.isHidden()
    assert win.usage_bar.value() == 42
    assert "Grok Bot usage 42%" in win.usage_caption.text()
    assert "resets Mon 9:00 AM" in win.usage_caption.text()
    assert "updated 2h ago" in win.usage_hint.text()
    assert "stale" not in win.usage_hint.text()

    clear()
    win.refresh_usage()
    assert win.usage_panel.isHidden()
    win.close()
    app.processEvents()


def test_usage_bar_color_thresholds(home, monkeypatch):
    from iface.usage import COLOR_AMBER, COLOR_GREEN, COLOR_RED, COLOR_STALE, STALE_AFTER, build, save

    app, win = _make_window(monkeypatch)
    now = time.time()
    cases = [
        (10, COLOR_GREEN, False),
        (75, COLOR_AMBER, False),
        (90, COLOR_RED, False),
        (42, COLOR_STALE, True),
    ]
    for percent, color, stale in cases:
        updated = now - STALE_AFTER if stale else now
        save(build(percent, now=updated))
        win.refresh_usage(now)
        assert win.usage_bar.value() == percent
        assert color in win.usage_bar.styleSheet()
        if stale:
            assert win.usage_hint.text().startswith("stale")
            assert "stale" in win.usage_hint.text()
        else:
            assert "stale" not in win.usage_hint.text()
    win.close()
    app.processEvents()


def test_usage_bar_stale_after_six_hours(home, monkeypatch):
    from iface.usage import STALE_AFTER, build, save

    app, win = _make_window(monkeypatch)
    now = time.time()
    save(build(42, resets="2026-12-07T09:00:00-05:00", now=now - STALE_AFTER))
    win.refresh_usage(now)
    assert not win.usage_panel.isHidden()
    assert win.usage_bar.value() == 42
    assert "stale" in win.usage_hint.text()
    assert "#8b8c9a" in win.usage_bar.styleSheet()
    win.close()
    app.processEvents()


def test_poll_picks_up_a_new_usage_snapshot(home, monkeypatch):
    from iface.usage import build, save

    app, win = _make_window(monkeypatch)
    assert win.usage_panel.isHidden()
    save(build(88, now=time.time()))
    win.poll()
    assert not win.usage_panel.isHidden()
    assert win.usage_bar.value() == 88
    win.close()
    app.processEvents()
