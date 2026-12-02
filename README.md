# Interface

A small Windows app that lets an AI agent (Grok Bot) drive your
desktop **one approved step at a time**, with a kill switch you can always reach.

> **Status: early (0.1.0), Windows only.** Interface sends real mouse and
> keyboard input. Read the security model below before you use it, and keep
> "Approve each action" on.

## Requirements

- Windows 10/11
- Python 3.11+ (to run from source or build)
- [PySide6](https://doc.qt.io/qtforpython-6/) (installed by `requirements.txt`)

## Run

From source (creates `.venv` on first run):

```
RUN_INTERFACE.bat
```

or by hand:

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python interface_app.py            # the window
.venv\Scripts\python interface_app.py status     # the CLI
```

## Build

```
BUILD_INTERFACE.bat
```

Installs the dependencies and PyInstaller, runs the tests, then builds
`dist\Interface\Interface.exe` and `dist\Interface\interface-cli.exe`.
Ship the whole `dist\Interface\` folder (see `THIRD_PARTY_NOTICES.md` for the
LGPL notes on redistributing Qt).

Tests (no real screen or input is used, they also run on Linux/macOS):

```
python -m pytest tests -q
```

## What it is

A standalone Windows control window that lets Grok Bot drive the desktop through one-shot commands. It has its own icon, AppUserModelID, and single-instance mutex. A window from an older build is still detected, so the two do not run together. Data stays in `%LOCALAPPDATA%\Interface` (`INTERFACE_HOME` overrides that for tests). Nothing is migrated.

The desktop primitives (screenshot, mouse, keyboard, window lookup) ship inside the Interface package.

- `Interface.exe`: the window. It has the KILL button (or press the Pause/Break key), Pause, "Approve each action" (on by default), a live log, the last screenshot and the tray icon.
- `interface-cli.exe`: one JSON line per call. Exit codes: 0 ok, 1 error, 2 refused or denied.
  `status`, `log -n N`, `screenshot [--out F] [--window T] [--controls]`, `windows`,
  `click X Y [--button right] [--double] [--screen]`, `move`, `drag X Y X2 Y2`, `scroll --dy N [--at X Y]`,
  `type TEXT|--text-file F|--stdin`, `paste ...`, `key "ctrl+s"`, `focus TITLE`,
  `bridge list|pull [--wait S]|reply --id ID (--text|--text-file|--stdin)`.
- Coordinates are pixels in the last screenshot. Pass `--screen` to use raw screen pixels.

## Screenshot size and coordinate spaces

`click`, `move`, `drag` and `scroll --at` read x,y as pixels of the **saved** last screenshot. Its size is
recorded in `last_shot.json` (`iw`, `ih`, `space`) and printed by `screenshot` and `status`.

- Default size: long edge capped at 1280 (e.g. 1280x720 on a 16:9 desktop).
- `screenshot --max-width N`: the saved PNG is exactly `N` px wide (never more than the physical width),
  and the height keeps the aspect ratio. Use the width your image viewer actually shows, so the
  viewer pixels and click pixels are the same. Example: `screenshot --max-width 1024` gives 1024x576.
- `screenshot --scale F`: F times the default size (`--scale 0.8` turns 1280x720 into 1024x576).
  If both options are given, the smaller result wins.
- `click X Y --space WxH` (also `move`, `drag`, `scroll --at`): X,Y are in the last screenshot as shown
  at WxH, for example a viewer that downscaled a 1280x720 shot to 1024x576. They are rescaled to the
  saved image before mapping. WxH must have the shot's aspect ratio (3% tolerance), and it can't be
  combined with `--screen`.

  `interface-cli screenshot` then `interface-cli click 512 288 --space 1024x576` clicks the center.

### Security model

There is no network listener. Pause, kill, the log, and screenshots are files under `%LOCALAPPDATA%\Interface`. An approval is not one of those files. interface-cli always asks the open window over a private per-user named pipe, even if `control.json` says approve-each is off. The window keeps the live switch in memory. It can also remember approve-each across restarts in `approve_each.dpapi`, a user-scope DPAPI file that only the GUI reads and writes, bound to this user's SID and a purpose string. A missing, tampered, or unverifiable value, a DPAPI error, or any machine without DPAPI, falls back to approve-each on. Forging `control.json` cannot turn it off for the next launch. Turning approve-each off, and saving that off value, still requires Windows Hello in the window; turning it on is saved immediately. Kill also saves approve-each back on, so a restart after a panic cannot resume unattended mode without Hello. The window banner and log show when a saved off value was confirmed, for example `Approve-each OFF since Nov 13, 2026, 11:26 AM (saved setting)`. The decision is tied to a one-time nonce and a hash of the action, including resolved screen points and `--out`. Forging `decisions\*.json`, `control.json`, or `gui.json` cannot approve an action or skip the pipe. Windows Hello is only for re-arm, turning approve-each off, paste, and bridge reply, and the prompt belongs to the Interface window. If Hello is not set up, Approve-click actions still work; those four wait for an explicit choice in the window. Nothing runs unless the window is open, it is not paused, and it has not been killed. Approve-each is on by default. Kill and Pause are not restored after a restart.
The CLI refuses clicks, scrolls, and keys that would hit Interface (including its tray menu or any window in its process) or a Windows Hello / credential prompt (`CredentialUIBroker.exe` or class `Credential Dialog Xaml Host`). The hit-test is repeated immediately before every button-down and before a drag is released; a refused drag moves back to the start before the button comes up. Type, key, and paste re-check the foreground before each character, chord, or ctrl+v. A missing foreground is retried once after 50 ms, then refused. Injected input is tagged with a `dwExtraInfo` marker, and the Interface window ignores mouse, key, pointer, and touch messages that carry it (including title-bar clicks) when they arrive as `windows_generic_MSG` and match the last `GetMessage` time and position, so a stale tag cannot eat a real click. A failed hit-test is a refusal. If a window cannot be inspected, the refusal says so rather than calling it a Hello prompt. Buttons can't take keyboard focus.
Closing the window stops everything. The app stores no credentials.

The Grok Bot bridge is a file mailbox under `%LOCALAPPDATA%\Interface\bridge`: a client app writes a model request there, Grok Bot reads it with `interface-cli bridge pull` and answers with `interface-cli bridge reply`. No key is used or stored, and nothing listens on the network.

## License

MIT, Copyright (c) 2026 sevinOG. See `LICENSE`. Qt for Python (PySide6) is used
under the LGPL-3.0; see `THIRD_PARTY_NOTICES.md`.
