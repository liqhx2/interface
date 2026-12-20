"""Whisper fallback, push-to-talk, and Direct API routing. No mic or API key."""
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
    monkeypatch.delenv("INTERFACE_DIRECT_API_KEY", raising=False)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    from iface import state

    state.Control().save()
    yield tmp_path


def window_open():
    from iface import state

    state.Heartbeat(pid=os.getpid(), ts=time.time(), hwnd=4242).save()


# --- voice backend selection -------------------------------------------------


def test_select_backend_prefers_whisper_then_speech():
    from iface.voice import select_backend

    assert select_backend(whisper=lambda: True, speech=lambda: True) == "whisper"
    assert select_backend(whisper=lambda: False, speech=lambda: True) == "speech"
    assert select_backend(whisper=lambda: False, speech=lambda: False) == "none"


def test_dictate_uses_injected_runner_and_whisper_path():
    from iface.voice import VoiceError, dictate, start_recording, stop_recording_and_transcribe

    class FakeCapture:
        def start(self, on_chunk):
            on_chunk(b"\x00\x10" * 1600)

        def stop(self):
            return None

    assert dictate(runner=lambda _s: "open notepad") == "open notepad"
    start_recording(capture=FakeCapture())
    text = stop_recording_and_transcribe(transcriber=lambda pcm: "hello whisper" if pcm else "")
    assert text == "hello whisper"
    heard = dictate(
        0.01,
        backend="whisper",
        capture=FakeCapture(),
        transcriber=lambda _pcm: "click save",
    )
    assert heard == "click save"
    with pytest.raises(VoiceError):
        dictate(
            0.01,
            backend="whisper",
            capture=FakeCapture(),
            transcriber=lambda _pcm: "",
        )


def test_dictate_falls_back_when_whisper_missing(monkeypatch):
    from iface import voice

    monkeypatch.setattr(voice, "select_backend", lambda **_k: "speech")
    monkeypatch.setattr(voice, "_speech_dictate", lambda seconds: f"speech:{seconds}")
    assert voice.dictate(3) == "speech:3"
    if sys.platform != "win32":
        monkeypatch.setattr(voice, "select_backend", lambda **_k: "none")
        with pytest.raises(voice.VoiceError, match="Windows"):
            voice.dictate()


def test_spec_collects_faster_whisper_vad_assets():
    spec = (ROOT / "interface.spec").read_text(encoding="utf-8")
    assert "collect_data_files" in spec
    assert 'collect_data_files("faster_whisper")' in spec
    assert "vad_filter=True" in (ROOT / "iface" / "voice.py").read_text(encoding="utf-8")
    try:
        import faster_whisper
    except Exception:
        return
    assets = Path(faster_whisper.__file__).resolve().parent / "assets"
    assert (assets / "silero_vad_v6.onnx").is_file()


def test_whisper_model_names():
    from iface.voice import normalize_model

    assert normalize_model("tiny") == "tiny.en"
    assert normalize_model("small.en") == "small.en"
    assert normalize_model("nope") == "base.en"


# --- push-to-talk state machine ---------------------------------------------


def test_ptt_right_alt_press_hold_release():
    from iface.hooks import PushToTalkDetector

    det = PushToTalkDetector("right-alt")
    assert det.on_key(0xA5, True) == "start"
    assert det.listening is True
    assert det.on_key(0xA5, True) is None  # key repeat
    assert det.on_key(0x41, True) is None  # typing stays live
    assert det.on_key(0xA5, False) == "stop"
    assert det.listening is False
    assert det.swallows(0xA5) is False


def test_ptt_chord_requires_modifiers_and_swallows_space():
    from iface.hooks import PushToTalkDetector, VK_CONTROL, VK_MENU

    det = PushToTalkDetector("ctrl+alt+space")
    assert det.on_key(0x20, True) is None
    det.on_key(VK_CONTROL, True)
    det.on_key(VK_MENU, True)
    assert det.on_key(0x20, True) == "start"
    assert det.swallows(0x20) is True
    assert det.on_key(0x20, False) == "stop"


def test_ptt_escape_cancels_without_blocking_double_esc():
    from iface.hooks import DoubleEscDetector, PushToTalkDetector, VK_ESCAPE

    det = PushToTalkDetector("right-alt")
    esc = DoubleEscDetector(window_s=0.5)
    assert det.on_key(0xA5, True) == "start"
    assert det.on_key(VK_ESCAPE, True) == "cancel"
    assert det.listening is False
    assert esc.on_esc(1.0, True) is False
    assert esc.on_esc(1.05, False) is False
    assert esc.on_esc(1.3, True) is True


def test_ptt_ignores_injected_keys():
    from iface.hooks import PushToTalkDetector

    det = PushToTalkDetector("right-ctrl")
    assert det.on_key(0xA3, True, injected=True) is None
    assert det.listening is False


def test_parse_ptt_hotkey_defaults_and_chords():
    from iface.hotkey import parse_ptt_hotkey

    assert parse_ptt_hotkey("right-alt") == (0, 0xA5, "right-alt")
    mods, vk, label = parse_ptt_hotkey("ctrl+alt+space")
    assert vk == 0x20 and label == "ctrl+alt+space" and mods


# --- settings, DPAPI fallback, routing --------------------------------------


def test_settings_round_trip_and_default_bridge():
    from iface.settings import load_settings, public_settings, save_settings

    loaded = load_settings()
    assert loaded["routing"] == "bridge"
    assert loaded["ptt_hotkey"] == "right-alt"
    saved = save_settings(routing="direct", whisper_model="tiny.en", ptt_hotkey="right-ctrl")
    assert saved["routing"] == "direct"
    assert saved["whisper_model"] == "tiny.en"
    assert saved["ptt_hotkey"] == "right-ctrl"
    pub = public_settings()
    assert "key" not in pub
    assert "api_key" not in pub


def test_api_key_env_fallback_and_redact(monkeypatch):
    from iface.settings import api_key_source, load_api_key, redact, save_api_key

    monkeypatch.setenv("XAI_API_KEY", "secret-test-key")
    assert load_api_key() == "secret-test-key"
    assert api_key_source() == "env"
    assert "secret-test-key" not in redact("failed secret-test-key boom")
    if sys.platform != "win32":
        assert save_api_key("another-secret") is False
        blob = Path(os.environ["INTERFACE_HOME"]) / "direct_api.dpapi"
        assert not blob.exists() or b"another-secret" not in blob.read_bytes()


def test_route_prompt_bridge_writes_mailbox_direct_does_not():
    from iface.bridge_client import pending
    from iface.direct_agent import route_prompt
    from iface.settings import save_settings

    window_open()
    mode, rid = route_prompt("open notepad", routing="bridge")
    assert mode == "bridge" and rid
    assert pending() and pending()[0]["messages"][0]["content"] == "open notepad"
    save_settings(routing="direct")
    mode, rid = route_prompt("open calculator")
    assert mode == "direct" and rid == ""
    assert all("open calculator" not in json.dumps(item) for item in pending())


# --- Direct API tool loop ----------------------------------------------------


def test_direct_agent_tool_loop_and_final_reply():
    from iface.direct_agent import run_prompt

    calls = []

    def http(url, payload=None, api_key="", timeout=60, method=None):
        calls.append({"url": url, "payload": payload, "api_key": api_key})
        messages = (payload or {}).get("messages") or []
        if any(m.get("role") == "tool" for m in messages):
            return {"choices": [{"message": {"role": "assistant", "content": "Opened Notepad."}}]}
        return {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "call1",
                                "type": "function",
                                "function": {"name": "focus_window", "arguments": "{\"title\": \"Notepad\"}"},
                            }
                        ],
                    }
                }
            ]
        }

    executed = []

    def execute(name, arguments=None, should_cancel=None):
        executed.append((name, dict(arguments or {})))
        return {"ok": True, "focused": (arguments or {}).get("title")}

    window_open()
    reply = run_prompt(
        "focus notepad",
        http=http,
        execute=execute,
        capture_screenshot=lambda: {"path": ""},
        config={
            "direct_base_url": "https://api.x.ai/v1",
            "direct_model": "grok-4-fast-non-reasoning",
            "direct_screenshot": False,
        },
        api_key="secret-test-key",
    )
    assert reply == "Opened Notepad."
    assert executed == [("focus_window", {"title": "Notepad"})]
    assert calls and calls[0]["url"].endswith("/chat/completions")
    dumped = json.dumps(calls)
    assert "secret-test-key" not in dumped or calls[0]["api_key"] == "secret-test-key"
    # The key may be passed to the HTTP helper, but never inside the JSON body.
    assert "secret-test-key" not in json.dumps([c["payload"] for c in calls])


def test_direct_agent_stops_on_pause_or_kill():
    from iface.direct_agent import DirectError, run_prompt

    def http(url, payload=None, api_key="", timeout=60, method=None):
        return {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "call1",
                                "function": {"name": "click", "arguments": "{\"x\": 1, \"y\": 2}"},
                            }
                        ],
                    }
                }
            ]
        }

    seen = {"n": 0}

    def execute(name, arguments=None, should_cancel=None):
        seen["n"] += 1
        return {"ok": True}

    window_open()
    with pytest.raises(DirectError, match="interrupted"):
        run_prompt(
            "click it",
            http=http,
            execute=execute,
            should_cancel=lambda: True,
            config={"direct_screenshot": False, "direct_base_url": "http://localhost:11434/v1", "direct_model": "llama"},
            api_key="",
        )
    assert seen["n"] == 0


def test_direct_connection_uses_models_then_chat():
    from iface.direct_agent import DirectError, test_connection

    def models_ok(url, payload=None, api_key="", timeout=60, method=None):
        assert url.endswith("/models")
        return {"data": [{"id": "grok"}]}

    assert "connected" in test_connection(base_url="https://api.x.ai/v1", http=models_ok, api_key="k")

    def models_fail(url, payload=None, api_key="", timeout=60, method=None):
        if url.endswith("/models"):
            raise DirectError("no models")
        return {"choices": [{"message": {"content": "pong"}}]}

    assert test_connection(base_url="http://localhost:11434/v1", model="llama", http=models_fail, api_key="") == "connected"


def test_window_settings_and_direct_routing(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from iface.bridge_client import pending
    from iface.gui import InterfaceWindow
    from iface.settings import save_settings

    app = QApplication.instance() or QApplication([])
    win = InterfaceWindow()
    win.show()
    app.processEvents()
    assert win.routing == "bridge"
    win.prompt_edit.setText("bridge please")
    win.submit_prompt()
    assert pending() and "bridge please" in pending()[0]["messages"][0]["content"]

    save_settings(routing="direct")
    win.set_routing("direct")
    started = []

    def fake_direct(text):
        started.append(text)
        win.prompt_reply = "direct ran"

    win._start_direct = fake_direct
    win.prompt_edit.setText("direct please")
    win.submit_prompt()
    assert started == ["direct please"]
    assert not any("direct please" in json.dumps(item) for item in pending())
    win.show_compact_hud()
    assert win.hud.mode_btn.text() == "Direct"
    win.close()
    app.processEvents()
