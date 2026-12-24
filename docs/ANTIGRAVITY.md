# Computer Universal Access — интеграция с Google Antigravity

MCP-сервер работает в **Google Antigravity** на Windows 11 так же, как в Claude Code. Для этого есть плагин Antigravity с правилами, навыком и хуками. На работу с Claude Code и на macOS он не влияет.

Нужна Antigravity CLI 1.5.22 или новее. До версии 1.5.8 хуки с кавычками в команде на Windows молча не запускались, а до 1.5.22 хук не отличает конец работы субагента от конца хода. По отзывам на форуме Google, в приложении и IDE хуки плагинов запускались не во всех версиях. Если окно Antigravity не возвращается само, проверьте это первым.

---

## 1. Установка

1. Поставьте сервер, как описано в README, раздел [Windows](../README.md#windows-in-testing), пункт Install.
2. Скопируйте плагин в папку глобальных плагинов. Те же команды обновляют его после `git pull`:

   ```powershell
   $plugin = "$HOME\.gemini\config\plugins\computer-universal-access"
   New-Item -ItemType Directory -Force $plugin | Out-Null
   Copy-Item -Recurse -Force C:\Tools\computer-universal-access\antigravity-plugin\* $plugin
   ```

3. Если сервер лежит не в `C:\Tools\computer-universal-access`, поправьте путь в скопированных файлах: одну строку в `mcp_config.json` и три в `hooks.json`. Обратная косая черта в JSON удваивается. Об ошибке в пути хука Antigravity не сообщает: её окно просто не будет возвращаться.
4. Начиная с CLI 1.6.2 плагин с хуками может ждать проверки. Откройте `/plugin`. Если стоит отметка `needs review`, просмотрите команды плагина и подтвердите их.
5. Начните новый чат и попросите агента вызвать `check_setup`. В каждой строке должно быть `granted`; `mode` до первого действия показывает `viewing`.

### Разрешения

По умолчанию Antigravity спрашивает разрешение на каждый вызов инструмента. Щелчок по карточке запроса выводит вперёд окно самой Antigravity, и `ui_tree` читает его, а не вашу программу. Поэтому на первой карточке расширьте разрешение до `mcp(<сервер>/*)`: оно действует до конца хода. Имя сервера возьмите с карточки. У сервера из плагина впереди стоит имя плагина: `computer-universal-access_cua-computer`.

### Один чат за раз

У всех чатов и субагентов Antigravity один сервер, одна мышь и общие id элементов из `ui_tree`. Второй чат не получит отказа, как второй сеанс Claude Code, и щелчок одного чата может попасть в программу другого. Давайте работу с компьютером только одному чату за раз.

---

## 2. Из чего состоит подключение

1. **MCP-сервер (`uv` + Python 3.13):**
   - Точка входа: `<папка сервера>\.venv\Scripts\cua-mcp.exe`
   - `CUA_SESSION_ID` в `mcp_config.json` связывает сервер с хуками. Не меняйте значение `antigravity`: хуки его не видят и ищут именно это имя, поэтому возврат окна перестанет работать.
   - Хук `cua-mcp hand-back --antigravity` для событий `PreInvocation`, `PreToolUse` и `Stop`.
   - Поиск окна Antigravity, даже если сервер запустил её процесс без окна.
   - Инструмент **`record_audio`**: запись системного звука (WASAPI Loopback, включая Voicemeeter) или микрофона в `.wav`. Агент слушает файл через `read_file`.

2. **Глобальный плагин Antigravity (`~/.gemini/config/plugins/computer-universal-access/`).** Шаблон лежит в папке [`antigravity-plugin/`](../antigravity-plugin/):
   - `plugin.json` — манифест плагина (`customization://computer-universal-access`).
   - `mcp_config.json` — регистрирует MCP-сервер `cua-computer`.
   - `hooks.json` — включает `hand-back`: окно Antigravity выходит вперёд в конце хода или на `ask_question`, а когда агент продолжает работу, возвращается тестируемое окно.
   - `rules/AGENTS.md` — глобальные правила маршрутизации и безопасности (всегда активны).
   - `skills/testing-with-computer-access/SKILL.md` — пошаговый навык для проверки приложений с окнами и звуком.

---

## 3. Управление и диагностика

- **Экстренная остановка агента:** нажмите **`Ctrl+Alt+Esc`** (или используйте значок в системном трее Windows). Если хоткей перехватывает другая программа, задайте `"CUA_HOTKEY": "ctrl+alt+f12"` в `env` файла `mcp_config.json`.
- **Передать компьютер другому агенту:** закройте Antigravity. После первого действия её сервер управляет компьютером, пока не завершится, поэтому закрыть чат мало.
- **Включить или выключить плагин:** откройте `customization://computer-universal-access` в Antigravity Customizations.
- **Отключить только возврат окна (`hand-back`):** поставьте `"enabled": false` в `hooks.json`.
- **Журнал действий:** `%LOCALAPPDATA%\computer-universal-access\logs\actions.log`. Текст, буфер обмена, списки окон, `ui_tree` и звук в него не попадают.
- **Записи звука:** `%TEMP%\cua-audio`. Файлы старше часа удаляются при запуске сервера и перед новой записью.
- **Самопроверка на настоящем экране:** закройте Antigravity и запустите в обычном окне PowerShell:
  ```powershell
  cd C:\Tools\computer-universal-access
  uv run cua-mcp selftest
  ```

---

## 4. Тестирование ваших проектов

После установки плагина агент в любом проекте видит `cua-computer`, правила `rules/AGENTS.md` и навык `testing-with-computer-access`.

### Рекомендуемый блок для `AGENTS.md` в десктопном проекте

```markdown
## GUI & Audio E2E Testing (`cua-computer`)

После изменений в UI/аудио проверяй приложение вживую через MCP `cua-computer` (обязательно используй skill `testing-with-computer-access`):
1. Готовую сборку запускай через `launch_app` с полным путём к exe, dev-сервер — в фоне через `run_command` с `IsDaemon: true`.
2. Найди окно через `list_windows` и передавай его `window_id` как `target` во все действия ввода.
3. Работай через `ui_tree` + `click_element` и оконные скриншоты `screenshot(window=<window_id>, detail="high")`.
4. Звук записывай с моего согласия: `record_audio(duration_s=5.0, source="system")` + `read_file`. Запись слышит только то, что играет во время вызова, и не слышит звук твоего собственного клика.
5. По завершении закрой тестовое окно и вызови `release_all`.
```

---

## 5. Разработка и тесты

```powershell
uv sync
uv run pytest
uv run ruff check src tests
```
