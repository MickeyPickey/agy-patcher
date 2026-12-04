# Antigravity Patcher v1.7.0

[Русский](#русский) | [English](#english)

---

<a name="русский"></a>
## Русский

Патчер для **Antigravity** (Desktop, IDE, CLI): снимает региональные ограничения, изолирует прокси (`AGY_U_PROXY`), обходит истекший локальный TLS-сертификат и автоматически перепатчивает приложения после обновлений.

> [!NOTE]
> Для работы Antigravity по-прежнему нужен рабочий прокси (`AGY_U_PROXY` / `HTTPS_PROXY`) или VPN.

### 1. Установка и запуск

**Windows (PowerShell):**
```powershell
irm https://raw.githubusercontent.com/MickeyPickey/agy-patcher/main/run.ps1 | iex
```

**Linux / Termux / PRoot (Bash):**
```bash
curl -fsSL https://raw.githubusercontent.com/MickeyPickey/agy-patcher/main/run.sh | bash
```

### 2. Быстрая настройка в меню (TUI)

Локальный `patch.bat` запускает расположенный рядом `patcher.py`, если установлен Python; `patch.sh` запускает его через Python 3. Установленная команда проверяет последний опубликованный релиз и использует сохранённую копию при отсутствии сети. В Windows при отсутствии Python используется EXE из релиза.

Навигация: `↑`/`↓`, раскрыть или свернуть приложение: `→`/`←`, обновить статусы: `R`, выход: `Q`.

1. **Прокси (если нет VPN в TUN-режиме):** задайте адрес `AGY_U_PROXY` для backend и при необходимости настройте `HTTPS_PROXY` для входа и интерфейса.
2. **Патчи:** раскройте приложение и выберите патчи через `Space` или `Enter`. Нажмите `Enter` на строке приложения, чтобы применить выбранный набор. Если набор уже применён, `Enter` откатит его. `U` откатывает все патчи этого приложения независимо от чекбоксов.
3. **Авто-патчинг после обновлений:** включите `Auto-Patch Watchdog` (и `Patch notifications` по желанию). Он восстанавливает выбранные патчи, включая `Keep backend` для совместимых расширений.
4. **Если чат не отвечает из-за TLS (`certificate has expired`):** включите `NODE_TLS_REJECT_UNAUTHORIZED`.

### Основные команды CLI

```bash
agy-patcher                  # Открыть меню (TUI)
agy-patcher --status         # Статус патчей, прокси и вотчдога
agy-patcher --patch          # Пропатчить все
agy-patcher --unpatch        # Откатить все
agy-patcher --enable-auto    # Включить авто-патчинг после обновлений
agy-patcher --disable-auto   # Отключить авто-патчинг
agy-patcher --watch-log      # Лог и статус вотчдога
agy-patcher --update         # Обновить agy-patcher
agy-patcher --uninstall      # Удалить из системы
```

---

<a name="english"></a>
## English

Lightweight patcher for **Antigravity** (Desktop, IDE, CLI): unlocks regional restrictions, isolates proxy routing (`AGY_U_PROXY`), bypasses expired local TLS certificates, and automatically re-patches apps after updates.

> [!NOTE]
> You still need a working proxy (`AGY_U_PROXY` / `HTTPS_PROXY`) or active VPN for Antigravity to connect.

### 1. Install & Run

**Windows (PowerShell):**
```powershell
irm https://raw.githubusercontent.com/MickeyPickey/agy-patcher/main/run.ps1 | iex
```

**Linux / Termux / PRoot (Bash):**
```bash
curl -fsSL https://raw.githubusercontent.com/MickeyPickey/agy-patcher/main/run.sh | bash
```

### 2. Quick Setup (TUI)

The local `patch.bat` runs the adjacent `patcher.py` when Python is available; `patch.sh` runs it using Python 3. The installed command checks the latest published release and uses its cached copy when offline. On Windows, the release executable is used if Python is unavailable.

Controls: `↑`/`↓` navigate, `→`/`←` expand or collapse an app, `R` refresh, `Q` quit.

1. **Proxy (if not using TUN VPN):** set the `AGY_U_PROXY` address for the backend and configure `HTTPS_PROXY` for sign-in and the UI if needed.
2. **Patches:** expand an app and use `Space` or `Enter` to select patches. Press `Enter` on the app row to apply the selected set or revert it if it is already applied. Press `U` to revert all patches for the app regardless of checkbox selection.
3. **Auto-patch updates:** enable `Auto-Patch Watchdog` and optionally `Patch notifications`. The watchdog restores selected patches, including `Keep backend` for compatible extensions.
4. **Expired local TLS (`certificate has expired`):** enable `NODE_TLS_REJECT_UNAUTHORIZED`.

### Essential CLI Commands

```bash
agy-patcher                  # Open interactive menu (TUI)
agy-patcher --status         # Show patch, proxy, and watchdog status
agy-patcher --patch          # Patch all
agy-patcher --unpatch        # Revert all
agy-patcher --enable-auto    # Enable auto-patching after updates
agy-patcher --disable-auto   # Disable auto-patching
agy-patcher --watch-log      # Show watchdog status and recent log
agy-patcher --update         # Update agy-patcher
agy-patcher --uninstall      # Uninstall completely
```

## Additional machine-code patches

The application menu provides independent region, proxy, and optional machine-code selections. The machine-code patch is disabled by default and supports only recognized binary signatures. An unsupported or ambiguous signature is left unchanged. To explicitly select patches from the CLI, use, for example:

```bash
agy-patcher --patch --target cli --patches region machine
agy-patcher --unpatch --target cli --patches machine
```

Machine-code rollback requires the matching local patch journal in the patcher's state directory; do not delete it while the patch is active.

Machine-code signatures are adapted from [AvenCores Open AG Patcher](https://github.com/trustybird/AvenCores-open-antigravity-patcher) at commit `b59258fbc2f4c397e3b752c5a9033b5185bd9641`. This project is distributed under [GPL-3.0](LICENSE).
