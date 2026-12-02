"""Entry for both Interface executables.

Interface.exe (windowed) with no arguments opens the window.
interface-cli.exe (console) with arguments runs one action and prints JSON.
"""
import sys


def run() -> int:
    if len(sys.argv) > 1 and sys.argv[1] != "--gui":
        from iface.cli import main as cli_main

        return cli_main(sys.argv[1:])
    from iface.gui import main as gui_main

    return gui_main()


if __name__ == "__main__":
    raise SystemExit(run())
