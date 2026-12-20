"""Local speech-to-text for the HUD prompt bar and push-to-talk.

Preferred backend is ``faster-whisper`` on CPU (``int8``, default ``base.en``).
Microphone frames come from ``sounddevice``, then ``pyaudio``, then a Windows
``winmm`` ``waveIn`` fallback so missing optional packages never crash the app.
If Whisper or audio capture is unavailable, click-to-dictate falls back to
Windows ``System.Speech``. No cloud speech API is used.
"""
from __future__ import annotations

import array
import io
import sys
import threading
import time
import wave
from typing import Callable

WHISPER_MODELS = ("tiny.en", "base.en", "small.en")
DEFAULT_WHISPER_MODEL = "base.en"
SAMPLE_RATE = 16000
CHANNELS = 1
SAMPLE_WIDTH = 2  # 16-bit PCM

_lock = threading.RLock()
_model = None
_model_name = ""
_capture = None
_recording = False
_frames: list[bytes] = []
_level = 0.0
_started_at = 0.0
_capture_thread: threading.Thread | None = None
_stop_capture = threading.Event()


class VoiceError(RuntimeError):
    pass


def normalize_model(name: str | None) -> str:
    text = str(name or DEFAULT_WHISPER_MODEL).strip().lower()
    if text in WHISPER_MODELS:
        return text
    if text in {"tiny", "base", "small"}:
        return f"{text}.en"
    return DEFAULT_WHISPER_MODEL


def whisper_importable() -> bool:
    try:
        import faster_whisper  # noqa: F401

        return True
    except Exception:
        return False


def numpy_available() -> bool:
    try:
        import numpy  # noqa: F401

        return True
    except Exception:
        return False


def audio_backend() -> str:
    """Name of the first usable capture backend, or ''."""
    try:
        import sounddevice  # noqa: F401

        return "sounddevice"
    except Exception:
        pass
    try:
        import pyaudio  # noqa: F401

        return "pyaudio"
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.winmm.waveInGetNumDevs()
            return "winmm"
        except Exception:
            return ""
    return ""


def whisper_ready() -> bool:
    return whisper_importable() and bool(audio_backend())


def speech_available() -> bool:
    if sys.platform != "win32":
        return False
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


def select_backend(
    *,
    whisper: Callable[[], bool] | None = None,
    speech: Callable[[], bool] | None = None,
) -> str:
    """``whisper`` when local STT can run, else ``speech``, else ``none``."""
    whisper_ok = whisper_ready if whisper is None else whisper
    speech_ok = speech_available if speech is None else speech
    try:
        if whisper_ok():
            return "whisper"
    except Exception:
        pass
    try:
        if speech_ok():
            return "speech"
    except Exception:
        pass
    return "none"


def available() -> bool:
    return select_backend() != "none"


def recording() -> bool:
    return bool(_recording)


def audio_level() -> float:
    return float(_level)


def recording_seconds() -> float:
    if not _recording or not _started_at:
        return 0.0
    return max(0.0, time.monotonic() - _started_at)


def _pcm_level(chunk: bytes) -> float:
    if not chunk:
        return 0.0
    samples = array.array("h")
    try:
        samples.frombytes(chunk[: len(chunk) - (len(chunk) % 2)])
    except Exception:
        return 0.0
    if not samples:
        return 0.0
    peak = max(abs(int(v)) for v in samples)
    return min(1.0, peak / 32768.0)


def pcm_to_wav(pcm: bytes, *, rate: int = SAMPLE_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as fh:
        fh.setnchannels(CHANNELS)
        fh.setsampwidth(SAMPLE_WIDTH)
        fh.setframerate(int(rate))
        fh.writeframes(pcm or b"")
    return buf.getvalue()


class _SoundDeviceCapture:
    name = "sounddevice"

    def __init__(self) -> None:
        self._stream = None

    def start(self, on_chunk: Callable[[bytes], None]) -> None:
        import sounddevice as sd

        def callback(indata, frames, time_info, status):  # noqa: ARG001
            try:
                on_chunk(bytes(indata))
            except Exception:
                pass

        self._stream = sd.RawInputStream(
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            dtype="int16",
            callback=callback,
        )
        self._stream.start()

    def stop(self) -> None:
        stream = self._stream
        self._stream = None
        if stream is None:
            return
        try:
            stream.stop()
        except Exception:
            pass
        try:
            stream.close()
        except Exception:
            pass


class _PyAudioCapture:
    name = "pyaudio"

    def __init__(self) -> None:
        self._pa = None
        self._stream = None
        self._thread = None
        self._stop = threading.Event()

    def start(self, on_chunk: Callable[[bytes], None]) -> None:
        import pyaudio

        self._pa = pyaudio.PyAudio()
        self._stream = self._pa.open(
            format=pyaudio.paInt16,
            channels=CHANNELS,
            rate=SAMPLE_RATE,
            input=True,
            frames_per_buffer=1024,
        )
        self._stop.clear()

        def loop() -> None:
            while not self._stop.is_set():
                try:
                    data = self._stream.read(1024, exception_on_overflow=False)
                except Exception:
                    break
                if data:
                    on_chunk(data)

        self._thread = threading.Thread(target=loop, name="interface-pyaudio", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                stream.stop_stream()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        if self._pa is not None:
            try:
                self._pa.terminate()
            except Exception:
                pass
            self._pa = None


class _WinmmCapture:
    """waveIn capture so Whisper still works without sounddevice or pyaudio."""

    name = "winmm"

    def __init__(self) -> None:
        self._handle = None
        self._headers = []
        self._buffers = []
        self._thread = None
        self._stop = threading.Event()

    def start(self, on_chunk: Callable[[bytes], None]) -> None:
        if sys.platform != "win32":
            raise VoiceError("winmm capture needs Windows")
        import ctypes
        from ctypes import wintypes

        winmm = ctypes.windll.winmm

        class WAVEFORMATEX(ctypes.Structure):
            _fields_ = [
                ("wFormatTag", wintypes.WORD),
                ("nChannels", wintypes.WORD),
                ("nSamplesPerSec", wintypes.DWORD),
                ("nAvgBytesPerSec", wintypes.DWORD),
                ("nBlockAlign", wintypes.WORD),
                ("wBitsPerSample", wintypes.WORD),
                ("cbSize", wintypes.WORD),
            ]

        class WAVEHDR(ctypes.Structure):
            _fields_ = [
                ("lpData", ctypes.c_void_p),
                ("dwBufferLength", wintypes.DWORD),
                ("dwBytesRecorded", wintypes.DWORD),
                ("dwUser", ctypes.c_size_t),
                ("dwFlags", wintypes.DWORD),
                ("dwLoops", wintypes.DWORD),
                ("lpNext", ctypes.c_void_p),
                ("reserved", ctypes.c_size_t),
            ]

        fmt = WAVEFORMATEX(
            1,
            CHANNELS,
            SAMPLE_RATE,
            SAMPLE_RATE * CHANNELS * SAMPLE_WIDTH,
            CHANNELS * SAMPLE_WIDTH,
            SAMPLE_WIDTH * 8,
            0,
        )
        handle = wintypes.HANDLE()
        WAVE_MAPPER = 0xFFFFFFFF
        CALLBACK_NULL = 0
        err = winmm.waveInOpen(ctypes.byref(handle), WAVE_MAPPER, ctypes.byref(fmt), 0, 0, CALLBACK_NULL)
        if err:
            raise VoiceError(f"waveInOpen failed ({err})")
        self._handle = handle
        buf_bytes = SAMPLE_RATE * SAMPLE_WIDTH // 10  # 100 ms
        WHDR_DONE = 0x00000001
        for _ in range(4):
            buf = ctypes.create_string_buffer(buf_bytes)
            hdr = WAVEHDR()
            hdr.lpData = ctypes.cast(buf, ctypes.c_void_p)
            hdr.dwBufferLength = buf_bytes
            hdr.dwFlags = 0
            self._buffers.append(buf)
            self._headers.append(hdr)
            winmm.waveInPrepareHeader(handle, ctypes.byref(hdr), ctypes.sizeof(hdr))
            winmm.waveInAddBuffer(handle, ctypes.byref(hdr), ctypes.sizeof(hdr))
        winmm.waveInStart(handle)
        self._stop.clear()

        def loop() -> None:
            while not self._stop.is_set():
                progressed = False
                for hdr in self._headers:
                    if int(hdr.dwFlags) & WHDR_DONE:
                        recorded = int(hdr.dwBytesRecorded)
                        if recorded:
                            raw = ctypes.string_at(hdr.lpData, recorded)
                            on_chunk(raw)
                        hdr.dwBytesRecorded = 0
                        hdr.dwFlags = int(hdr.dwFlags) & ~WHDR_DONE
                        winmm.waveInAddBuffer(handle, ctypes.byref(hdr), ctypes.sizeof(hdr))
                        progressed = True
                if not progressed:
                    time.sleep(0.01)

        self._thread = threading.Thread(target=loop, name="interface-winmm", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        handle = self._handle
        self._handle = None
        if handle is None or sys.platform != "win32":
            self._headers = []
            self._buffers = []
            return
        import ctypes

        winmm = ctypes.windll.winmm
        try:
            winmm.waveInStop(handle)
        except Exception:
            pass
        try:
            winmm.waveInReset(handle)
        except Exception:
            pass
        for hdr in self._headers:
            try:
                winmm.waveInUnprepareHeader(handle, ctypes.byref(hdr), ctypes.sizeof(hdr))
            except Exception:
                pass
        try:
            winmm.waveInClose(handle)
        except Exception:
            pass
        self._headers = []
        self._buffers = []


def open_capture():
    backend = audio_backend()
    if backend == "sounddevice":
        return _SoundDeviceCapture()
    if backend == "pyaudio":
        return _PyAudioCapture()
    if backend == "winmm":
        return _WinmmCapture()
    raise VoiceError("no microphone capture backend is available")


def _on_chunk(chunk: bytes) -> None:
    global _level
    if not chunk:
        return
    with _lock:
        if _recording:
            _frames.append(bytes(chunk))
            _level = _pcm_level(chunk)


def start_recording(*, capture=None) -> None:
    """Begin capturing microphone frames. Safe to call from the Qt thread."""
    global _capture, _recording, _frames, _level, _started_at
    with _lock:
        if _recording:
            return
        device = capture if capture is not None else open_capture()
        _frames = []
        _level = 0.0
        _started_at = time.monotonic()
        _recording = True
        _capture = device
    try:
        device.start(_on_chunk)
    except Exception as exc:
        with _lock:
            _recording = False
            _capture = None
        raise VoiceError(f"could not start the microphone: {exc}") from None


def stop_recording() -> bytes:
    """Stop capture and return concatenated PCM. Does not transcribe."""
    global _capture, _recording, _level
    with _lock:
        device = _capture
        _capture = None
        pcm = b"".join(_frames)
        _frames.clear()
        _recording = False
        _level = 0.0
    if device is not None:
        try:
            device.stop()
        except Exception:
            pass
    return pcm


def cancel_recording() -> None:
    try:
        stop_recording()
    except Exception:
        pass


def _load_whisper(model_name: str):
    global _model, _model_name
    name = normalize_model(model_name)
    with _lock:
        if _model is not None and _model_name == name:
            return _model
        try:
            from faster_whisper import WhisperModel
        except Exception as exc:
            raise VoiceError(f"faster-whisper is not installed: {exc}") from None
        _model = WhisperModel(name, device="cpu", compute_type="int8")
        _model_name = name
        return _model


def transcribe_pcm(
    pcm: bytes,
    *,
    model: str | None = None,
    transcriber: Callable[[bytes], str] | None = None,
) -> str:
    """Turn 16-bit 16 kHz mono PCM into text. ``transcriber`` is injectable."""
    if transcriber is not None:
        text = str(transcriber(pcm) or "").strip()
        if not text:
            raise VoiceError("no speech was recognized")
        return text
    if not pcm or len(pcm) < SAMPLE_RATE * SAMPLE_WIDTH // 10:
        raise VoiceError("no speech was recognized")
    engine = _load_whisper(model or _configured_model())
    audio = None
    if numpy_available():
        import numpy as np

        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    else:
        audio = io.BytesIO(pcm_to_wav(pcm))
    try:
        segments, _info = engine.transcribe(audio, language="en", vad_filter=True)
        text = " ".join(str(seg.text or "").strip() for seg in segments).strip()
    except Exception as exc:
        raise VoiceError(f"whisper transcription failed: {exc}") from None
    if not text:
        raise VoiceError("no speech was recognized")
    return text


def _configured_model() -> str:
    try:
        from .settings import load_settings

        return normalize_model(load_settings().get("whisper_model"))
    except Exception:
        return DEFAULT_WHISPER_MODEL


def stop_recording_and_transcribe(
    *,
    transcriber: Callable[[bytes], str] | None = None,
    model: str | None = None,
) -> str:
    """Stop capture and transcribe on the caller thread (use a worker from Qt)."""
    pcm = stop_recording()
    return transcribe_pcm(pcm, model=model, transcriber=transcriber)


def _speech_dictate(seconds: float) -> str:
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


def dictate(
    seconds: float = 6.0,
    *,
    runner: Callable[[float], str] | None = None,
    backend: str | None = None,
    capture=None,
    transcriber: Callable[[bytes], str] | None = None,
) -> str:
    """Listen for one utterance. ``runner`` is injectable for tests.

    Click-to-dictate prefers Whisper when it can run, then System.Speech.
    """
    if runner is not None:
        text = str(runner(seconds) or "").strip()
        if not text:
            raise VoiceError("no speech was recognized")
        return text
    chosen = backend or select_backend()
    if chosen == "whisper":
        timeout = max(1.0, min(20.0, float(seconds)))
        try:
            start_recording(capture=capture)
            time.sleep(timeout)
            return stop_recording_and_transcribe(transcriber=transcriber)
        except Exception:
            cancel_recording()
            if backend == "whisper":
                raise
            try:
                return _speech_dictate(seconds)
            except VoiceError:
                raise
            except Exception:
                raise VoiceError("voice input needs Windows speech recognition") from None
    if chosen == "speech" or sys.platform == "win32":
        return _speech_dictate(seconds)
    raise VoiceError("voice input needs Windows speech recognition")
