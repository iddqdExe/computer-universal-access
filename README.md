# computer-universal-access

An MCP server that lets [Claude Code](https://claude.com/claude-code) use your Mac the way a
person does. It can take screenshots, move and click the mouse, type, scroll, perform trackpad
gestures, manage windows and apps, and read accessibility trees. It is meant for plans and
setups where built-in computer use is not available.

The server is called `computer`, and its command is `cua-mcp`. It runs locally over stdio and
sends nothing anywhere except to the Claude Code session that started it.

> **Status: 0.1, macOS only.** Developed and tested on macOS 27 on Apple Silicon with two
> displays. Older macOS versions are untested. Windows support is planned.

## What it can do

| Area | Tools |
|---|---|
| See | `screenshot` (a display, all displays, one window or a region), `list_displays`, `list_windows`, `cursor_position`, `ui_tree`, `clipboard_get`, `wait` |
| Mouse | `click`, `drag`, `mouse_move`, `mouse_down`, `mouse_up`, `mouse_move_relative`, `scroll`, `gesture` (pinch, rotate, swipe and system gestures) |
| Keyboard | `type_text` (any keyboard layout), `key`, `key_down`, `key_up` |
| Batches | `run_sequence`: timed steps run locally in one call, up to 60 s |
| Windows and apps | `focus_window`, `launch_app`, `click_element`, `focus_element`, `clipboard_set` |
| Control | `check_setup`, `release_all`, `resume` |

The server also takes care of these details:

- **Coordinates are screenshot pixels**, on Retina displays and across several monitors. After a
  window or region screenshot, actions use that image's pixels.
- **Window mode.** After a screenshot of one window, actions keep returning a screenshot of
  that window, in its pixels, while it stays in front. When it closes or another window comes
  forward, they return the whole display and say why. The screenshot also takes in that
  app's open menus and sheets that reach past the window. `screenshot="display"` asks for
  the whole display. `scale` gives a smaller, cheaper overview screenshot.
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
"Another Claude Code session controls this computer". To move control to another session:

1. Close the controlling session.
2. Reconnect `computer` in the waiting session (`/mcp`, then Reconnect).

**Privacy.** Screenshots and accessibility trees are sent to the model as part of the
conversation, like any other tool result. Close or hide what the agent should not see. The
server's instructions tell the agent never to type passwords or secrets.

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
| `CUA_AWAKE_MIN` | `10` | Minutes the Mac stays awake after the last tool call; `0` turns this off |
| `CUA_LOG_DIR` | `~/Library/Logs/computer-universal-access` | Folder of the local action log |

The action log (`actions.log`) records each tool call and its result. Typed text, clipboard
contents, accessibility trees and window lists are never written to it, only their size.
Results of actions do name the app and window that got the input.

## Known limitations

- **macOS only** for now.
- **One controlling session at a time** (see [Using it](#using-it)). A waiting session does not
  take over by itself yet.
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
