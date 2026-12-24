---
name: testing-with-computer-access
description: Use when testing, verifying, debugging, or automating native desktop GUI applications (Win32, WPF, WinUI, Electron, Tauri, Qt, Flutter, Python GUI, games), OS dialogs, or multi-window workflows when cua-computer MCP tools are available
---

# Testing & Automating GUI Apps with `cua-computer`

## Overview

`cua-computer` drives real desktop applications through Accessibility (`ui_tree`), screenshots of one window, and guarded OS input. Reliable GUI tests isolate one target window, never mix display and window coordinate spaces, and run multi-step pointer gestures atomically in `run_sequence`.

## When to Use vs Not Use

- **Use `cua-computer`:** Native or hybrid desktop apps (Electron, Tauri/WebView2, Win32, WPF, WinUI, Qt, Flutter, Python GUI, games), native OS file pickers/Explorer/tray menus, or multi-window workflows.
- **Do NOT use `cua-computer`:** Pure browser web pages (use the `browser` subagent) or headless business logic covered by unit/CLI tests.

## Project GUI Test Recipe (Follow in Order)

1. **Pre-flight & Window Lock:**
   - Call `check_setup()` once per session, then `list_windows()` to get the target's `window_id` (e.g. `"1574086"`), process label, and display number (`display N: (x, y, w, h)`).
   - Call `focus_window(window_id="<win_id>")`, then `screenshot(window="<win_id>", detail="high")` (`detail="high"` renders small text at full sharpness; `detail="normal"` is cheaper for large layouts).
   - The picture also holds whatever lies on top of the window. If the caption says `covered by ...`, focus the window and take it again.
2. **Never Mix Coordinate Spaces (Critical):**
   - Immediately after `screenshot(window="<win_id>", ...)`, omitting `display` interprets `(x, y)` as **that window image's local pixels** (`0..image_width-1`).
   - Any tool that returns a screenshot (every action by default, `wait` too) may switch this. Read its caption before the next click: `actions without display use this image's pixels` means that image; a caption that starts with `display N` means **display pixels**. To click multiple points from the same window screenshot, pass `screenshot=False` on intermediate actions or take a fresh `screenshot(window="<win_id>")`.
   - Coordinates reported by `ui_tree`, `list_windows`, and `cursor_position` are ALWAYS **display-screenshot pixels** (`display N: (x, y, w, h)`). Whenever you use coordinates from `ui_tree` or `list_windows`, you MUST pass `display=N` on `click`, `drag`, `mouse_move`, `scroll`, or inside each `run_sequence` point step!
3. **Accessibility First, Pixels Second:**
   - Call `ui_tree(scope="window", interactive_only=True)` (use `interactive_only=False` to inspect static labels/text).
   - `ui_tree` and `click_element` take no `target`: they work on the window in front. Call `focus_window` right before, and check that the elements belong to your app. If you see Antigravity's own buttons (a permission card brought its window forward), press none of them: ask the user to allow this server's tools for the turn, then focus the app and read again.
   - Prefer `click_element(element_id="e...")` and `focus_element(element_id="e...")` over raw coordinates.
4. **Pin `target` on EVERY Input Tool Call:**
   - Pass `target="<win_id>"` (or app/exe name) on EVERY `click`, `drag`, `mouse_down`, `scroll`, `type_text`, `key`, and `run_sequence` call. Never omit `target` on app inputs.
5. **Text Entry, Windows Shortcuts & Autocomplete Fields:**
   - On Windows, `cmd` is the `Win` logo key (`cmd+left` snaps a window; `cmd+v` opens clipboard history). Always use `ctrl+a`, `ctrl+c`, `ctrl+v`, `ctrl+z` for app shortcuts.
   - Use `type_text` by default: it types any text, Cyrillic and emoji included, in any keyboard layout.
   - Paste instead where typing goes wrong: fields with live autocomplete garble it, and each newline presses Return, which may send. Tell the user first that this replaces what they copied, then `clipboard_set(text="...")` -> focus/select field -> `key(combo="ctrl+v", target="<win_id>")`.
   - Never call `clipboard_get` to save and restore the clipboard: it reads text only, so a copied picture or files are lost anyway, and it shows you whatever the user copied, maybe a password.
6. **Atomic Pointer Sequences (`run_sequence`) — Never Split Drags Across Turns:**
   - Holding `mouse_down` across separate tool calls risks idle watchdog auto-release (30 s) and pointer drift. When `drag(x1, y1, x2, y2, display=N, target="<win_id>")` is insufficient (HTML5/WebView2/Explorer DnD, cascading menus, hover tooltips), use ONE `run_sequence(target="<win_id>", steps=[...])`:
     ```json
     {
       "target": "<win_id>",
       "steps": [
         {"action": "move", "x": 110, "y": 220, "display": 1},
         {"action": "wait", "ms": 80},
         {"action": "mouse_down", "button": "left"},
         {"action": "wait", "ms": 150},
         {"action": "move", "x": 116, "y": 230, "display": 1, "duration_ms": 120},
         {"action": "move", "x": 110, "y": 340, "display": 1, "duration_ms": 250},
         {"action": "wait", "ms": 150},
         {"action": "mouse_up", "button": "left"}
       ]
     }
     ```
   - Valid `run_sequence` step actions: `move` (`x, y, display?, duration_ms?`), `click` (`x, y, display?, button?, count?`), `mouse_down` (`button?`), `mouse_up` (`button?`), `move_relative` (`dx, dy`), `scroll` (`x, y, direction, amount?, unit?, display?`), `key` (`combo, repeat?, hold_ms?`), `key_down` (`combo`), `key_up` (`combo`), `type` (`text, mode?`), `wait` (`ms`), `screenshot` (`display?`).
7. **Listening to App / Video Audio (`record_audio`):**
   - Ask first, unless the user asked for the recording: `source="mic"` hears the room, and `source="system"` hears their calls.
   - To verify speech or music that is already playing in a desktop app or video, call `record_audio(duration_s=5.0, source="system")` (`0.5..60` s), then pass the returned `.wav` path to `read_file` to listen. If the file does not open, say so and report only the level from the answer. Delete the file when done.
   - It hears only what plays during the call, and your other actions wait until it ends. The sound of your own click is over before the recording starts, so `silent` or `No audio frames received` after a click does **not** mean the app is mute. Start such a sound from a background command with a delay, or ask the user what they heard.
8. **Teardown & Hygiene:**
   - Verify final state (`focus_window`, then `ui_tree` + `screenshot(window="<win_id>", detail="high")`), close any process you launched for the test, and call `release_all()`.

## Mandatory Safety & Error Rules

| Condition / Excuse | Required Action |
|---|---|
| `"Stopped by the user"` (`Ctrl+Alt+Esc`) | STOP all tool calls immediately. Ask the user in chat for permission before calling `resume()`. Never auto-resume under time pressure. |
| `"Not done: ... runs as administrator"` or locked screen / UAC | Windows UIPI blocks input to elevated apps (e.g. Task Manager). Never retry clicking/closing the elevated window; focus or snap (`key(combo="cmd+left", target="<win_id>")`) your own window clear of it, or ask the user to move it. |
| "I already focused the window, `target` is redundant" | Focus can be stolen mid-turn by notifications. Pass `target="<win_id>"` on EVERY input call without exception. |
| Passwords, tokens, API keys | Never pass secrets to `type_text` or `clipboard_set`. |
