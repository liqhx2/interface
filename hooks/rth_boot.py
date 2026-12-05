"""PyInstaller runtime hook: UTF-8 pipes and per-monitor DPI.

The bootloader sets the ANSI code page on redirected stdout and ignores
PYTHONIOENCODING. A frozen exe also has no DPI-awareness manifest, so this
runs before Qt or any screen call for both Interface.exe and interface-cli.exe.
"""
try:
    from iface.stdio import configure_stdio
except Exception:
    def configure_stdio() -> None:
        import sys

        for name in ("stdin", "stdout", "stderr"):
            stream = getattr(sys, name, None)
            reconfigure = getattr(stream, "reconfigure", None)
            if not callable(reconfigure):
                continue
            try:
                reconfigure(encoding="utf-8", errors="backslashreplace")
            except Exception:
                pass

try:
    from iface.dpi import set_process_dpi_aware
except Exception:
    def set_process_dpi_aware():
        return None

configure_stdio()
set_process_dpi_aware()
