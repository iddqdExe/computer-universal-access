---
name: testing-with-computer-access
description: Use when testing, verifying, debugging, or automating native desktop GUI applications (Win32, WPF, WinUI, Electron, Tauri, Qt, Flutter, Python GUI, games), OS dialogs, or multi-window workflows when cua-computer MCP tools are available
---

# Testing & Automating GUI Apps with `cua-computer`

## Overview

`cua-computer` drives real desktop applications through Accessibility (`ui_tree`), window-isolated screenshots, and guarded OS input. Reliable GUI tests isolate one target window, never mix display and window coordinate spaces, and run multi-step pointer gestures atomically in `run_sequence`.

## When to Use vs Not Use

- **Use `cua-computer`:** Native or hybrid desktop apps (Electron, Tauri/WebView2, Win32, WPF, WinUI, Qt, Flutter, Python GUI, games), native OS file pickers/Explorer/tray menus, or multi-window workflows.
- **Do NOT use `cua-computer`:** Pure browser web pages (use the `browser` subagent) or headless business logic covered by unit/CLI tests.

## Project GUI Test Recipe (Follow in Order)

1. **Pre-flight & Window Lock:**
   - Call `check_setup()` once per session, then `list_windows()` to get the target's `window_id` (e.g. `"w4"`), process label, and display number (`display N: (x, y, w, h)`).
   - Call `focus_window(window_id="<win_id>")`, then `screenshot(window="<win_id>", detail="high")` (`detail="high"` renders small text at full sharpness; `detail="normal"` is cheaper for large layouts).
2. **Never Mix Coordinate Spaces (Critical):**
   - Immediately after `screenshot(window="<win_id>", ...)`, omitting `display` interprets `(x, y)` as **that window image's local pixels** (`0..image_width-1`).
   - Action tools with default `screenshot=True` return a **whole-display** screenshot and reset subsequent un-qualified `(x, y)` back to **display pixels**! To click multiple points from the same window screenshot, pass `screenshot=False` on intermediate actions or take a fresh `screenshot(window="<win_id>")`.
   - Coordinates reported by `ui_tree`, `list_windows`, and `cursor_position` are ALWAYS **display-screenshot pixels** (`display N: (x, y, w, h)`). Whenever you use coordinates from `ui_tree` or `list_windows`, you MUST pass `display=N` on `click`, `drag`, `mouse_move`, `scroll`, or inside each `run_sequence` point step!
3. **Accessibility First, Pixels Second:**
   - Call `ui_tree(scope="window", interactive_only=True)` (use `interactive_only=False` to inspect static labels/text).
   - Prefer `click_element(element_id="e...")` and `focus_element(element_id="e...")` over raw coordinates.
4. **Pin `target` on EVERY Input Tool Call:**
   - Pass `target="<win_id>"` (or app/exe name) on EVERY `click`, `drag`, `mouse_down`, `scroll`, `type_text`, `key`, and `run_sequence` call. Never omit `target` on app inputs.
5. **Text Entry, Windows Shortcuts & Autocomplete Fields:**
   - On Windows, `cmd` is the `Win` logo key (`cmd+left` snaps a window; `cmd+v` opens clipboard history). Always use `ctrl+a`, `ctrl+c`, `ctrl+v`, `ctrl+z` for app shortcuts.
   - **Never call `type_text` on autocomplete inputs, Cyrillic/emoji strings, or multi-line templates** (`type_text` garbles live-autocomplete boxes). Instead:
     1. Save original clipboard once with `clipboard_get()`.
     2. `clipboard_set(text="...")` -> focus/select field -> `key(combo="ctrl+v", target="<win_id>")`.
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
   - To verify sound effects, speech, or music playing in a desktop app or video on Windows, call `record_audio(duration_s=5.0, source="system")` (WASAPI loopback; `source="mic"` for microphone; `0.5..60` s), then pass the returned `.wav` path to `read_file` to listen directly.
8. **Teardown & Hygiene:**
   - Verify final state (`ui_tree` + `screenshot(window="<win_id>", detail="high")`), restore saved clipboard via `clipboard_set`, close any process you launched for the test, and call `release_all()`.

## Mandatory Safety & Error Rules

| Condition / Excuse | Required Action |
|---|---|
| `"Stopped by the user"` (`Ctrl+Alt+Esc`) | STOP all tool calls immediately. Ask the user in chat for permission before calling `resume()`. Never auto-resume under time pressure. |
| `"Not done: ... runs as administrator"` or locked screen / UAC | Windows UIPI blocks input to elevated apps (e.g. Task Manager). Never retry clicking/closing the elevated window; focus or snap (`key(combo="cmd+left", target="<win_id>")`) your own window clear of it, or ask the user to move it. |
| "I already focused the window, `target` is redundant" | Focus can be stolen mid-turn by notifications. Pass `target="<win_id>"` on EVERY input call without exception. |
| Passwords, tokens, API keys | Never pass secrets to `type_text` or `clipboard_set`. |
