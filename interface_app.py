"""Entry for both Interface executables.

Interface.exe (windowed) with no arguments opens the window.
interface-cli.exe (console) with arguments runs one action and prints JSON.
"""
import sys


def run() -> int:
    # Before Qt and before any JSON is printed. The frozen build ignores
    # PYTHONIOENCODING and is not per-monitor DPI aware until we ask.
    from iface.dpi import set_process_dpi_aware
    from iface.stdio import configure_stdio

    configure_stdio()
    set_process_dpi_aware()
    if len(sys.argv) > 1 and sys.argv[1] != "--gui":
        from iface.cli import main as cli_main

        return cli_main(sys.argv[1:])
    from iface.gui import main as gui_main

    return gui_main()


if __name__ == "__main__":
    raise SystemExit(run())
