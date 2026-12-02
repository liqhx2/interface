"""Print a Windows checklist. This script runs none of those checks.

On Linux and on Windows it prints the list and exits 0. It does not open a
pipe, launch Interface, click, or type. A person on a Windows PC runs the steps.
"""
from __future__ import annotations

import sys


def main() -> int:
    if not sys.platform.startswith("win"):
        print("windows approval smoke: skipped (not Windows)")
        return 0
    print("Checklist only. This script did not run the checks.")
    print("Windows approval smoke")
    print("1. Open Interface.exe. Leave approve-each on.")
    print("2. interface-cli.exe screenshot, then interface-cli.exe screenshot again.")
    print("   Both must return JSON and the window must stay ARMED, not NO PIPE.")
    print("3. With Interface closed, create the pipe name first, then open Interface.")
    print("   The window must say NO PIPE and must not accept approvals.")
    print("4. Kill, then Re-arm, with no Windows Hello PIN.")
    print("   The window stays KILLED and explains that Hello is not set up.")
    print("5. Approve a paste, then cancel Hello. The CLI must be refused.")
    print("Run those steps by hand. This process does not click or type.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
