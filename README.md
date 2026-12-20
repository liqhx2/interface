# Interface

A small Windows app that lets an AI agent (Grok Bot) drive your
desktop **one approved step at a time**, with a kill switch you can always reach.

> **Status: early (0.1.1), Windows only.** Interface sends real mouse and
> keyboard input. Read the security model below before you use it, and keep
> "Approve each action" on.

## Download

Get the latest build from the
[**Releases page**](https://github.com/sevinOG/interface/releases/latest):
download `Interface-0.1.1-win64.zip`, unzip it anywhere, and run
`Interface.exe`. No Python is needed.

- Windows 10/11, 64-bit.
- The exe is **not code-signed**, so Windows SmartScreen may warn you. Click
  **More info**, then **Run anyway**. You can compare the zip's SHA256 with the
  one in the release notes first.
- Keep the whole unzipped folder together: `Interface.exe` (the window) and
  `interface-cli.exe` (what an agent runs) share the files next to them.

## Requirements

To run the downloaded release you only need Windows 10/11 x64. To run from source or build:

- Windows 10/11
- Python 3.11+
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

## Setting up with an AI agent

Interface does not talk to a model itself. It is the window you watch plus a
command-line tool, `interface-cli.exe`, that an agent runs one command at a
time. Any agent that can run shell commands on your PC can use it (Grok Bot,
Claude Code, Cursor, and so on).

**1. You (once):** unzip the release, or build from source (see Build below),
and start `Interface.exe`. Leave Interface running: the full window, or the
compact HUD (`Compact HUD` or `Ctrl+Space`). Actions are refused while
Interface is closed, paused, or killed.

**2. Tell your agent something like this:**

> Interface is running on this PC. Use `interface-cli.exe` (in
> `<path to the Interface folder>`) to see and control the desktop. Each call
> prints one JSON line and exits 0 (ok), 1 (error), 2 (refused or denied), or 3 (`wait` timed out).
> Start with `interface-cli status`, then `interface-cli screenshot` and look at
> the saved image. Click coordinates are pixels of that last screenshot. Take a
> new screenshot after anything changes. The human approves every action in the
> Interface window or compact HUD, so describe what you are about to do and wait; an approval
> request expires after 90 seconds. Never try to approve your own actions.
> Use `interface-cli annotate` to draw click-through guides (circle, rect, arrow,
> point, label). Annotations never click or type and need no approval.
> Use `interface-cli batch` for a short sequence and `interface-cli confirm`
> before a risky step. `paste` cannot go inside a batch.
> If you can read the user's Grok Bot plan usage, push it with
> `interface-cli usage set <percent> --resets <ISO8601>` (and optionally
> `--label`) so the window can show it as Queue usage. `usage show` and
> `usage clear` also need no approval.

**3. The commands** (these are all of them):

| Command | What it does |
|---|---|
| `status` | window, pause, kill and approve-each state (no approval needed) |
| `log -n N` | the last N actions (no approval needed) |
| `usage set P [--resets ISO] [--label T]`, `usage show`, `usage clear` | Queue usage in the window (no approval needed) |
| `screenshot [--out F] [--window T] [--monitor N] [--controls] [--max-width N] [--scale F] [--no-cursor]` | save a PNG of the desktop, one window, or one monitor (`--window` and `--monitor` are exclusive) |
| `windows` | list visible window titles |
| `focus TITLE` | bring a window to the front |
| `wait --window T`, `--gone T`, `--focused T`, `--text S [--in T]` | block until that window or UI Automation text matches (`--timeout`, `--regex`, `--exact`) |
| `annotate circle\|rect\|arrow\|point\|label …`, `annotate remove --id ID`, `annotate clear` | draw click-through overlays (no approval; never clicks or types) |
| `batch --file F` / `--stdin` / `--steps JSON` | run several steps in one call; stops on Kill, Pause, mouse takeover, timeout, hit-test refusal, or a denied confirm |
| `confirm --message T [--seconds N] [--mode wait\|countdown]` | HUD/window review with Continue and Cancel; never clicks or types |
| `click X Y [--button right] [--double]` | click at a point of the last screenshot |
| `move X Y`, `drag X Y X2 Y2` | move the pointer, or left-drag |
| `scroll --dy N [--at X Y]` | wheel notches (negative scrolls down) |
| `type TEXT`, `paste TEXT` | type or paste text (also `--text-file F` or `--stdin`; `--text-file` is the safest from PowerShell) |
| `key "ctrl+s"` | press a key or chord |
| `bridge list`, `bridge pull [--wait S]`, `bridge reply --id ID --text T` | the Grok Bot mailbox (described at the end of the security model below) |

`click`, `move`, `drag` and `scroll --at` take `--screen` (raw screen pixels) or
`--space WxH` (coordinates as shown in a viewer that scaled the screenshot).
Run `interface-cli <command> -h` for the exact options.

`wait` does not click or type, and it does not ask for approval. It still needs the Interface window open, and Kill, Pause, or closing the window stops it. Matching is case-insensitive. The default is a substring; `--exact` is the whole string and `--regex` is a regular expression. `--text` reads UI Automation names and values (not OCR). On a match the JSON has `matched`, `window` (`hwnd` and `title`, or null when a window is gone), `elapsed` seconds, and `text` when you asked for text. Exit 0 on a match. Exit 3 is a timeout: `{"ok":false,"error":"timeout",...}`.

```
interface-cli wait --window notepad
interface-cli wait --gone "Save As" --timeout 10
interface-cli wait --focused "（Personal Mode）"
interface-cli wait --text Ready --in "Visual Studio Code"
```

`annotate` uses the same coordinates as `click` (`--screen`, `--space WxH`).
Shapes: `circle`/`ring` (`--radius`), `rect`/`box`, `arrow`, `point`/`ripple`,
`label`/`callout --text`. Optional `--color`, `--ttl` seconds, `--id` to update
one drawing, and `--monitor`. Screenshots omit the overlay unless you pass
`screenshot --include-overlay`.

```
interface-cli annotate circle 640 360 --radius 36 --ttl 4 --id save
interface-cli annotate arrow 100 100 400 280 --screen --color amber
interface-cli annotate label 400 280 --text "Click Save" --ttl 5
interface-cli annotate clear
```

**4. You approve each step.** With "Approve each action" on (the default), the
window (or the compact HUD) shows what the agent wants to do, with Approve and
Deny buttons. KILL (the Pause/Break key, or Esc twice within half a second)
stops all access at once. Turning approve-each off,
re-arming after a kill, `paste` and `bridge reply` need an explicit
confirmation in the window (Windows Hello where it is set up). Read
the security model below before you relax any of this.

Bridge mode adds no model and no network service. Where that agent gets its
screenshots and decisions from is up to the agent. Direct API mode is
optional: the window can call a user-configured Chat Completions URL, with
the key sealed by Windows DPAPI.

## What it is

A standalone Windows control window that lets Grok Bot drive the desktop through one-shot commands. It has its own icon, AppUserModelID, and single-instance mutex. A window from an older build is still detected, so the two do not run together. Data stays in `%LOCALAPPDATA%\Interface` (`INTERFACE_HOME` overrides that for tests). Nothing is migrated.

The desktop primitives (screenshot, mouse, keyboard, window lookup) ship inside the Interface package.

- `Interface.exe`: the window. It has the KILL button (or press the Pause/Break key, or tap Esc twice), Pause, "Approve each action" (on by default), a live log, the last screenshot, the tray icon, and a compact always-on-top HUD.
- `interface-cli.exe`: one JSON line per call. Exit codes: 0 ok, 1 error, 2 refused or denied, 3 `wait` timed out.
  `status`, `log -n N`, `usage set P [--resets ISO] [--label T]|show|clear`, `screenshot [--out F] [--window T] [--monitor N] [--controls]`, `windows`,
  `wait [--window T|--gone T|--focused T] [--text S] [--in T] [--timeout S] [--regex|--exact]`,
  `click X Y [--button right] [--double] [--screen]`, `move`, `drag X Y X2 Y2`, `scroll --dy N [--at X Y]`,
  `type TEXT|--text-file F|--stdin`, `paste ...`, `key "ctrl+s"`, `focus TITLE`,
  `bridge list|pull [--wait S]|reply --id ID (--text|--text-file|--stdin)`,
  `annotate circle|rect|arrow|point|label …`, `annotate remove --id ID`, `annotate clear`,
  `batch --file F|--stdin|--steps JSON`, `confirm --message T [--seconds N] [--mode wait|countdown]`.
  Pass `--speed deliberate|balanced|fast` on any call to override the window's pacing.
- Coordinates are pixels in the last screenshot. Pass `--screen` to use raw screen pixels.

## Compact HUD, kill switch, and mouse takeover

**Compact HUD.** `Compact HUD` (or `Ctrl+Space`) hides the full window and
shows a frameless always-on-top pill at the top-center of the primary screen.
Drag it to snap to top-left, top-center, or top-right. The pill shows armed /
paused / killed / the current action, Pause or Resume, KILL, and Approve/Deny
when an approve-each prompt is waiting. Interface stays authorized while the
HUD is up. Closing the full window (or Quit from the tray) still turns access
off. If `Ctrl+Space` is already taken, Interface tries `Ctrl+Shift+Space`,
then `Ctrl+Alt+Space`, then `Ctrl+Alt+I`. Set `INTERFACE_HUD_HOTKEY` to pick
a different preferred chord.

**Esc Esc.** A low-level keyboard hook watches for two physical Esc presses
within about 500 ms and runs the same KILL path as the button and Pause/Break
(approve-each is saved back on). A single Esc is left alone and still reaches
the app in front. Injected Esc from `interface-cli key esc` does not count.

**Mouse takeover.** While Interface is armed in unattended mode, or while an
action is running, a real mouse move of more than a few pixels pauses
immediately and does not fight the cursor. Moves tagged with Interface's
`dwExtraInfo` marker are ignored, as is 1–2 px desk vibration. The window and
HUD show `PAUSED · mouse` until you Resume. `Pause on mouse move` is on by
default and can be turned off in the window.

## Batch, confirm, speed, and the HUD prompt

**`batch`.** One approval covers the listed steps when approve-each is on.
The window shows the whole sequence. `paste` is refused inside a batch so
Windows Hello still applies. Each click, key, and type still hit-tests and
re-checks the foreground. The JSON result includes `completed`, `results`,
and `reason` if the batch stops early.

```
interface-cli batch --steps "[{\"kind\":\"click\",\"x\":640,\"y\":360},{\"kind\":\"confirm\",\"message\":\"Send?\"},{\"kind\":\"key\",\"keys\":\"enter\"}]"
```

**`confirm`.** Shows a review banner on the window and HUD. Default mode is
`wait` (Continue or Cancel). `--mode countdown --seconds 5` continues on its
own unless you Cancel. Cancel, Pause, KILL, Esc, or mouse takeover returns
exit 2. Confirm does not replace approve-each or Hello.

**Speed.** The window and HUD offer `deliberate`, `balanced`, and `fast`.
The overlay draws a short click-through ripple at the agent pointer; it is
excluded from screenshots and hit-testing.

**HUD prompt.** `Ask` or `Ctrl+D` opens a slim prompt bar. In **Bridge**
mode, Send writes a request into the bridge mailbox and the HUD shows the
reply snippet when `bridge reply` arrives. In **Direct API** mode, Send
talks to a configured OpenAI-compatible endpoint and runs a short local
tool loop. Mic uses local Whisper when `faster-whisper` and a capture
backend are installed; otherwise it falls back to Windows speech
recognition. Hold the push-to-talk key (default **Right Alt**) to speak
hands-free: the HUD shows `LISTENING...`, then `TRANSCRIBING...`, then
submits the recognized text.

## Screenshot size and coordinate spaces

`click`, `move`, `drag` and `scroll --at` read x,y as pixels of the **saved** last screenshot. Its size is
recorded in `last_shot.json` (`iw`, `ih`, `space`) and printed by `screenshot` and `status`.

- Default size: long edge capped at 1280 (e.g. 1280x720 on a 16:9 desktop, 1280x800 on 16:10).
- The capture is physical pixels. The process is per-monitor DPI aware, so a 125% or 150%
  display and a monitor that starts at a negative position use the same pixels for the image
  and for clicks. `screenshot --monitor 1` is the leftmost panel, `screenshot --monitor primary`
  is the primary, and `screenshot --window TITLE` is that window. All three record the physical
  rectangle in `last_shot.json` (`vx`, `vy`, `vw`, `vh`); image x,y (including 1280x800) map onto it.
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

There is no network listener. Pause, kill, the log, screenshots, plan usage, and annotations are files under `%LOCALAPPDATA%\Interface`. An approval is not one of those files. interface-cli always asks the open window over a private per-user named pipe, even if `control.json` says approve-each is off. The window keeps the live switch in memory. It can also remember approve-each across restarts in `approve_each.dpapi`, a user-scope DPAPI file that only the GUI reads and writes, bound to this user's SID and a purpose string. A missing, tampered, or unverifiable value, a DPAPI error, or any machine without DPAPI, falls back to approve-each on. Forging `control.json` cannot turn it off for the next launch. Turning approve-each off, and saving that off value, still requires Windows Hello in the window; turning it on is saved immediately. Kill also saves approve-each back on, so a restart after a panic cannot resume unattended mode without Hello. The window banner and log show when a saved off value was confirmed, for example `Approve-each OFF since Nov 13, 2026, 11:26 AM (saved setting)`. The decision is tied to a one-time nonce and a hash of the action, including resolved screen points and `--out`. Forging `decisions\*.json`, `control.json`, or `gui.json` cannot approve an action or skip the pipe. Windows Hello is only for re-arm, turning approve-each off, paste, and bridge reply, and the prompt belongs to the Interface window. If Hello is not set up, Approve-click actions still work; those four wait for an explicit choice in the window. Nothing runs unless the window is open, it is not paused, and it has not been killed. Approve-each is on by default. Kill and Pause are not restored after a restart.
The CLI refuses clicks, scrolls, and keys that would hit Interface (including its tray menu, the compact HUD, or any window in its process) or a Windows Hello / credential prompt (`CredentialUIBroker.exe` or class `Credential Dialog Xaml Host`). The click-through annotation overlay is skipped by that hit-test, so a click still lands on the window underneath. The hit-test is repeated immediately before every button-down and before a drag is released; a refused drag moves back to the start before the button comes up. Type, key, and paste re-check the foreground before each character, chord, or ctrl+v. A missing foreground is retried once after 50 ms, then refused. Injected input is tagged with a `dwExtraInfo` marker, and the Interface window ignores mouse, key, pointer, and touch messages that carry it (including title-bar clicks) when they arrive as `windows_generic_MSG` and match the last `GetMessage` time and position, so a stale tag cannot eat a real click. A failed hit-test is a refusal. If a window cannot be inspected, the refusal says so rather than calling it a Hello prompt. Buttons can't take keyboard focus.
Closing the window stops everything. Bridge mode stores no credentials. Direct API mode stores the key only as a
user-scope DPAPI blob (`direct_api.dpapi`), never in the repo or logs.

The Grok Bot bridge is a file mailbox under `%LOCALAPPDATA%\Interface\bridge`: a client app writes a model request there, Grok Bot reads it with `interface-cli bridge pull` and answers with `interface-cli bridge reply`. Bridge mode uses no key, and nothing listens on the network.

## Voice, push-to-talk, and Direct API

Optional local packages (`pip install -r requirements-voice.txt`) enable
`faster-whisper` (`tiny.en` / `base.en` / `small.en`, CPU `int8`) and
microphone capture via `sounddevice`, `pyaudio`, or Windows `winmm`. The
PyInstaller spec bundles those packages when they are present and still
builds when they are not.

**Settings** on the window chooses Bridge or Direct API, the push-to-talk
key, the Whisper model, and the Direct API URL / model / key. **Test
Connection** checks the endpoint. The HUD badge shows `Bridge` or `Direct`
and can switch modes.

Direct API accepts any OpenAI-compatible base URL, for example
`https://api.x.ai/v1`, `https://api.openai.com/v1`, or
`http://localhost:11434/v1`. Each HUD prompt may include a scaled
screenshot, then a tool loop (at most 8 turns) that can focus, click,
double-click, type, key, scroll, open a URL or app, annotate, screenshot,
or batch. Pause, KILL, Esc Esc, and mouse takeover interrupt the loop.
Approve-each, Hello, and the existing hit-tests still apply.

## License

MIT, Copyright (c) 2026 sevinOG. See `LICENSE`. Qt for Python (PySide6) is used
under the LGPL-3.0; see `THIRD_PARTY_NOTICES.md`.
