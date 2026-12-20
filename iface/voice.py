"""Windows-native dictation for the HUD prompt bar.

Uses System.Speech when it is installed. No cloud API and no network.
If the speech runtime or a microphone is missing, callers get a clear
fallback error and the user can still type.
"""
from __future__ import annotations

import sys
from typing import Callable


class VoiceError(RuntimeError):
    pass


def available() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import comtypes  # noqa: F401
    except Exception:
        pass
    try:
        import subprocess

        probe = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Add-Type -AssemblyName System.Speech; "
                "[System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers().Count",
            ],
            capture_output=True,
            text=True,
            timeout=8,
        )
        return probe.returncode == 0 and probe.stdout.strip() not in {"", "0"}
    except Exception:
        return False


def dictate(seconds: float = 6.0, *, runner: Callable[[float], str] | None = None) -> str:
    """Listen for one utterance. ``runner`` is injectable for tests."""
    if runner is not None:
        text = str(runner(seconds) or "").strip()
        if not text:
            raise VoiceError("no speech was recognized")
        return text
    if sys.platform != "win32":
        raise VoiceError("voice input needs Windows speech recognition")
    import subprocess

    timeout = max(2.0, min(20.0, float(seconds)))
    script = f"""
Add-Type -AssemblyName System.Speech
$engine = New-Object System.Speech.Recognition.SpeechRecognitionEngine
$engine.SetInputToDefaultAudioDevice()
$engine.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
$result = $engine.Recognize([TimeSpan]::FromSeconds({timeout}))
if ($result -ne $null) {{ $result.Text }}
"""
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True,
            text=True,
            timeout=timeout + 6,
        )
    except Exception as exc:
        raise VoiceError(f"speech recognition failed: {exc}") from None
    text = (proc.stdout or "").strip()
    if proc.returncode != 0 and not text:
        err = (proc.stderr or "").strip() or "no microphone or speech runtime"
        raise VoiceError(err)
    if not text:
        raise VoiceError("no speech was recognized")
    return text
