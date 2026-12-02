"""App and user-data paths. Works from source and from the frozen EXE.

User data lives in one folder, ``%LOCALAPPDATA%\\Interface`` (the
``INTERFACE_HOME`` environment variable overrides it). The folder is resolved
and kept private by ``iface.state.home``; this module only asks it.
"""
from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_dir() -> Path:
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def bundle_dir() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return app_dir()


def user_data() -> Path:
    """The Interface data folder, ``%LOCALAPPDATA%\\Interface``."""
    from . import state

    return state.home()


def asset(*parts: str) -> Path | None:
    bases = [bundle_dir(), app_dir(), bundle_dir() / "_internal"]
    if is_frozen():
        bases.append(Path(sys.executable).resolve().parent / "_internal")
    for base in bases:
        cand = base.joinpath(*parts)
        if cand.is_file():
            return cand
        cand = base / "assets" / Path(*parts).name
        if cand.is_file():
            return cand
    return None
