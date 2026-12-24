# Computer Universal Access (`cua-computer` MCP)

You have access to the `cua-computer` MCP server for native OS-level desktop vision, UI Automation (`ui_tree`), window control, mouse, and keyboard actions.

## Tool Routing
- **Web pages and browser web apps:** Delegate to the built-in `browser` subagent first.
- **Native desktop & windowed apps (Win32, WPF, WinUI, Electron, Tauri, Qt, Flutter Desktop, Python GUI, games), OS dialogs (file pickers, Explorer, tray), or cross-app workflows:** Use `cua-computer` tools.
- **Required skill before GUI testing or multi-step desktop automation:** Read and follow the `testing-with-computer-access` skill BEFORE calling `cua-computer` action tools.

## Mandatory Safety Invariants
1. **Always pass `target`:** Every input call (`click`, `drag`, `mouse_down`, `scroll`, `type_text`, `key`, `run_sequence`) MUST include `target` (window ID from `list_windows` or app/exe name) unless intentionally clicking the OS desktop/taskbar.
2. **Never enter secrets:** Never type or paste passwords, API keys, tokens, or payment credentials.
3. **Respect user emergency stop (`Ctrl+Alt+Esc`):** If any `cua-computer` tool fails with `"Stopped by the user"`, STOP immediately and ask the user in chat before calling `resume`.
4. **Windows shortcuts:** On Windows, `cmd` maps to the Windows logo key. Always use `ctrl+c`, `ctrl+v`, `ctrl+a`, `ctrl+z` for app shortcuts.
5. **One agent at a time:** All chats and subagents share one server, one mouse, and one set of `ui_tree` ids, and nothing stops two of them from clicking into each other's windows. Never let two use `cua-computer` at once.
6. **Record sound only with consent:** The microphone hears the room, and system audio hears the user's calls. Use `record_audio` only if the user asked for it or agreed to it, and delete the `.wav` when you are done.
