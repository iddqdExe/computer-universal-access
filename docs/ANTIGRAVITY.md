# Computer Universal Access — Интеграция с Google Antigravity

Эта ветка (`feat/antigravity`) адаптирует MCP-сервер `computer-universal-access` (`feat/windows-backend`) под среду **Google Antigravity** на Windows 11 (с полным сохранением совместимости с macOS и Claude Code) и подключает его глобально через систему плагинов Antigravity.

---

## 1. Как устроено подключение

Интеграция разделена на две части:

1. **Репозиторий и окружение MCP-сервера (`uv` + Python 3.13):**
   `C:\Users\Wurfila\.gemini\antigravity\scratch\computer-universal-access`
   - Точка входа: `.venv\Scripts\cua-mcp.exe`
   - Поддержка `CUA_SESSION_ID` для долгоживущего MCP-процесса Antigravity.
   - Двухпротокольный хук `cua-mcp hand-back --antigravity` (camelCase protojson `PreInvocation` / `PreToolUse` / `Stop`).
   - Расширенный поиск окна хост-приложения (`host_app_pid`) с поддержкой многопроцессной архитектуры Electron / Antigravity.

2. **Глобальный плагин Antigravity (активен во всех проектах по умолчанию):**
   `C:\Users\Wurfila\.gemini\config\plugins\computer-universal-access\`
   - `plugin.json` — манифест плагина (`customization://computer-universal-access`).
   - `mcp_config.json` — регистрирует MCP-сервер `cua-computer` (28 инструментов).
   - `hooks.json` — включает `hand-back` (автоматический возврат фокуса окну Antigravity в конце хода или при вопросе пользователю через `ask_question`, с обратным возвратом в тестируемое окно при продолжении работы).
   - `rules/AGENTS.md` — глобальные правила маршрутизации и безопасности (всегда активны).
   - `skills/testing-with-computer-access/SKILL.md` — подробный навык (runbook) по GUI/E2E-тестированию приложений в будущих проектах.

---

## 2. Управление и диагностика

- **Экстренная остановка агента:** нажмите **`Ctrl+Alt+Esc`** (или используйте иконку в системном трее Windows). Все зажатые клавиши/кнопки сразу отпускаются, а инструменты блокируются до вашего разрешения на `resume`.
- **Включение / выключение всего плагина в Antigravity:** откройте страницу плагина `customization://computer-universal-access` в разделе Customizations (переключение работает на лету без перезапуска).
- **Отключение только автопереключения фокуса (`hand-back`):** установите `"enabled": false` в `C:\Users\Wurfila\.gemini\config\plugins\computer-universal-access\hooks.json`.
- **Лог действий:** `%LOCALAPPDATA%\computer-universal-access\logs\actions.log` (вводимый текст, буфер обмена, списки окон и `ui_tree` маскируются — пишется только их размер).
- **Интерактивный self-test на реальном экране (запускать в обычном окне PowerShell, когда ни одна сессия не удерживает управление):**
  ```powershell
  cd C:\Users\Wurfila\.gemini\antigravity\scratch\computer-universal-access
  uv run cua-mcp selftest
  ```

---

## 3. Как тестировать и автоматизировать будущие проекты

Благодаря глобальному плагину **в любом новом проекте** агент уже видит MCP-сервер `cua-computer`, правила `rules/AGENTS.md` и навык `testing-with-computer-access`.

### Быстрый старт в любом проекте
Просто попросите агента в чате:
- *«Собери приложение, запусти его и протестируй основной сценарий через `cua-computer`»*
- *«Проверь вёрстку и кликабельность элементов нашего окна через `ui_tree` и оконный скриншот `detail="high"`»*
- *«Открой нативный диалог выбора файла в приложении и проверь импорт тестового файла»*

### Рекомендуемый шаблон для `AGENTS.md` в конкретном проекте
Если в будущем десктопном проекте (Electron, Tauri, WPF, WinUI, Qt, Flutter, Python GUI, игра) вы хотите закрепить стандартный сценарий GUI-проверки, добавьте в корень этого проекта небольшой блок в `AGENTS.md`:

```markdown
## GUI E2E Testing (`cua-computer`)

После изменений в UI проверяй приложение вживую через MCP `cua-computer` (обязательно используй skill `testing-with-computer-access`):
1. Запусти dev/release сборку приложения в фоне (`run_command` с `IsDaemon: true`).
2. Найди окно через `list_windows` и зафиксируй его `window_id` как `target` для всех действий ввода.
3. Работай в оконном режиме `screenshot(window=<window_id>, detail="high")` и предпочитай `ui_tree` + `click_element` слепым кликам по координатам.
4. По завершении теста закрой тестовое окно и останови фоновый процесс.
```

---

## 4. Обновление и разработка

```powershell
cd C:\Users\Wurfila\.gemini\antigravity\scratch\computer-universal-access
uv sync
uv run pytest
uv run ruff check src tests
```
