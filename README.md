# computer-universal-access

An MCP server that lets [Claude Code](https://claude.com/claude-code) use your Mac the way a
person does. It can take screenshots, move and click the mouse, type, scroll, perform trackpad
gestures, manage windows and apps, and read accessibility trees. It is meant for plans and
setups where built-in computer use is not available.

The server is called `computer`, and its command is `cua-mcp`. It runs locally over stdio and
sends nothing anywhere except to the Claude Code session that started it.

> **Status: 0.1.** Developed and tested on macOS 27 on Apple Silicon with two displays. Older
> macOS versions are untested. Windows support is in testing on the `feat/windows-backend`
> branch: see [Windows (in testing)](#windows-in-testing).

## What it can do

| Area | Tools |
|---|---|
| See | `screenshot` (a display, all displays, one window or a region), `list_displays`, `list_windows`, `cursor_position`, `ui_tree`, `clipboard_get`, `wait` |
| Hear | `record_audio` (Windows only): system audio or the microphone, up to 60 s |
| Mouse | `click`, `drag`, `mouse_move`, `mouse_down`, `mouse_up`, `mouse_move_relative`, `scroll`, `gesture` (pinch, rotate, swipe and system gestures) |
| Keyboard | `type_text` (any keyboard layout), `key`, `key_down`, `key_up` |
| Batches | `run_sequence`: timed steps run locally in one call, up to 60 s |
| Windows and apps | `focus_window`, `launch_app`, `click_element`, `focus_element`, `clipboard_set` |
| Control | `check_setup`, `release_all`, `resume` |

The server also takes care of these details:

- **Coordinates are screenshot pixels**, on Retina displays and across several monitors. After a
  window or region screenshot, actions use that image's pixels.
- **Results name who got the input**, for example `Clicked → Finder "Documents".`
- **Background windows come forward before a click.** A click on a window that is not active is
  not lost on activation (cmd-clicks are left alone).
- **Optional `target`:** `click`, `drag`, `mouse_down`, `scroll`, `type_text`, `key` and
  `run_sequence` take an app name or a window id. If the input would go anywhere else, nothing
  is sent.
- **You stay in control.** An orange frame and a menu bar icon show while the agent acts. A
  hotkey (Control+Option+Esc by default) stops it at once and releases held keys and buttons.
- **Keys and buttons are released automatically.** Anything held with `key_down` or
  `mouse_down` is let go after 30 s without tool calls, and when the server exits.
- **The Mac stays awake** while the agent works, and for 10 minutes after its last action.
- **Optional hand-back:** when the agent finishes or needs you, the Claude window comes to the
  front. When you answer, the app it was working in comes back. See
  [Hand-back](#optional-hand-back).

## Requirements

- macOS, with Claude Code (the CLI, or the Code tab of the Claude desktop app).
- [uv](https://docs.astral.sh/uv/). It downloads Python 3.13 by itself if needed.

## Install

```bash
git clone https://github.com/iddqdExe/computer-universal-access.git ~/Tools/computer-universal-access
cd ~/Tools/computer-universal-access
uv sync --no-dev
claude mcp add --scope user computer -- "$PWD/.venv/bin/cua-mcp"
```

Start a new Claude Code session. The tools appear as `mcp__computer__*`.

To update later, run `git pull && uv sync --no-dev` in the same folder, then start a new
session.

## Permissions

macOS grants permissions to the app that starts the server: the Claude desktop app, or the
terminal or editor you run `claude` in. That app needs two permissions:

- **Accessibility**: mouse, keyboard and accessibility trees.
- **Screen Recording**: screenshots.

Ask Claude to run `check_setup`. It names the app that needs the permissions and opens the
right page of System Settings > Privacy & Security. After granting Screen Recording, quit and
reopen that app.

## Using it

Ask for a task in plain words, for example: "Open the Downloads folder in Finder and sort it by
date". The agent screenshots, acts, and gets a fresh screenshot after each action.

**To stop the agent,** press **Control+Option+Esc**, or use the menu bar icon. Its tools then
fail with "Stopped by the user", and it should ask you before calling `resume`. The menu has
items to stop, resume and check permissions; their labels are in Russian for now.

**Only one Claude Code session controls the computer at a time.** The first session whose
server starts takes control. Other sessions get viewing tools only, and their actions fail with
"Another agent session controls this computer". To move control to another session:

1. Close the controlling session.
2. Reconnect `computer` in the waiting session (`/mcp`, then Reconnect).

**Privacy.** Screenshots and accessibility trees are sent to the model as part of the
conversation, like any other tool result. Close or hide what the agent should not see. The
server's instructions tell the agent never to type passwords or secrets. On Windows,
`record_audio` saves sound to `%TEMP%\cua-audio`, and the agent may send the file to the model to
listen to it. Recordings older than an hour are deleted when a server starts or records again.

## Optional: hand-back

The hand-back brings the Claude window forward when the agent finishes or asks you something.
After you answer, it brings back the app the agent was working in. It only acts for a session
that used this computer since your last message.

To turn it on, add these hooks to `~/.claude/settings.json`, using your own clone's path. If
the file already has a `hooks` section, merge them into it:

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "AskUserQuestion|ExitPlanMode",
        "hooks": [{"type": "command", "command": "~/Tools/computer-universal-access/.venv/bin/cua-mcp hand-back || true", "timeout": 5}]
      }
    ],
    "Stop": [
      {"hooks": [{"type": "command", "command": "~/Tools/computer-universal-access/.venv/bin/cua-mcp hand-back || true", "timeout": 5}]}
    ],
    "PermissionRequest": [
      {"hooks": [{"type": "command", "command": "~/Tools/computer-universal-access/.venv/bin/cua-mcp hand-back || true", "timeout": 5}]}
    ],
    "UserPromptSubmit": [
      {"hooks": [{"type": "command", "command": "~/Tools/computer-universal-access/.venv/bin/cua-mcp hand-back || true", "timeout": 5}]}
    ]
  }
}
```

## Settings

All settings are optional environment variables. Pass them when adding the server, for example
`claude mcp add --scope user -e CUA_HOTKEY=ctrl+alt+f12 computer -- "$PWD/.venv/bin/cua-mcp"`.

| Variable | Default | Meaning |
|---|---|---|
| `CUA_HOTKEY` | `ctrl+alt+esc` | Hotkey that stops the agent |
| `CUA_IDLE_RELEASE_S` | `30` | Seconds without tool calls after which held keys and buttons are released |
| `CUA_SETTLE_MS` | `250` | Pause after an action before its screenshot |
| `CUA_AWAKE_MIN` | `10` | Minutes the computer stays awake after the last tool call; `0` turns this off |
| `CUA_LOG_DIR` | `~/Library/Logs/computer-universal-access`; on Windows `%LOCALAPPDATA%\computer-universal-access\logs` | Folder of the local action log |

The action log (`actions.log`) records each tool call and its result. Typed text, clipboard
contents, accessibility trees and window lists are never written to it, only their size.
Results of actions do name the app and window that got the input.

## Windows (in testing)

The Windows version lives on the `feat/windows-backend` branch. So far it has run only on
GitHub's Windows runner, with one 1024×768 monitor at 100 % scale. It now needs ordinary PCs:
several monitors, other scales, your own apps.

Requirements: Windows 10 version 2004 or later, or Windows 11, 64-bit;
[Git for Windows](https://git-scm.com/download/win), whose Git Bash Claude Code uses; Claude
Code; [uv](https://docs.astral.sh/uv/). Administrator rights are not needed to run it.

### Install

In PowerShell:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
git clone -b feat/windows-backend https://github.com/iddqdExe/computer-universal-access.git C:\Tools\computer-universal-access
cd C:\Tools\computer-universal-access
uv sync --no-dev
```

If `uv` is not found right after installing it, open a new PowerShell window. To update later,
run `git pull && uv sync --no-dev` in the same folder.

### Self-test

Run it before adding the server to Claude Code, or with `computer` turned off in `/mcp`: it
refuses to start while a server controls the computer. Its messages are in Russian.

1. Copy any word in Notepad, then close Notepad. While Notepad is open, the `focus` and
   `launch` checks are skipped. If the clipboard holds formatted content (from Word, Excel or a
   browser), the clipboard check is skipped so that content is not spoiled.
2. In the install folder, run `uv run cua-mcp selftest`.
3. Press Enter and keep your hands off the mouse and keyboard for about a minute. An orange
   frame, a test window and Notepad appear and close by themselves.
4. At the end it asks you to press **Ctrl+Alt+Esc** within 15 s. This checks the stop hotkey.
5. The last line reads "N из M проверок прошли; пришлите папку …". Zip that folder
   (`cua-selftest-<date>-<time>`) and send it.

The report holds the Windows version, language, monitors with their scale, and pictures of the
test window only. It holds no clipboard text and none of your window titles, and your home
folder and user name are masked. Whole monitors are saved only with `--full-screens`. Your
clipboard text is put back afterwards, but the test line stays in clipboard history (Win+V) if
that is turned on.

### Add it to Claude Code

```powershell
claude mcp add --scope user computer -- "C:\Tools\computer-universal-access\.venv\Scripts\cua-mcp.exe"
```

Start a new session and ask Claude to run `check_setup`. Every line should read `granted`;
`mode` reads `viewing` until the session's first action takes control (see below).

For Google Antigravity, see [docs/ANTIGRAVITY.md](docs/ANTIGRAVITY.md) (in Russian).

How it differs from the Mac:

- **The stop hotkey is Ctrl+Alt+Esc.** The tray icon has the same menu as the Mac's menu bar
  icon; Windows may hide it behind the ^ arrow of the tray.
- **Control goes to the first session that acts,** not to the first whose server starts: every
  session starts the server, and one that never uses it keeps no other from acting. The tray
  icon and the hotkey appear with control. While another session controls the computer,
  actions fail as on the Mac; once that session closes, the next action of a waiting session
  takes control, with no reconnecting.
- **Some windows cannot get input.** Windows does not let an ordinary app send input to apps
  that run as administrator, to the lock screen or to UAC prompts. Such actions fail with
  "Not done", and a UAC prompt is reported like a locked screen.
- **`list_windows` shows the program's file name** in brackets where it differs from the app
  name, for example "Блокнот (notepad)". A `target` takes either.
- **Keys and gestures:** `cmd` is the Windows key. Pinch works as Ctrl+wheel zoom; rotate,
  swipe and smart zoom are not available.

Hand-back takes the same hooks as on the Mac, with the Windows path. Claude Code runs hook
commands in Git Bash, so use forward slashes:
`"command": "C:/Tools/computer-universal-access/.venv/Scripts/cua-mcp.exe hand-back || true"`.
Without Git Bash it runs them in PowerShell, where `|| true` may fail.

### What to try

Use it in your normal work and note what goes wrong. These matter most, because the runner has
none of them:

- [ ] **Browser:** open a site, find a field, type Russian text and an emoji, scroll, click a
      link.
- [ ] **Explorer:** open a folder, select a file, open its context menu with a right click.
- [ ] **Office or another app you use:** type text, press a ribbon button, open a menu.
- [ ] **Reading the UI:** ask for `ui_tree` on a long web page and on a folder with hundreds of
      files. Note how many seconds it takes.
- [ ] **Two monitors with different scales** (for example 100 % and 150 %), best with one left
      of or above the main one: a screenshot of each monitor and a click in a corner of the
      second.
- [ ] **Store apps:** Calculator, Settings.
- [ ] **An administrator window:** open Task Manager and ask Claude to press a button in it.
      Expected: "Not done: … runs as administrator …" and nothing reaches the window. If Claude
      Code itself runs as administrator, there is no refusal, and that is correct.
- [ ] **Lock screen** (Win+L) or a UAC prompt: Claude should say the screen is asleep or
      locked and do nothing.
- [ ] **Stop:** press Ctrl+Alt+Esc while Claude acts. Actions stop at once; the tray menu's
      "Продолжить" brings them back.
- [ ] **Indicator:** an orange frame shows around the screen while Claude acts and is missing
      from its screenshots; the tray icon changes.
- [ ] **Stuck keys:** close Claude Code in the middle of an action. After the next start, no
      Ctrl, Shift or mouse button stays down.

### What to send back

- The zipped self-test folder.
- The action log, `%LOCALAPPDATA%\computer-universal-access\logs\actions.log`. Typed text, the
  clipboard and what was read off the screen are never written to it, but it names the apps
  and windows that got input, so look through it first.
- Notes on the list above: what you did, what you expected, what happened, with a screenshot if
  you can.
- Your monitors and their scale, the Windows version (`winver`) and the system language.

To remove it: `claude mcp remove --scope user computer`, then delete the folder and any hooks
you added.

## Known limitations

- **Windows** is in testing (see [Windows (in testing)](#windows-in-testing)).
- **One controlling session at a time** (see [Using it](#using-it)). On the Mac a waiting
  session does not take over by itself yet; on Windows it does at its next action.
- **Garbled typing in fields with autocomplete.** Typing into some fields (for example the
  Chrome address bar) can garble the text. Workaround: `clipboard_set`, then `key` `cmd+v`.
- **Dragging into Finder:** a plain `drag` often does not start a drag there. A `run_sequence`
  that presses, waits, moves in steps and pauses over the target works.
- **iPhone Mirroring:** scrolling bounces back.

## Development

```bash
uv sync                    # with dev tools
uv run pytest              # unit tests against a fake backend
uv run ruff check src tests
uv run pytest -m live      # drives the real Mac: keep your hands off for about a minute
```

Live tests move the mouse, type and open test windows. Run them from a terminal app that has
both permissions, under `caffeinate -dimsu` so the Mac does not sleep.

## License

[MIT](LICENSE)
