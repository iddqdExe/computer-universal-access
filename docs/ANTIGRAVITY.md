# Computer Universal Access — Интеграция с Google Antigravity

Ветка `feat/antigravity` (форк [`iddqdExe/computer-universal-access`](https://github.com/iddqdExe/computer-universal-access) от `feat/windows-backend`) адаптирует MCP-сервер под **Google Antigravity** на Windows 11, сохраняя полную обратную совместимость с macOS и Claude Code.

---

## 1. Архитектура интеграции

Подключение состоит из двух частей:

1. **Репозиторий и окружение MCP-сервера (`uv` + Python 3.13):**
   - Точка входа: `<REPO_PATH>\.venv\Scripts\cua-mcp.exe`
   - Переменная `CUA_SESSION_ID` для долгоживущего MCP-процесса Antigravity.
   - Двухпротокольный хук `cua-mcp hand-back --antigravity` (camelCase protojson `PreInvocation` / `PreToolUse` / `Stop` под `cmd /c`).
   - Расширенный поиск окна хост-приложения (`host_app_pid`) с фолбэком для многопроцессного Electron / Antigravity.
   - Инструмент **`record_audio`** (29-й инструмент MCP) — запись системного звука (WASAPI Loopback, включая Voicemeeter) или микрофона в `.wav` для прямого прослушивания агентом через `read_file`.

2. **Глобальный плагин Antigravity (`~/.gemini/config/plugins/computer-universal-access/`):**
   Готовый шаблон лежит в папке [`antigravity-plugin/`](../antigravity-plugin/):
   - `plugin.json` — манифест плагина (`customization://computer-universal-access`).
   - `mcp_config.json` — регистрирует MCP-сервер `cua-computer` (29 инструментов).
   - `hooks.json` — включает `hand-back` (автовозврат фокуса в окно Antigravity в конце хода или на `ask_question`, и возврат в тестируемое окно при продолжении работы).
   - `rules/AGENTS.md` — глобальные правила маршрутизации и безопасности (всегда активны).
   - `skills/testing-with-computer-access/SKILL.md` — пошаговый навык (runbook) для GUI- и аудио-тестирования приложений в будущих проектах.

---

## 2. Управление и диагностика

- **Экстренная остановка агента:** нажмите **`Ctrl+Alt+Esc`** (или используйте иконку в системном трее Windows). Если хоткей перехватывается другой программой, задайте `"CUA_HOTKEY": "ctrl+alt+f12"` в `env` файла `mcp_config.json`.
- **Включение / выключение плагина:** откройте `customization://computer-universal-access` в Antigravity Customizations.
- **Отключение только автопереключения фокуса (`hand-back`):** установите `"enabled": false` в `hooks.json`.
- **Лог действий:** `%LOCALAPPDATA%\computer-universal-access\logs\actions.log` (текст, буфер обмена, списки окон, `ui_tree` и аудио маскируются).
- **Интерактивный self-test на реальном экране (в обычном окне PowerShell, когда сервер не удерживает управление):**
  ```powershell
  cd <REPO_PATH>
  uv run cua-mcp selftest
  ```

---

## 3. Тестирование будущих проектов

После установки плагина **в любом новом проекте** агент уже видит `cua-computer`, глобальные правила `rules/AGENTS.md` и навык `testing-with-computer-access`.

### Рекомендуемый блок для `AGENTS.md` в десктопном проекте

```markdown
## GUI & Audio E2E Testing (`cua-computer`)

После изменений в UI/аудио проверяй приложение вживую через MCP `cua-computer` (обязательно используй skill `testing-with-computer-access`):
1. Запусти dev/release сборку приложения в фоне (`run_command` с `IsDaemon: true`).
2. Найди окно через `list_windows` и передавай его `window_id` как `target` во все действия ввода.
3. Работай через `ui_tree` + `click_element` и оконные скриншоты `screenshot(window=<window_id>, detail="high")`.
4. Для проверки звука, речи или эффектов используй `record_audio(duration_s=5.0, source="system")` + `read_file`.
5. По завершении закрой тестовое окно, восстанови буфер обмена и вызови `release_all`.
```

---

## 4. Разработка и тесты

```powershell
uv sync
uv run pytest
uv run ruff check src tests
```
