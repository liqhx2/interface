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
icon_ico = str(root / "assets" / "interface.ico") if (root / "assets" / "interface.ico").is_file() else None
version = str(root / "interface_version_info.txt") if (root / "interface_version_info.txt").is_file() else None

a = Analysis(
    ["interface_app.py"],
    pathex=[str(root)],
    binaries=[],
    datas=[
        ("assets/interface.ico", "assets"),
        ("assets/interface.png", "assets"),
    ],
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
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[str(root / "hooks" / "rth_boot.py")],
    excludes=[
        "tkinter", "matplotlib", "numpy", "PIL",
        # Qt modules Interface never uses; PyInstaller's PySide6 hooks would
        # otherwise follow them if the full PySide6 wheel is installed.
        "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore", "PySide6.QtMultimedia",
        "PySide6.QtPdf", "PySide6.QtSql", "PySide6.QtSvg", "PySide6.QtCharts",
    ],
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
