# Antigravity Patcher v1.6.3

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

Навигация: `↑`/`↓`, переключить: `Space`/`Enter`, выход: `Q`.

1. **Прокси (если нет VPN в TUN-режиме):** включите `AGY_U_PROXY` (для бекенда) и при необходимости `HTTPS_PROXY` (для входа и UI).
2. **Патч:** выберите `Patch All Detected Applications` (или нужные приложения по отдельности).
3. **Авто-патчинг после обновлений:** включите `Auto-Patch Watchdog` (и `Watch Notifications` по желанию).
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

Controls: `↑`/`↓` navigate, `Space`/`Enter` toggle, `Q` quit.

1. **Proxy (if not using TUN VPN):** enable `AGY_U_PROXY` (backend) and `HTTPS_PROXY` (sign-in / Electron UI) if needed.
2. **Patch:** select `Patch All Detected Applications` (or toggle apps individually).
3. **Auto-patch updates:** enable `Auto-Patch Watchdog` (and `Watch Notifications` if desired).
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
