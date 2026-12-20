# -*- mode: python ; coding: utf-8 -*-
# Interface: two executables in one folder, sharing one Python bundle.
#   Interface.exe      windowed: the live log, Pause, KILL, approve-each
#   interface-cli.exe  console:  one action per call, JSON on stdout (what Grok Bot runs)
from pathlib import Path

block_cipher = None
try:
    root = Path(SPECPATH).resolve()
except NameError:
    root = Path(".").resolve()

# Whisper is optional. Bundle it when the build venv has it; otherwise the
# frozen app still starts and falls back to System.Speech / site-packages.
_optional_hidden = []
_exclude_numpy = True
for _name in ("faster_whisper", "sounddevice", "numpy", "ctranslate2", "av", "pyaudio"):
    try:
        __import__(_name)
        _optional_hidden.append(_name)
        if _name == "numpy":
            _exclude_numpy = False
    except Exception:
        pass

# faster-whisper VAD loads silero_vad_v6.onnx from faster_whisper/assets/.
# collect_data_files is a no-op when the package is missing.
_datas = [
    ("assets/interface.ico", "assets"),
    ("assets/interface.png", "assets"),
]
if "faster_whisper" in _optional_hidden:
    try:
        from PyInstaller.utils.hooks import collect_data_files

        _datas += collect_data_files("faster_whisper")
    except Exception:
        pass
icon_ico = str(root / "assets" / "interface.ico") if (root / "assets" / "interface.ico").is_file() else None
version = str(root / "interface_version_info.txt") if (root / "interface_version_info.txt").is_file() else None

a = Analysis(
    ["interface_app.py"],
    pathex=[str(root)],
    binaries=[],
    datas=_datas,
    hiddenimports=[
        "PySide6.QtCore",
        "PySide6.QtGui",
        "PySide6.QtWidgets",
        "iface",
        "iface.state",
        "iface.actions",
        "iface.cli",
        "iface.gui",
        "iface.identity",
        "iface.account",
        "iface.paths",
        "iface.media",
        "iface.hands",
        "iface.bridge_client",
        "iface.approvals",
        "iface.hello",
        "iface.prefs",
        "iface.usage",
        "iface.stdio",
        "iface.dpi",
        "iface.wait",
        "iface.hud",
        "iface.overlay",
        "iface.annotate",
        "iface.hooks",
        "iface.hotkey",
        "iface.batch",
        "iface.confirm",
        "iface.speed",
        "iface.voice",
        "iface.cursor",
        "iface.settings",
        "iface.direct_agent",
        *_optional_hidden,
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[str(root / "hooks" / "rth_boot.py")],
    excludes=[
        "tkinter", "matplotlib", "PIL",
        # Qt modules Interface never uses; PyInstaller's PySide6 hooks would
        # otherwise follow them if the full PySide6 wheel is installed.
        "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore", "PySide6.QtMultimedia",
        "PySide6.QtPdf", "PySide6.QtSql", "PySide6.QtSvg", "PySide6.QtCharts",
    ] + (["numpy"] if _exclude_numpy else []),
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

gui = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Interface",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=icon_ico,
    version=version,
)

cli = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="interface-cli",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    icon=icon_ico,
    version=version,
)

coll = COLLECT(
    gui,
    cli,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name="Interface",
)
