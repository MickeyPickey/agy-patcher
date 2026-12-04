#!/usr/bin/env python3
"""
Antigravity Lightweight Patcher & Proxy Manager.

Interactive Terminal UI (TUI) and CLI tool to:
1. Bypass regional restrictions ('ineligible' -> 'inexigible').
2. Isolate proxy lookups ('https_proxy' -> 'AGY_U_PROXY').
3. Configure independent AGY_U_PROXY and HTTPS_PROXY environment variables.
"""

import argparse
import ctypes
import contextlib
import functools
import ctypes.util
import datetime
import errno
import hashlib
import json
import os
import platform
import re
import select
import subprocess
import shutil
import struct
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

__version__ = "1.7.0"

# Byte signatures (Exact length match is mandatory)
SIG_REGION_FROM = b"ineligible"   # 10 bytes
SIG_REGION_TO = b"inexigible"     # 10 bytes

SIG_PROXY_FROM = b"https_proxy"    # 11 bytes
SIG_PROXY_TO = b"AGY_U_PROXY"      # 11 bytes

# Known alternative/legacy proxy names
KNOWN_ALT_PROXIES = [
    b"AG_LS_PROXY",                # 11 bytes (used by antigravity-upstream / AGUnlocker)
]

DEFAULT_PROXY_URL = "http://127.0.0.1:10808"
ENV_VAR_AG = "AGY_U_PROXY"
ENV_VAR_HTTPS = "HTTPS_PROXY"
ENV_VAR_NODE_TLS = "NODE_TLS_REJECT_UNAUTHORIZED"

GITHUB_REPO = os.environ.get("AGY_REPO", "MickeyPickey/agy-patcher")
GITHUB_BRANCH = os.environ.get("AGY_BRANCH", "main")

LOCKED_PROCESSES_WIN = [
    "language_server.exe",
    "language_server_windows_x64.exe",
    "agy.exe",
]


class AppCategory:
    DESKTOP = "Antigravity (Desktop)"
    IDE = "Antigravity IDE"
    CLI = "Antigravity CLI (agy)"
    VSCODE_EXTENSION = "VS Code extension"
    IDE_EXTENSION = "Antigravity IDE extension"


ALL_CATEGORIES = [
    AppCategory.DESKTOP,
    AppCategory.IDE,
    AppCategory.CLI,
]
EXTENSION_CATEGORIES = (AppCategory.VSCODE_EXTENSION, AppCategory.IDE_EXTENSION)


def is_windows() -> bool:
    return platform.system() == "Windows"


# ============================================================================
# ANSI Color & Console Support
# ============================================================================

def enable_virtual_terminal():
    """Enable VT100 / ANSI escape processing on Windows consoles and set UTF-8 codepage."""
    if is_windows():
        try:
            kernel32 = ctypes.windll.kernel32
            # Set console codepage to UTF-8
            kernel32.SetConsoleOutputCP(65001)
            kernel32.SetConsoleCP(65001)

            # Try GetStdHandle first
            for handle_id in (-11, -12):
                h = kernel32.GetStdHandle(handle_id)
                mode = ctypes.c_ulong()
                if kernel32.GetConsoleMode(h, ctypes.byref(mode)):
                    kernel32.SetConsoleMode(h, mode.value | 0x0004 | 0x0008)

            # Also open CONOUT$ directly to ensure mode is applied
            h_conout = kernel32.CreateFileW("CONOUT$", 0xC0000000, 3, None, 3, 0, None)
            if h_conout != -1:
                mode = ctypes.c_ulong()
                if kernel32.GetConsoleMode(h_conout, ctypes.byref(mode)):
                    kernel32.SetConsoleMode(h_conout, mode.value | 0x0004 | 0x0008)
                kernel32.CloseHandle(h_conout)
        except Exception:
            pass


if is_windows():
    class COORD(ctypes.Structure):
        _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]

    class CONSOLE_CURSOR_INFO(ctypes.Structure):
        _fields_ = [("dwSize", ctypes.c_ulong), ("bVisible", ctypes.c_bool)]


def set_cursor_visible(visible: bool):
    """Show or hide console cursor to eliminate visual cursor flicker."""
    if is_windows():
        try:
            kernel32 = ctypes.windll.kernel32
            h = kernel32.GetStdHandle(-11)
            cci = CONSOLE_CURSOR_INFO()
            if kernel32.GetConsoleCursorInfo(h, ctypes.byref(cci)):
                cci.bVisible = visible
                kernel32.SetConsoleCursorInfo(h, ctypes.byref(cci))
                return
        except Exception:
            pass
    sys.stdout.write("\033[?25h" if visible else "\033[?25l")
    sys.stdout.flush()


def move_cursor_home():
    """Move cursor to top-left (1,1) of visible viewport."""
    sys.stdout.write("\033[H")
    sys.stdout.flush()


def clear_screen():
    """Clear terminal viewport and move cursor home."""
    sys.stdout.write("\033[H\033[2J")
    sys.stdout.flush()


def enter_alternate_screen():
    """Switch to alternate terminal screen buffer and hide cursor."""
    sys.stdout.write("\033[?1049h\033[H\033[2J\033[?25l")
    sys.stdout.flush()


def leave_alternate_screen():
    """Restore main terminal screen buffer and show cursor."""
    sys.stdout.write("\033[?1049l\033[?25h")
    sys.stdout.flush()


enable_virtual_terminal()


class Colors:
    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    GRAY = "\033[90m"
    RED = "\033[91m"
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    BLUE = "\033[94m"
    MAGENTA = "\033[95m"
    CYAN = "\033[96m"
    WHITE = "\033[97m"

    # Unified status badges (Clean ASCII - no emojis or unicode glyphs)
    BADGE_ENABLED = f"{GREEN}[Enabled]{RESET}"
    BADGE_DISABLED = f"{GRAY}[Disabled]{RESET}"
    BADGE_PARTIAL = f"{YELLOW}[Partial]{RESET}"
    BADGE_SCANNING = f"{YELLOW}[Scanning]{RESET}"
    BADGE_NOT_FOUND = f"{RED}[Not Found]{RESET}"
    BADGE_ERROR = f"{RED}[Error]{RESET}"


SPINNER_FRAMES = ("|", "/", "-", "\\")


def _format_size(num_bytes: int) -> str:
    """Format byte size into human-readable string (e.g., 212.8 MB)."""
    val = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if val < 1024.0 or unit == "GB":
            return f"{int(val)} B" if unit == "B" else f"{val:.1f} {unit}"
        val /= 1024.0
    return f"{val:.1f} GB"


class CliSpinner:
    """Lightweight animated ASCII spinner for CLI operations."""
    def __init__(self, initial_msg: str = "Working..."):
        self.msg = initial_msg
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._is_tty = sys.stdout.isatty()
        self._lock = threading.Lock()

    def update(self, msg: str) -> None:
        with self._lock:
            self.msg = msg

    def _spin(self) -> None:
        idx = 0
        while not self._stop_event.is_set():
            frame = SPINNER_FRAMES[idx % len(SPINNER_FRAMES)]
            with self._lock:
                cur_msg = self.msg
            sys.stdout.write(f"\r  {Colors.CYAN}[{frame}]{Colors.RESET} {cur_msg}\033[K")
            sys.stdout.flush()
            idx += 1
            self._stop_event.wait(0.08)

    def start(self) -> "CliSpinner":
        if self._is_tty:
            set_cursor_visible(False)
            self._thread = threading.Thread(target=self._spin, daemon=True)
            self._thread.start()
        return self

    def finish(self, done_msg: Optional[str] = None, ok: bool = True) -> None:
        if not self._is_tty:
            return
        self._stop_event.set()
        if self._thread:
            self._thread.join()
        if done_msg:
            badge = f"{Colors.GREEN}[OK]{Colors.RESET}" if ok else f"{Colors.RED}[!]{Colors.RESET}"
            sys.stdout.write(f"\r  {badge} {done_msg}\033[K")
            sys.stdout.flush()
            time.sleep(0.5)
        sys.stdout.write("\r\033[K")
        sys.stdout.flush()
        set_cursor_visible(True)


# ============================================================================
# Keyboard Input Handler (Windows Win32 Console API / msvcrt / Linux termios)
# ============================================================================

LAYOUT_HOTKEY_MAP: Dict[str, str] = {
    # Cyrillic (Russian, Ukrainian, Belarusian, Bulgarian, Serbian)
    "й": "QUIT", "Й": "QUIT",
    "ц": "UP",   "Ц": "UP",
    "ы": "DOWN", "Ы": "DOWN",
    "і": "DOWN", "І": "DOWN",
    "о": "DOWN", "О": "DOWN",
    "л": "UP",   "Л": "UP",
    "к": "REFRESH", "К": "REFRESH",

    # Greek
    "θ": "QUIT", "Θ": "QUIT", ";": "QUIT",
    "ς": "UP",   "Σ": "UP",
    "σ": "DOWN",
    "ξ": "DOWN", "Ξ": "DOWN",
    "κ": "UP",   "Κ": "UP",

    # Hebrew
    "/": "QUIT",
    "'": "UP",
    "ד": "DOWN",
    "ח": "DOWN",
    "ל": "UP",

    # Arabic
    "ض": "QUIT",
    "ص": "UP",
    "س": "DOWN",
    "ت": "DOWN",
    "ن": "UP",
}

if is_windows():
    from ctypes import wintypes

    class KEY_EVENT_RECORD(ctypes.Structure):
        _fields_ = [
            ("bKeyDown", wintypes.BOOL),
            ("wRepeatCount", wintypes.WORD),
            ("wVirtualKeyCode", wintypes.WORD),
            ("wVirtualScanCode", wintypes.WORD),
            ("uChar", wintypes.WCHAR),
            ("dwControlKeyState", wintypes.DWORD),
        ]

    class _INPUT_RECORD_UNION(ctypes.Union):
        _fields_ = [
            ("KeyEvent", KEY_EVENT_RECORD),
            ("RawData", ctypes.c_byte * 16),
        ]

    class INPUT_RECORD(ctypes.Structure):
        _fields_ = [
            ("EventType", wintypes.WORD),
            ("Event", _INPUT_RECORD_UNION),
        ]


def ensure_interactive_stdin() -> bool:
    """Ensure sys.stdin is connected to an interactive terminal (reopens /dev/tty if piped)."""
    if sys.stdin.isatty():
        return True
    if not is_windows():
        try:
            sys.stdin = open("/dev/tty", "r", encoding="utf-8", errors="ignore")
            return sys.stdin.isatty()
        except Exception:
            return False
    return False


class KeyReader:
    def __init__(self):
        self.is_win = is_windows()
        self.h_conin = None
        if self.is_win:
            try:
                kernel32 = ctypes.windll.kernel32
                # Open CONIN$ to read raw input records directly even if stdin is redirected
                h = kernel32.CreateFileW("CONIN$", 0xC0000000, 3, None, 3, 0, None)
                if h != -1:
                    self.h_conin = h
            except Exception:
                self.h_conin = None
        else:
            import select
            import termios
            import tty
            self.select = select
            self.termios = termios
            self.tty = tty
            ensure_interactive_stdin()

    def __del__(self):
        if getattr(self, "h_conin", None) is not None and self.h_conin != -1:
            try:
                ctypes.windll.kernel32.CloseHandle(self.h_conin)
            except Exception:
                pass

    def flush(self):
        """Flush unread input events from console buffer before prompts."""
        if self.is_win and getattr(self, "h_conin", None) is not None and self.h_conin != -1:
            try:
                ctypes.windll.kernel32.FlushConsoleInputBuffer(self.h_conin)
            except Exception:
                pass

    def read_key(self, timeout: Optional[float] = None) -> str:
        """Read a single key or key sequence (handles arrow keys, layout independence)."""
        if self.is_win:
            if self.h_conin is not None and self.h_conin != -1:
                kernel32 = ctypes.windll.kernel32
                record = INPUT_RECORD()
                records_read = wintypes.DWORD()
                # Standalone modifier keys to ignore on keydown
                MODIFIER_VKS = {0x10, 0x11, 0x12, 0x14, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5}

                while True:
                    if timeout is not None:
                        ready = kernel32.WaitForSingleObject(wintypes.HANDLE(self.h_conin), int(timeout * 1000))
                        if ready == 258:  # WAIT_TIMEOUT
                            return ""
                        if ready != 0:
                            break
                    ok = kernel32.ReadConsoleInputW(
                        self.h_conin,
                        ctypes.byref(record),
                        1,
                        ctypes.byref(records_read),
                    )
                    if not ok or records_read.value == 0:
                        break
                    if record.EventType != 0x0001:  # KEY_EVENT only
                        continue
                    key_ev = record.Event.KeyEvent
                    if not key_ev.bKeyDown:
                        continue

                    vk = key_ev.wVirtualKeyCode
                    sc = key_ev.wVirtualScanCode
                    char = key_ev.uChar
                    ctrl = key_ev.dwControlKeyState

                    # Ignore standalone modifier keys (Shift, Ctrl, Alt, CapsLock, Win)
                    if vk in MODIFIER_VKS:
                        continue

                    # Ctrl+C
                    if (ctrl & 0x000C) and (vk == 0x43 or char == "\x03"):
                        raise KeyboardInterrupt

                    # Quit: Esc (VK 0x1B, SC 0x01) or Q (VK 0x51, SC 0x10)
                    if vk in (0x1B, 0x51) or sc in (0x01, 0x10):
                        return "QUIT"

                    # Up: Arrow Up (VK 0x26), W (VK 0x57, SC 0x11), K (VK 0x4B, SC 0x25)
                    if vk in (0x26, 0x57, 0x4B) or sc in (0x11, 0x25):
                        return "UP"

                    # Down: Arrow Down (VK 0x28), S (VK 0x53, SC 0x1F), J (VK 0x4A, SC 0x24)
                    if vk in (0x28, 0x53, 0x4A) or sc in (0x1F, 0x24):
                        return "DOWN"

                    # Left / Right
                    if vk == 0x25:
                        return "LEFT"
                    if vk == 0x27:
                        return "RIGHT"

                    if vk == 0x52:  # R
                        return "REFRESH"

                    # Enter: VK 0x0D, SC 0x1C
                    if vk == 0x0D or sc == 0x1C or char in ("\r", "\n"):
                        return "ENTER"

                    # Space: VK 0x20, SC 0x39
                    if vk == 0x20 or sc == 0x39 or char == " ":
                        return "SPACE"

                    # Non-English layout character dictionary fallback
                    if char in LAYOUT_HOTKEY_MAP:
                        return LAYOUT_HOTKEY_MAP[char]

                    if char:
                        return char

            # Fallback to msvcrt if CONIN$ reading fails (e.g. mintty / Git Bash)
            import msvcrt
            if timeout is not None:
                deadline = time.monotonic() + timeout
                while not msvcrt.kbhit():
                    if time.monotonic() >= deadline:
                        return ""
                    time.sleep(0.01)
            ch = msvcrt.getwch()
            if ch in ("\x00", "\xe0"):
                sub = msvcrt.getwch()
                if sub == "H":
                    return "UP"
                elif sub == "P":
                    return "DOWN"
                elif sub == "K":
                    return "LEFT"
                elif sub == "M":
                    return "RIGHT"
                return "SPECIAL"
            elif ch in ("\r", "\n"):
                return "ENTER"
            elif ch == " ":
                return "SPACE"
            elif ch in ("\x1b", "q", "Q"):
                return "QUIT"
            elif ch == "\x03":
                raise KeyboardInterrupt
            return LAYOUT_HOTKEY_MAP.get(ch, ch)
        else:
            fd = sys.stdin.fileno()
            old_settings = self.termios.tcgetattr(fd)
            try:
                self.tty.setcbreak(fd)
                if timeout is not None and not self.select.select([fd], [], [], timeout)[0]:
                    return ""
                b = os.read(fd, 1)
                if not b:
                    return "QUIT"

                # Multi-byte UTF-8 character decode support
                b0 = b[0]
                extra_bytes = 0
                if (b0 & 0xE0) == 0xC0:
                    extra_bytes = 1
                elif (b0 & 0xF0) == 0xE0:
                    extra_bytes = 2
                elif (b0 & 0xF8) == 0xF0:
                    extra_bytes = 3

                if extra_bytes > 0:
                    b += os.read(fd, extra_bytes)

                ch = b.decode("utf-8", errors="ignore")
                if ch == "\x1b":
                    # Non-blocking check on raw fd for arrow key escape sequence vs standalone ESC.
                    # Must use os.read(fd, ...) rather than sys.stdin.read(1) because Python's
                    # buffered stdin slurps the entire multi-byte sequence from the kernel buffer at once,
                    # leaving fd empty for select().
                    if self.select.select([fd], [], [], 0.05)[0]:
                        seq1 = os.read(fd, 1).decode("utf-8", errors="ignore")
                        if seq1 in ("[", "O") and self.select.select([fd], [], [], 0.05)[0]:
                            seq2 = os.read(fd, 1).decode("utf-8", errors="ignore")
                            if seq2 == "A":
                                return "UP"
                            elif seq2 == "B":
                                return "DOWN"
                            elif seq2 == "C":
                                return "RIGHT"
                            elif seq2 == "D":
                                return "LEFT"
                        # Drain any remaining bytes of an unhandled escape sequence (e.g. PgUp/PgDn)
                        while self.select.select([fd], [], [], 0.01)[0]:
                            os.read(fd, 1)
                        return "SPECIAL"
                    return "QUIT"
                elif ch in ("\n", "\r"):
                    return "ENTER"
                elif ch == " ":
                    return "SPACE"
                elif ch in ("q", "Q"):
                    return "QUIT"
                elif ch == "\x03":
                    raise KeyboardInterrupt
                return LAYOUT_HOTKEY_MAP.get(ch, ch)
            finally:
                self.termios.tcsetattr(fd, self.termios.TCSADRAIN, old_settings)


# ============================================================================
# Environment Variable Management
# ============================================================================

def _get_linux_home_dirs() -> List[Path]:
    """Return active user home directory plus Termux/PRoot shared home if present."""
    homes: List[Path] = [Path.home()]
    for extra in (Path("/data/data/com.termux/files/home"), Path("/root")):
        try:
            if extra.exists() and extra.is_dir() and extra not in homes:
                homes.append(extra)
        except Exception:
            pass
    return homes


def _ensure_shell_sources_env_conf(home: Path) -> None:
    """Ensure shell startup files load ~/.config/environment.d/agy-patcher.conf on non-systemd setups."""
    marker = "# agy-patcher environment loader"
    snippet = (
        f"\n{marker}\n"
        'if [ -f "$HOME/.config/environment.d/agy-patcher.conf" ]; then\n'
        '    set -a; . "$HOME/.config/environment.d/agy-patcher.conf"; set +a\n'
        "fi\n"
    )
    for rc_name in (".bashrc", ".zshrc"):
        rc_path = home / rc_name
        try:
            if rc_path.is_file() and not rc_path.is_symlink():
                content = rc_path.read_text(encoding="utf-8", errors="ignore")
                if "agy-patcher.conf" not in content:
                    rc_path.write_text(content.rstrip() + "\n" + snippet, encoding="utf-8")
        except Exception:
            pass


def set_env_var(name: str, value: Optional[str], progress_cb: Optional[Callable[[str], None]] = None) -> bool:
    """Set or remove persistent user environment variable across Windows/Linux."""
    if progress_cb:
        action = "Removing" if value is None else "Setting"
        progress_cb(f"{action} {name} in user environment...")

    target_vars = [name]
    if name == ENV_VAR_HTTPS:
        target_vars.append("HTTP_PROXY")


    for v_name in target_vars:
        if value is None:
            os.environ.pop(v_name, None)
        else:
            os.environ[v_name] = value

    if is_windows():
        import winreg

        reg_path = r"Environment"
        try:
            access = winreg.KEY_SET_VALUE if value is not None else (winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE)
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path, 0, access) as key:
                for v_name in target_vars:
                    if value is None:
                        try:
                            winreg.DeleteValue(key, v_name)
                        except FileNotFoundError:
                            pass
                    else:
                        winreg.SetValueEx(key, v_name, 0, winreg.REG_SZ, value)

            if progress_cb:
                progress_cb(f"Broadcasting environment update ({name})...")

            # Broadcast WM_SETTINGCHANGE
            HWND_BROADCAST = 0xFFFF
            WM_SETTINGCHANGE = 0x001A
            SMTO_ABORTIFHUNG = 0x0002
            result = ctypes.c_ulong()
            ctypes.windll.user32.SendMessageTimeoutW(
                HWND_BROADCAST,
                WM_SETTINGCHANGE,
                0,
                "Environment",
                SMTO_ABORTIFHUNG,
                3000,
                ctypes.byref(result)
            )
            return True
        except Exception:
            if progress_cb:
                progress_cb(f"Applying {name} via PowerShell fallback...")
            # Fallback to PowerShell
            all_ok = True
            for v_name in target_vars:
                ps_cmd = (
                    f"[Environment]::SetEnvironmentVariable('{v_name}', $null, 'User')"
                    if value is None
                    else f"[Environment]::SetEnvironmentVariable('{v_name}', '{value}', 'User')"
                )
                res = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", ps_cmd],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False
                )
                if res.returncode != 0:
                    all_ok = False
            return all_ok
    else:
        # Linux: write drop-in to ~/.config/environment.d, hook shell rc, and apply via systemctl if available
        try:
            for home in _get_linux_home_dirs():
                env_d = home / ".config" / "environment.d"
                conf_file = env_d / "agy-patcher.conf"
                for v_name in target_vars:
                    if value is None:
                        if conf_file.exists():
                            lines = conf_file.read_text(encoding="utf-8").splitlines()
                            new_lines = [l for l in lines if not l.startswith(f"{v_name}=")]
                            if new_lines:
                                conf_file.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
                            else:
                                conf_file.unlink()
                    else:
                        env_d.mkdir(parents=True, exist_ok=True)
                        existing = ""
                        if conf_file.exists():
                            lines = [l for l in conf_file.read_text(encoding="utf-8").splitlines() if not l.startswith(f"{v_name}=")]
                            existing = "\n".join(lines).strip()
                        new_content = f"{v_name}={value}\n"
                        if existing:
                            new_content = existing + "\n" + new_content
                        conf_file.write_text(new_content, encoding="utf-8")
                        _ensure_shell_sources_env_conf(home)

            if progress_cb:
                progress_cb(f"Syncing {name} with systemd user environment...")
            try:
                for v_name in target_vars:
                    if value is None:
                        subprocess.run(
                            ["systemctl", "--user", "unset-environment", v_name],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            check=False
                        )
                    else:
                        subprocess.run(
                            ["systemctl", "--user", "set-environment", f"{v_name}={value}"],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            check=False
                        )
            except FileNotFoundError:
                pass
            return True
        except Exception:
            return False


def get_current_env_var(name: str) -> Optional[str]:
    """Retrieve the current value of the user environment variable."""
    if is_windows():
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment", 0, winreg.KEY_READ) as key:
                val, _ = winreg.QueryValueEx(key, name)
                return str(val).strip()
        except FileNotFoundError:
            return None
        except Exception:
            return os.environ.get(name)
    else:
        for home in _get_linux_home_dirs():
            conf_file = home / ".config" / "environment.d" / "agy-patcher.conf"
            if conf_file.is_file():
                try:
                    for line in conf_file.read_text(encoding="utf-8").splitlines():
                        if line.startswith(f"{name}="):
                            return line.split("=", 1)[1].strip()
                except Exception:
                    pass
        return os.environ.get(name)


# ============================================================================
# Configuration, Logging & Desktop Notifications
# ============================================================================

WATCH_LOG_MAX_BYTES = 1024 * 1024  # 1 MB
WIN_TASK_NAME = "AgyPatcherAutoWatch"
SYSTEMD_SERVICE_NAME = "agy-patcher-watch.service"


def get_state_dir() -> Path:
    """Return cross-platform state/config directory for agy-patcher."""
    if is_windows():
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "agy-patcher"
    xdg_state = os.environ.get("XDG_STATE_HOME")
    if xdg_state:
        return Path(xdg_state) / "agy-patcher"
    return Path.home() / ".local" / "state" / "agy-patcher"


def get_config_path() -> Path:
    return get_state_dir() / "config.json"


def get_pid_path() -> Path:
    return get_state_dir() / "watch.pid"


def get_log_path() -> Path:
    return get_state_dir() / "watch.log"


def load_config() -> Dict[str, Any]:
    """Load persisted patcher configuration with safe defaults."""
    defaults: Dict[str, Any] = {
        "auto_patch": False,
        "notifications": True,
        "custom_paths": {},
        "patch_selections": {},
    }
    cfg_path = get_config_path()
    try:
        if cfg_path.is_file():
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                selections = raw.get("patch_selections", {})
                if isinstance(selections, dict):
                    defaults["patch_selections"] = {k: v for k, v in selections.items() if isinstance(k, str) and isinstance(v, dict)}
                defaults["auto_patch"] = bool(raw.get("auto_patch", False))
                defaults["notifications"] = bool(raw.get("notifications", True))
                cp = raw.get("custom_paths", {})
                if isinstance(cp, dict):
                    defaults["custom_paths"] = {
                        str(k): str(v) for k, v in cp.items() if isinstance(k, str) and isinstance(v, str)
                    }
    except Exception:
        pass
    return defaults


def save_config(cfg: Dict[str, Any]) -> bool:
    """Atomically persist configuration to disk."""
    cfg_path = get_config_path()
    try:
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = cfg_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        os.replace(tmp, cfg_path)
        return True
    except Exception:
        return False


def _watch_log(msg: str, echo: bool = False) -> None:
    """Append timestamped line to rotating watch.log (capped at ~1 MB)."""
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    if echo:
        try:
            print(line, flush=True)
        except Exception:
            pass
    log_path = get_log_path()
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        if log_path.exists() and log_path.stat().st_size >= WATCH_LOG_MAX_BYTES:
            bak = log_path.with_suffix(".log.1")
            try:
                if bak.exists():
                    bak.unlink()
                os.replace(log_path, bak)
            except Exception:
                pass
        with log_path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def send_notification(title: str, message: str) -> None:
    """Send a best-effort, non-blocking OS notification if notifications are enabled."""
    if not load_config().get("notifications", True):
        return
    try:
        if is_windows():
            safe_t = title.replace("'", "''").replace('"', "")
            safe_m = message.replace("'", "''").replace('"', "")
            ps = (
                "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
                "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null;"
                f"$xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
                f"$texts = $xml.GetElementsByTagName('text');"
                f"$texts.Item(0).AppendChild($xml.CreateTextNode('{safe_t}')) > $null;"
                f"$texts.Item(1).AppendChild($xml.CreateTextNode('{safe_m}')) > $null;"
                "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml);"
                "$appId = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
                "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show($toast);"
            )
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            subprocess.Popen(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                creationflags=creation_flags,
            )
        else:
            termux_notify = shutil.which("termux-notification") or (
                "/data/data/com.termux/files/usr/bin/termux-notification"
                if Path("/data/data/com.termux/files/usr/bin/termux-notification").exists()
                else None
            )
            if termux_notify:
                subprocess.Popen(
                    [termux_notify, "--title", title, "--content", message],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                )
                return
            notify_send = shutil.which("notify-send")
            if notify_send:
                subprocess.Popen(
                    [notify_send, "-a", "Antigravity Patcher", title, message],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                )
    except Exception:
        pass


# ============================================================================
# Installation & Self-Management
# ============================================================================

def parse_version(v: str) -> Tuple[int, ...]:
    """Parse version string like '1.4.3' or 'v1.4.3' into a tuple of ints."""
    nums = re.findall(r"\d+", v)
    return tuple(int(n) for n in nums) if nums else (0,)


def fetch_remote_info() -> Tuple[Optional[str], Optional[str]]:
    """Fetch the script belonging to the latest published GitHub release."""
    try:
        api = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
        req = urllib.request.Request(api, headers={"User-Agent": "agy-patcher"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            tag = json.load(resp).get("tag_name", "")
        if not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
            return None, None
        url = f"https://raw.githubusercontent.com/{GITHUB_REPO}/{tag}/patcher.py?cb={int(time.time())}"
        req = urllib.request.Request(url, headers={"User-Agent": "agy-patcher"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            content = resp.read().decode("utf-8", errors="replace")
            m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', content)
            if m and m.group(1) == tag[1:]:
                return m.group(1), content
    except Exception:
        pass
    return None, None


def self_update() -> bool:
    """Update agy-patcher in-place to the latest version."""
    sp = CliSpinner("Checking for updates...").start()
    remote_ver, remote_content = fetch_remote_info()
    if not remote_ver:
        sp.finish("Failed to check for updates (could not reach GitHub).", ok=False)
        print("[-] Could not retrieve latest version from GitHub.")
        return False

    cur_v = parse_version(__version__)
    rem_v = parse_version(remote_ver)

    if rem_v <= cur_v:
        sp.finish(f"Up to date (v{__version__}).", ok=True)
        print(f"[+] agy-patcher is already up to date (v{__version__}).")
        return True

    sp.finish(f"Found new version: v{remote_ver}", ok=True)
    print(f"[*] Updating agy-patcher: v{__version__} -> v{remote_ver}...")

    is_frozen_win = is_windows() and getattr(sys, "frozen", False)
    was_watching = get_watcher_pid() is not None
    if was_watching:
        stop_watcher()

    if is_frozen_win:
        exe_path = Path(sys.executable).resolve()
        urls = [
            f"https://github.com/{GITHUB_REPO}/releases/download/v{remote_ver}/agy-patcher.exe",
            f"https://github.com/{GITHUB_REPO}/releases/download/v{remote_ver}/antigravity-patcher.exe",
            f"https://github.com/{GITHUB_REPO}/releases/latest/download/agy-patcher.exe",
            f"https://github.com/{GITHUB_REPO}/releases/latest/download/antigravity-patcher.exe",
        ]
        old_exe = exe_path.with_name(f"{exe_path.name}.{os.getpid()}.{time.time_ns()}.old")
        tmp_exe = exe_path.with_name(f"{exe_path.name}.new")

        downloaded = False
        for u in urls:
            try:
                req = urllib.request.Request(u, headers={"User-Agent": "agy-patcher"})
                with urllib.request.urlopen(req, timeout=30) as resp:
                    data = resp.read()
                    if len(data) > 100000:
                        tmp_exe.write_bytes(data)
                        if exe_path.exists():
                            os.replace(exe_path, old_exe)
                        try:
                            os.replace(tmp_exe, exe_path)
                        except OSError:
                            if old_exe.exists() and not exe_path.exists():
                                os.replace(old_exe, exe_path)
                            raise
                        downloaded = True
                        break
            except Exception:
                continue

        if downloaded:
            print(f"[+] Successfully updated agy-patcher to v{remote_ver}!")
            if was_watching:
                start_watcher_background()
            return True
        else:
            print("[-] Failed to download updated executable from GitHub releases.")
            if was_watching:
                start_watcher_background()
            return False
    else:
        # Script update (Linux or Windows script)
        script_path = Path(__file__).resolve()
        if not remote_content:
            remote_ver, remote_content = fetch_remote_info()
        if not remote_content:
            print("[-] Failed to download latest script content.")
            if was_watching:
                start_watcher_background()
            return False
        try:
            tmp_script = script_path.with_suffix(".py.tmp")
            tmp_script.write_text(remote_content, encoding="utf-8")
            os.replace(tmp_script, script_path)
            print(f"[+] Successfully updated agy-patcher to v{remote_ver}!")
            if was_watching:
                start_watcher_background()
            return True
        except Exception as exc:
            print(f"[-] Failed to update script: {exc}")
            if was_watching:
                start_watcher_background()
            return False


def self_uninstall(assume_yes: bool = False) -> bool:
    """Uninstall agy-patcher files and clean PATH environment."""
    if not assume_yes:
        try:
            ans = input("[?] Are you sure you want to uninstall agy-patcher? [y/N]: ").strip().lower()
            if ans not in ("y", "yes"):
                print("[*] Uninstallation cancelled.")
                return False
        except (KeyboardInterrupt, EOFError):
            print("\n[*] Uninstallation cancelled.")
            return False

    try:
        disable_auto_patch()
    except Exception:
        pass

    if is_windows():
        local_app = os.environ.get("LOCALAPPDATA")
        if not local_app:
            local_app = str(Path.home() / "AppData" / "Local")
        target_dir = Path(local_app) / "agy-patcher"

        # Remove from User PATH in Registry
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment", 0, winreg.KEY_ALL_ACCESS) as key:
                cur_path, ptype = winreg.QueryValueEx(key, "Path")
                parts = [p.strip() for p in cur_path.split(";") if p.strip()]
                new_parts = [p for p in parts if str(target_dir).lower() not in p.lower() and "agy-patcher" not in p.lower()]
                if len(parts) != len(new_parts):
                    new_path = ";".join(new_parts)
                    winreg.SetValueEx(key, "Path", 0, ptype, new_path)
                    print("[+] Removed agy-patcher from User PATH in registry.")
                    # Broadcast WM_SETTINGCHANGE
                    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 3000, None)
        except Exception:
            ps = f'''
            $p = [Environment]::GetEnvironmentVariable("Path", "User")
            if ($p) {{
                $arr = ($p -split ";") | Where-Object {{ $_ -and ($_ -notlike "*{target_dir}*") -and ($_ -notlike "*agy-patcher*") }}
                [Environment]::SetEnvironmentVariable("Path", ($arr -join ";"), "User")
            }}
            '''
            subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        # Remove directory
        is_frozen = getattr(sys, "frozen", False)
        exe_in_target = is_frozen and target_dir in Path(sys.executable).resolve().parents
        if exe_in_target:
            cmd = f'timeout /t 1 /nobreak >nul & rmdir /s /q "{target_dir}"'
            subprocess.Popen(f'cmd.exe /c "{cmd}"', shell=True)
            print(f"[+] Scheduled removal of {target_dir}.")
        else:
            if target_dir.exists():
                shutil.rmtree(target_dir, ignore_errors=True)
                print(f"[+] Removed {target_dir}.")

        print("[+] agy-patcher has been completely uninstalled.")
        return True
    else:
        # Linux
        for home in _get_linux_home_dirs():
            bin_path = home / ".local" / "bin" / "agy-patcher"
            if bin_path.exists() or bin_path.is_symlink():
                try:
                    bin_path.unlink()
                    print(f"[+] Removed {bin_path}")
                except Exception as exc:
                    print(f"[-] Could not remove {bin_path}: {exc}")

            for sub_dir in (
                home / ".local" / "share" / "agy-patcher",
                home / ".local" / "state" / "agy-patcher",
            ):
                if sub_dir.exists():
                    try:
                        shutil.rmtree(sub_dir, ignore_errors=True)
                        print(f"[+] Removed {sub_dir}")
                    except Exception as exc:
                        print(f"[-] Could not remove {sub_dir}: {exc}")

            # Clean PATH snippet from shell rc files
            for rc_name in (".bashrc", ".zshrc", ".profile"):
                rc_file = home / rc_name
                if rc_file.is_file():
                    try:
                        content = rc_file.read_text(encoding="utf-8", errors="ignore")
                        lines = content.splitlines()
                        clean_lines = []
                        skip = False
                        for line in lines:
                            if line.strip() == "# agy-patcher PATH":
                                skip = True
                                continue
                            if skip and 'export PATH="$HOME/.local/bin:$PATH"' in line:
                                skip = False
                                continue
                            clean_lines.append(line)
                        if len(clean_lines) != len(lines):
                            rc_file.write_text("\n".join(clean_lines) + "\n", encoding="utf-8")
                            print(f"[+] Cleaned PATH configuration from {rc_file.name}")
                    except Exception:
                        pass

        print("[+] agy-patcher has been completely uninstalled.")
        return True


# ============================================================================
# Binary Discovery & Classification
# ============================================================================

def classify_binary(path: Path) -> str:
    """Classify binary path into Desktop, IDE, or CLI."""
    path_str = str(path).lower()
    name = path.name.lower()
    if ".gemini" in path_str or "antigravity ide" in path_str or "extensions" in path_str:
        return AppCategory.IDE
    if name in ("agy.exe", "agy") or "\\agy\\" in path_str or "/agy/" in path_str:
        return AppCategory.CLI
    return AppCategory.DESKTOP


def resolve_app_backend_binary(path: Path, category: Optional[str] = None) -> Path:
    """
    Given a file or directory path, resolve it to the actual patchable backend binary.
    Handles Antigravity IDE (which executes ~/.gemini/bin/agy[.exe]), Antigravity Desktop,
    and CLI wrappers.
    """
    if path.is_file() and _is_candidate_filename(path.name):
        return path

    lower_str = str(path).lower()
    is_ide = (category == AppCategory.IDE) or ("ide" in lower_str) or ("extensions" in lower_str) or (".gemini" in lower_str)
    is_desktop = (category == AppCategory.DESKTOP) or ("antigravity" in lower_str and not is_ide)

    if is_ide:
        candidate_roots = [path]
        if path.is_file():
            candidate_roots.append(path.parent)
        for r in candidate_roots:
            if not r.is_dir():
                continue
            for sd in [
                r / "resources" / "app" / "extensions" / "agy" / "bin",
                r / "resources" / "app" / "extensions" / "antigravity" / "bin",
                r / "resources" / "bin",
                r / "bin",
            ]:
                if sd.is_dir():
                    for item in sd.iterdir():
                        if item.is_file() and _is_candidate_filename(item.name):
                            return item
        # Modern Antigravity IDE uses ~/.gemini/bin/agy(.exe) as its Hub / Language Server backend
        gemini_bin = Path.home() / ".gemini" / "bin" / ("agy.exe" if is_windows() else "agy")
        if gemini_bin.is_file():
            return gemini_bin

    if is_desktop:
        candidate_roots = [path]
        if path.is_file():
            candidate_roots.append(path.parent)
        for r in candidate_roots:
            if not r.is_dir():
                continue
            for sd in [r / "resources" / "bin", r / "bin"]:
                if sd.is_dir():
                    for item in sd.iterdir():
                        if item.is_file() and _is_candidate_filename(item.name):
                            return item

    if path.is_dir():
        for sd in [path / "bin", path]:
            if sd.is_dir():
                for item in sd.iterdir():
                    if item.is_file() and _is_candidate_filename(item.name):
                        return item

    return path


def get_candidate_install_dirs() -> List[Path]:
    """Return common installation directories for Antigravity on current OS."""
    candidates: List[Path] = []

    if is_windows():
        user_home = Path.home()
        candidates.extend([
            user_home / ".gemini" / "bin",
            user_home / ".gemini",
        ])

        local_appdata = os.environ.get("LOCALAPPDATA", "")
        prog_files = os.environ.get("PROGRAMFILES", "")
        prog_files_x86 = os.environ.get("PROGRAMFILES(X86)", "")

        if local_appdata:
            la = Path(local_appdata)
            candidates.extend([
                la / "Programs" / "Antigravity",
                la / "Programs" / "Antigravity IDE",
                la / "Antigravity",
                la / "Antigravity IDE",
                la / "agy" / "bin",
                la / "agy",
            ])
        if prog_files:
            pf = Path(prog_files)
            candidates.extend([
                pf / "Antigravity",
                pf / "Antigravity IDE",
            ])
        if prog_files_x86:
            pfx = Path(prog_files_x86)
            candidates.extend([
                pfx / "Antigravity",
                pfx / "Antigravity IDE",
            ])
    else:
        bases = ["/opt", "/usr/share", "/usr/lib", "/usr/local/share"]
        names = ["Antigravity", "Antigravity IDE", "antigravity", "antigravity-ide"]
        for base in bases:
            b = Path(base)
            for n in names:
                candidates.append(b / n)

        homes = _get_linux_home_dirs()
        # Also include PRoot distro rootfs homes when running from native Termux
        proot_rootfs = Path("/data/data/com.termux/files/usr/var/lib/proot-distro/installed-rootfs")
        try:
            if proot_rootfs.is_dir():
                for distro_dir in proot_rootfs.iterdir():
                    root_home = distro_dir / "root"
                    if root_home.is_dir() and root_home not in homes:
                        homes.append(root_home)
        except Exception:
            pass

        for home in homes:
            candidates.extend([
                home / ".gemini" / "bin",
                home / ".gemini",
                home / ".local" / "share" / "Antigravity",
                home / ".local" / "share" / "Antigravity IDE",
                home / "Antigravity",
                home / "Antigravity IDE",
                home / ".antigravity-ide",
                home / ".local" / "bin",
                home / ".agy" / "bin",
                home / ".agy",
                home / ".local" / "share" / "agy" / "bin",
            ])

    return [p for p in candidates if p.exists() and p.is_dir()]


def _is_candidate_binary(path: Path) -> bool:
    """Return True if path is a real compiled target binary (ignoring shell wrapper scripts)."""
    if not _is_candidate_filename(path.name):
        return False
    try:
        st = path.stat()
        # Skip tiny shell wrapper scripts (< 64 KB) or scripts starting with '#!'
        if st.st_size < 65536:
            with path.open("rb") as f:
                head = f.read(2)
            if head == b"#!" or st.st_size < 4096:
                return False
    except Exception:
        return False
    return True


def find_target_binaries(root: Optional[Path] = None) -> List[Path]:
    """Find all language server and CLI binaries in given root or standard dirs."""
    if root:
        resolved = resolve_app_backend_binary(root)
        if resolved.is_file() and _is_candidate_binary(resolved):
            return [resolved.resolve()]
        roots = [root]
    else:
        roots = get_candidate_install_dirs()

    targets: Set[Path] = set()

    for r in roots:
        if r.is_file():
            if _is_candidate_binary(r):
                targets.add(r.resolve())
            continue

        search_dirs = [
            r,
            r / "resources" / "bin",
            r / "resources" / "app" / "extensions" / "agy" / "bin",
            r / "resources" / "app" / "extensions" / "antigravity" / "bin",
            r / "bin",
        ]

        for d in search_dirs:
            if not d.is_dir():
                continue
            for item in d.iterdir():
                if item.is_file() and _is_candidate_binary(item):
                    targets.add(item.resolve())

    return sorted(list(targets))


def _is_candidate_filename(name: str) -> bool:
    lower = name.lower()
    if lower.endswith((".agtmp", ".tmp", ".bak", ".log", ".json", ".md", ".agold", ".old")):
        return False
    if lower.startswith("language_server"):
        return True
    if lower in ("agy.exe", "agy"):
        return True
    return False


def get_categorized_targets(root: Optional[Path] = None) -> Dict[str, List[Path]]:
    """Group all found binaries by application category."""
    raw_targets = find_target_binaries(root)
    grouped: Dict[str, List[Path]] = {cat: [] for cat in ALL_CATEGORIES}
    for t in raw_targets:
        cat = classify_binary(t)
        grouped[cat].append(t)

    # Ensure modern Antigravity IDE backend (~/.gemini/bin/agy[.exe]) is populated if present
    if not root and not grouped[AppCategory.IDE]:
        ide_backend = Path.home() / ".gemini" / "bin" / ("agy.exe" if is_windows() else "agy")
        if ide_backend.is_file() and _is_candidate_binary(ide_backend):
            grouped[AppCategory.IDE].append(ide_backend.resolve())

    return grouped


# ============================================================================
# Process Management
# ============================================================================

def kill_locking_processes():
    """Terminate running language server / CLI processes to allow file modification."""
    if is_windows():
        for proc in LOCKED_PROCESSES_WIN:
            subprocess.run(
                ["taskkill", "/F", "/IM", proc],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False
            )
    else:
        for pat in ["language_server", "/agy"]:
            subprocess.run(
                ["pkill", "-f", pat],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False
            )
    time.sleep(0.5)


# ============================================================================
# Patch Operations
# ============================================================================

class PatchResult:
    def __init__(self, path: Path):
        self.path = path
        self.region_replaced = 0
        self.proxy_replaced = 0
        self.already_patched = False
        self.locked = False
        self.unsupported = False
        self.error: Optional[str] = None



_patch_locks = threading.local()


class PatchBusyError(OSError):
    """Another patch operation owns the target lock."""


def _target_state_path(path: Path, suffix: str) -> Path:
    key = hashlib.sha256(os.path.normcase(str(path.resolve())).encode("utf-8")).hexdigest()
    return get_state_dir() / "locks" / (key + suffix)


def _file_revision(path: Path) -> Tuple[int, int, int, int]:
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def _record_manual_patch(path: Path, revert: bool) -> None:
    marker = _target_state_path(path, ".manual-revert")
    if revert:
        tmp = marker.with_suffix(f".{os.getpid()}.tmp")
        try:
            tmp.write_text(json.dumps(_file_revision(path)), encoding="utf-8")
            os.replace(tmp, marker)
        finally:
            tmp.unlink(missing_ok=True)
    else:
        marker.unlink(missing_ok=True)


def _watchdog_paused_for(path: Path) -> bool:
    marker = _target_state_path(path, ".manual-revert")
    try:
        revision = json.loads(marker.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    if revision == list(_file_revision(path)):
        return True
    marker.unlink(missing_ok=True)
    return False


@contextlib.contextmanager
def _target_lock(path: Path, timeout: float = 0):
    """Serialize patch writers across processes without locking the target itself."""
    lock_path = _target_state_path(path, ".lock")
    held = getattr(_patch_locks, "held", None)
    if held is None:
        held = _patch_locks.held = set()
    if lock_path in held:
        yield
        return
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as handle:
        deadline = time.monotonic() + timeout
        while True:
            try:
                if is_windows():
                    import msvcrt
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if time.monotonic() >= deadline:
                    raise PatchBusyError(f"Another patch operation is using {path.name}. Try again shortly.") from exc
                time.sleep(0.1)
        held.add(lock_path)
        try:
            yield
        finally:
            held.remove(lock_path)
            if is_windows():
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _serialized_patch(func):
    @functools.wraps(func)
    def wrapped(path: Path, *args, **kwargs):
        try:
            with _target_lock(path):
                return func(path, *args, **kwargs)
        except OSError as exc:
            result = PatchResult(path)
            result.locked = isinstance(exc, PatchBusyError)
            result.error = str(exc) if result.locked else f"Patch lock unavailable: {exc}"
            return result
    return wrapped


# Machine-code signatures adapted from AvenCores Open AG Patcher,
# The extension patch below also uses its GPL-3.0 backend retention rules.
# https://github.com/trustybird/AvenCores-open-antigravity-patcher
# commit b59258fbc2f4c397e3b752c5a9033b5185bd9641, GPL-3.0; see LICENSE.
class Gate:
    def __init__(self, sig, patched, fix, offset=0, desc=""):
        self.sig = re.compile(sig, re.S)
        self.patched = re.compile(patched, re.S)
        self.fix = fix
        self.offset = offset
        self.desc = desc

    def find(self, data):
        """('patched'|'unpatched', [file offsets to write at]).
        LookupError, если сигнатура отсутствует (неизвестный билд).
        Несколько unpatched-вхождений допустимы — патчим все (Go может
        компилировать одну функцию в нескольких экземплярах)."""
        patched_offsets = [m.start() + self.offset for m in self.patched.finditer(data)]
        if patched_offsets:
            return ("patched", patched_offsets)
        unpatched_offsets = [m.start() + self.offset for m in self.sig.finditer(data)]
        if not unpatched_offsets:
            raise LookupError("gate signature not found (unsupported version?)")
        return ("unpatched", unpatched_offsets)


    def resolve(self, data):
        """(kind, [write-offsets], concrete-gate). The concrete gate carries the fix bytes
        and label to apply — so a MultiGate can hand back the arch-matching sub-gate."""
        kind, offsets = self.find(data)
        return kind, offsets, self

    def resolve_all(self, data):
        """[(kind, [write-offsets], concrete-gate)] — из одного элемента для Gate."""
        return [self.resolve(data)]


class MultiGate:
    """One logical gate whose machine code differs per CPU arch and per build
    (the CLI eligibility check compiles to distinct instructions on amd64 vs
    arm64, and Apple reshaped it again in 1.2.7), so it declares one Gate
    signature per variant. Architectures never overlap, but one binary CAN
    match several same-arch gates at once (arm64 1.2.7 has both the inline w2
    check in the screen function and the w4 check inside the check helper) —
    every unpatched match must be patched, otherwise the screen survives."""

    def __init__(self, *gates, desc=""):
        self.gates = gates
        self.desc = desc

    def resolve_all(self, data):
        """All matching sub-gates as [(kind, [write-offsets], concrete-gate)].
        LookupError, если ни одна сигнатура не подошла (неизвестный билд)."""
        matches = []
        err = None
        for g in self.gates:
            try:
                matches.append(g.resolve(data))
            except LookupError as e:
                err = e
        if not matches:
            raise err or LookupError("no gate signature matched")
        return matches


# ---------------------------------------------------------------------------
# Gate 1: CLI eligibility screen (единственный гейт начальной проверки).
# x64:
#   test rax,rax ; je eligible ; cmp byte[rax+8],0 ; jne eligible ; call failure_builder
# Repeating the non-null test keeps ZF=0, so jne always selects eligible.
# Сигнатура ограничена 16-байтным ядром проверки: хвост (call + register spills)
# варьируется между сборками, поэтому в паттерн не включается.
CLI_GATE_X64 = Gate(
    rb"\x48\x85\xc0\x0f\x84....\x80\x78\x08\x00\x0f\x85....",
    rb"\x48\x85\xc0\x0f\x84....\x48\x85\xc0\x90\x0f\x85....",
    b"\x48\x85\xc0\x90",
    offset=9,
    desc="eligibility screen off (x64)",
)
# arm64:
#   cbnz x1,error ; cbz x0,eligible ; ldrb w1,[x0,#8] ; tbnz w1,#0,eligible
#   bl failure_builder + spills.
# Loading 1 instead makes tbnz always select eligible.
# Единый строгий гейт покрывает оба известных хвоста:
#   - классика: x0/x1/x2 -> [sp,#0x90]/[sp,#0x60]/[sp,#0x80]
#   - macOS-билд: x0/x1/x2/x3 -> [sp,#0x98]/[sp,#0x60]/[sp,#0x88]/[sp,#0x58]
CLI_GATE_ARM64 = Gate(
    rb"...\xb5...\xb4\x01\x20\x40\x39[\x01\x21\x41\x61\x81\xa1\xc1\xe1].[\x00-\x07]\x37"
    rb"...[\x94-\x97](?:\xe0\x4b\x00\xf9\xe1\x33\x00\xf9\xe2\x43\x00\xf9"
    rb"|\xe0\x4f\x00\xf9\xe1\x33\x00\xf9\xe2\x47\x00\xf9\xe3\x2f\x00\xf9)",
    rb"...\xb5...\xb4\x21\x00\x80\x52[\x01\x21\x41\x61\x81\xa1\xc1\xe1].[\x00-\x07]\x37"
    rb"...[\x94-\x97](?:\xe0\x4b\x00\xf9\xe1\x33\x00\xf9\xe2\x43\x00\xf9"
    rb"|\xe0\x4f\x00\xf9\xe1\x33\x00\xf9\xe2\x47\x00\xf9\xe3\x2f\x00\xf9)",
    b"\x21\x00\x80\x52",
    offset=8,
    desc="eligibility screen off (arm64)",
)
# arm64 (CLI 1.2.7+): проверка перекомпилирована — внешний cbnz исчез,
# флаг читается в w4, а за tbnz идёт ldp вместо bl+spills:
#   cbz x0,eligible ; ldrb w4,[x0,#8] ; tbnz w4,#0,eligible
#   ldp x4,x5,[x0,#0x48] ...
# mov w4,#1 заставляет существующий tbnz всегда выбирать ветку eligible.
# Отдельный гейт: фикс зависит от регистра (w4, не w1), в один паттерн
# со старым не объединяется. Сигнатура строгая: ровно одно вхождение
# в linux/mac/windows arm64-билдрах 1.2.7 (проверено тестом test_cli_releases).
CLI_GATE_ARM64_W4 = Gate(
    rb"[\x00\x20\x40\x60\x80\xa0\xc0\xe0]..\xb4\x04\x20\x40\x39"
    rb"[\x04\x24\x44\x64\x84\xa4\xc4\xe4].[\x00-\x07]\x37\x04\x94\x44\xa9",
    rb"[\x00\x20\x40\x60\x80\xa0\xc0\xe0]..\xb4\x24\x00\x80\x52"
    rb"[\x04\x24\x44\x64\x84\xa4\xc4\xe4].[\x00-\x07]\x37\x04\x94\x44\xa9",
    b"\x24\x00\x80\x52",
    offset=4,
    desc="eligibility screen off (arm64, w4)",
)
# arm64 (CLI 1.2.7+, инлайн-проверка в функции экрана) — главный гейт экрана,
# без него экран "Eligibility check failed:" выживает даже с пропатченным w4:
#   cbnz x1,? ; cbz x0,eligible ; ldrb w2,[x0,#8] ; tbnz w2,#0,eligible
#   bl check_helper ...
# mov w2,#1 заставляет tbnz сразу уходить в eligible, не вызывая хелпер.
# Сигнатура строгая: ровно одно вхождение в linux/mac/windows arm64 1.2.7.
CLI_GATE_ARM64_W2 = Gate(
    rb"[\x01\x21\x41\x61\x81\xa1\xc1\xe1]..\xb5[\x00\x20\x40\x60\x80\xa0\xc0\xe0]..\xb4"
    rb"\x02\x20\x40\x39[\x02\x22\x42\x62\x82\xa2\xc2\xe2].[\x00-\x07]\x37...[\x94-\x97]",
    rb"[\x01\x21\x41\x61\x81\xa1\xc1\xe1]..\xb5[\x00\x20\x40\x60\x80\xa0\xc0\xe0]..\xb4"
    rb"\x22\x00\x80\x52[\x02\x22\x42\x62\x82\xa2\xc2\xe2].[\x00-\x07]\x37...[\x94-\x97]",
    b"\x22\x00\x80\x52",
    offset=8,
    desc="eligibility screen off (arm64, w2)",
)

CLI_GATE = MultiGate(
    CLI_GATE_X64,
    CLI_GATE_ARM64,
    CLI_GATE_ARM64_W2,
    CLI_GATE_ARM64_W4,
    desc="eligibility screen off",
)

ALL_GATES = [
    (CLI_GATE, "eligibility screen off"),
]



MANAGER_GATE_X64 = Gate(
    rb"\x80\x78\x08\x00\x74.\x48\x8b.\x24.\x48\x89.\x60",
    rb"\xc6\x40\x08\x01\x90\x90\x48\x8b.\x24.\x48\x89.\x60",
    b"\xc6\x40\x08\x01\x90\x90",
    offset=0,
    desc="hasValidAuth=true (x64)",
)

# arm64: force hasValidAuth and remove the token-attachment branch.
#   ldrb w3,[x0,#8] ; tbz w3,#0,skip  ->  mov w3,#1 ; strb w3,[x0,#8]
# The branch displacement spans the low byte, so accept every encoding that keeps
# Rt=w3. Builds use either one or two setup instructions before the token stp.
_ARM64_TBZ_W3_BIT0 = rb"[\x03\x23\x43\x63\x83\xa3\xc3\xe3]..\x36"
_ARM64_TOKEN_SETUP = rb"(?:....){1,2}\x03\x10\x06\xa9"
MANAGER_GATE_ARM64 = Gate(
    rb"\x03\x20\x40\x39" + _ARM64_TBZ_W3_BIT0 + _ARM64_TOKEN_SETUP,
    rb"\x23\x00\x80\x52\x03\x20\x00\x39" + _ARM64_TOKEN_SETUP,
    b"\x23\x00\x80\x52\x03\x20\x00\x39",
    offset=0,
    desc="hasValidAuth=true (arm64)",
)

MANAGER_GATE = MultiGate(MANAGER_GATE_X64, MANAGER_GATE_ARM64, desc="hasValidAuth=true")


def _machine_rules(category: str):
    if category in (AppCategory.CLI, AppCategory.IDE):
        return CLI_GATE.gates
    if category == AppCategory.DESKTOP:
        return MANAGER_GATE.gates
    return []


def _machine_journal(path: Path) -> Path:
    key = hashlib.sha256(os.path.normcase(str(path.resolve())).encode("utf-8")).hexdigest()
    return get_state_dir() / "machine-patches" / (key + ".json")


def _machine_fingerprint(data: bytes, edits: list) -> str:
    # Normalize independently managed string patches and the recorded machine bytes.
    normalized = bytearray(data.replace(SIG_REGION_TO, SIG_REGION_FROM).replace(SIG_PROXY_TO, SIG_PROXY_FROM))
    for edit in edits:
        off = edit["offset"]
        length = len(bytes.fromhex(edit["before"]))
        if off < 0 or off + length > len(normalized):
            raise ValueError("Invalid backup offset")
        normalized[off:off + length] = b"\0" * length
    return hashlib.sha256(normalized).hexdigest()


def _machine_matches_safe(matches: list, category: str) -> bool:
    if len(matches) == 1:
        return True
    # Recent ARM64 CLI builds may have both the inline and helper checks.
    return (category in (AppCategory.CLI, AppCategory.IDE) and len(matches) == 2
            and {id(g) for g, _ in matches} == {id(CLI_GATE_ARM64_W2), id(CLI_GATE_ARM64_W4)})


def machine_patch_status(path: Path, category: str) -> str:
    if sys.platform == "darwin":
        return "Not supported on macOS (code signing)"
    rules = _machine_rules(category)
    if not rules:
        return "Not supported"
    try:
        data = path.read_bytes()
        matches = [(g, m) for g in rules for m in g.sig.finditer(data)]
        patched = any(g.patched.search(data) for g in rules)
        if matches and patched:
            return "Partial or ambiguous"
        if patched:
            return "Applied"
        if _machine_matches_safe(matches, category):
            return "Available"
        if matches:
            return "Ambiguous"
        return "Unsupported build"
    except OSError as exc:
        return f"Error: {exc}"


@_serialized_patch
def patch_machine(path: Path, category: str, revert: bool = False) -> PatchResult:
    """Apply a recognized machine-code patch, or restore its verified bytes."""
    result = PatchResult(path)
    journal = _machine_journal(path)
    try:
        if sys.platform == "darwin":
            raise ValueError("Machine patch is not supported on macOS (code signing)")
        data = path.read_bytes()
        if revert:
            if not journal.is_file():
                raise ValueError("No machine patch backup for this file")
            backup = json.loads(journal.read_text(encoding="utf-8"))
            edits = backup["edits"]
            if backup["fingerprint"] != _machine_fingerprint(data, edits):
                raise ValueError("File changed since the machine patch; refusing to restore")
            new_data = bytearray(data)
            for edit in edits:
                off = edit["offset"]
                before = bytes.fromhex(edit["before"])
                after = bytes.fromhex(edit["after"])
                if data[off:off + len(after)] != after:
                    raise ValueError("Patched bytes differ from the backup")
                new_data[off:off + len(after)] = before
        else:
            rules = _machine_rules(category)
            if not rules:
                raise ValueError("Machine patch is not supported for this client")
            originals = [(g, m) for g in rules for m in g.sig.finditer(data)]
            patched = [(g, m) for g in rules for m in g.patched.finditer(data)]
            if patched and not originals:
                result.already_patched = True
                return result
            if patched or not _machine_matches_safe(originals, category):
                raise ValueError("Machine signature not found or ambiguous")
            edits = []
            new_data = bytearray(data)
            for gate, match in originals:
                off = match.start() + gate.offset
                before = data[off:off + len(gate.fix)]
                edits.append({"offset": off, "before": before.hex(), "after": gate.fix.hex()})
                new_data[off:off + len(gate.fix)] = gate.fix
            backup = {"fingerprint": _machine_fingerprint(data, edits), "edits": edits}
            journal.parent.mkdir(parents=True, exist_ok=True)
            journal_tmp = journal.with_suffix(f".{os.getpid()}.tmp")
            journal_tmp.write_text(json.dumps(backup), encoding="utf-8")
            os.replace(journal_tmp, journal)
        tmp = path.with_suffix(f".{os.getpid()}.machine.tmp")
        try:
            tmp.write_bytes(new_data)
            if not is_windows():
                tmp.chmod(path.stat().st_mode)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
        if revert:
            journal.unlink()
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        result.error = str(exc)
    return result


def detect_proxy_variable(data: bytes) -> Tuple[Optional[bytes], str]:
    """
    Detect the proxy variable name configured in the binary.
    Returns (variable_name_bytes, kind) where kind is:
      - 'ours': Matches SIG_PROXY_TO (AGY_U_PROXY)
      - 'stock': Matches SIG_PROXY_FROM (https_proxy)
      - 'foreign': Matches a known or dynamically detected 11-byte proxy variable
      - 'unknown': Neither found nor detected
    """
    if SIG_PROXY_TO in data:
        return SIG_PROXY_TO, "ours"
    if SIG_PROXY_FROM in data:
        return SIG_PROXY_FROM, "stock"

    # Known alternative/legacy proxy names
    for alt in KNOWN_ALT_PROXIES:
        if alt in data:
            return alt, "foreign"

    # Dynamic heuristic detection:
    # In Go httpproxy, getEnvAny("HTTPS_PROXY", "https_proxy") compiles into
    # a literal table where the lowercase proxy name precedes HTTPS_PROXY.
    candidates = re.findall(rb"([A-Za-z0-9_]{11})HTTPS_PROXY", data)
    for c in candidates:
        if c == b"HTTPS_PROXY":
            continue
        # Validate that candidate looks like a proxy variable or occurs exactly 2 times
        cnt = data.count(c)
        if cnt == 2 or c.upper().endswith(b"PROXY"):
            return c, "foreign"

    return None, "unknown"


@_serialized_patch
def patch_file(
    path: Path,
    unpatch: bool = False,
    patch_proxy: bool = False,
    proxy_only: bool = False,
    progress_cb: Optional[Callable[[str], None]] = None,
    allow_kill: bool = True,
    region_only: bool = False,
) -> PatchResult:
    """Perform in-place byte replacement on a binary file."""
    res = PatchResult(path)

    try:
        orig_stat = path.stat()
        sz_str = _format_size(orig_stat.st_size)
        if progress_cb:
            progress_cb(f"Reading {path.name} ({sz_str})...")
        data = path.read_bytes()
    except Exception as e:
        res.error = f"Failed to read file: {e}"
        return res

    if progress_cb:
        progress_cb(f"Scanning signatures in {path.name} ({sz_str})...")

    new_data = data

    # 1. Handle Region patch (ineligible <-> inexigible) unless proxy_only
    if not proxy_only:
        if unpatch:
            reg_count = new_data.count(SIG_REGION_TO)
            if reg_count > 0:
                if progress_cb:
                    progress_cb(f"Reverting region signature in {path.name}...")
                new_data = new_data.replace(SIG_REGION_TO, SIG_REGION_FROM)
                res.region_replaced = reg_count
        else:
            reg_count = new_data.count(SIG_REGION_FROM)
            if reg_count > 0:
                if progress_cb:
                    progress_cb(f"Patching region signature in {path.name}...")
                new_data = new_data.replace(SIG_REGION_FROM, SIG_REGION_TO)
                res.region_replaced = reg_count

    # 2. Handle Proxy patch
    # Proxy signature is patched to AGY_U_PROXY only when not unpatching and AGY_U_PROXY is enabled.
    # Otherwise, ensure proxy signature uses stock 'https_proxy'.
    want_ag_proxy = (not unpatch) and patch_proxy
    proxy_sig, proxy_kind = detect_proxy_variable(new_data)

    if region_only:
        pass
    elif not want_ag_proxy:
        # Revert proxy back to stock 'https_proxy'
        if proxy_kind in ("ours", "foreign") and proxy_sig:
            prx_count = new_data.count(proxy_sig)
            if prx_count > 0:
                if progress_cb:
                    progress_cb(f"Reverting proxy signature in {path.name}...")
                new_data = new_data.replace(proxy_sig, SIG_PROXY_FROM)
                res.proxy_replaced = prx_count
    else:
        # Apply proxy patch: migrate stock or foreign -> 'AGY_U_PROXY'
        if proxy_kind in ("stock", "foreign") and proxy_sig:
            prx_count = new_data.count(proxy_sig)
            if prx_count > 0:
                if progress_cb:
                    progress_cb(f"Patching proxy signature in {path.name}...")
                new_data = new_data.replace(proxy_sig, SIG_PROXY_TO)
                res.proxy_replaced = prx_count

    # Check if any modifications were made
    if res.region_replaced == 0 and res.proxy_replaced == 0:
        if region_only and ((SIG_REGION_FROM if unpatch else SIG_REGION_TO) in data):
            res.already_patched = True
            return res
        if proxy_only:
            expected_prx = SIG_PROXY_TO if want_ag_proxy else SIG_PROXY_FROM
            if expected_prx in data:
                res.already_patched = True
                return res
        elif unpatch:
            if SIG_REGION_FROM in data and SIG_PROXY_FROM in data:
                res.already_patched = True
                return res
        else:
            expected_prx = SIG_PROXY_TO if want_ag_proxy else SIG_PROXY_FROM
            if SIG_REGION_TO in data and expected_prx in data:
                res.already_patched = True
                return res

        res.error = "Signatures not found or unrecognized"
        return res

    assert len(new_data) == len(data), "Critical error: File size modified after replacement!"

    tmp_path = path.with_suffix(f".{os.getpid()}.agtmp")
    try:
        if progress_cb:
            progress_cb(f"Writing temporary binary for {path.name} ({sz_str})...")
        tmp_path.write_bytes(new_data)
        if not is_windows():
            mode = path.stat().st_mode
            tmp_path.chmod(mode)

        if progress_cb:
            progress_cb(f"Replacing {path.name} on disk...")

        try:
            tmp_path.replace(path)
        except (PermissionError, OSError):
            # Attempt non-disruptive rename dance on Windows before resorting to process kill
            replaced = False
            old_path = path.with_suffix(f".{os.getpid()}.agold")
            if is_windows():
                try:
                    path.rename(old_path)
                    tmp_path.replace(path)
                    replaced = True
                except Exception:
                    pass

            if not replaced:
                if not allow_kill:
                    try:
                        tmp_path.unlink(missing_ok=True)
                    except Exception:
                        pass
                    res.locked = True
                    res.error = "File is locked by running process"
                    return res
                if progress_cb:
                    progress_cb(f"Stopping locking processes for {path.name}...")
                kill_locking_processes()
                time.sleep(0.3)
                if progress_cb:
                    progress_cb(f"Replacing {path.name} on disk...")
                tmp_path.replace(path)

            if old_path.exists():
                try:
                    old_path.unlink(missing_ok=True)
                except Exception:
                    pass

        try:
            os.utime(path, (orig_stat.st_atime, orig_stat.st_mtime))
        except Exception:
            pass
    except Exception as e:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        res.error = f"Write error: {e}"

    return res


def get_binary_status(
    path: Path,
    ag_enabled: bool = False,
    progress_cb: Optional[Callable[[str], None]] = None
) -> dict:
    """Read binary and return structured patch status."""
    try:
        if progress_cb:
            sz_str = _format_size(path.stat().st_size)
            progress_cb(f"Inspecting {path.name} ({sz_str})...")
        content = path.read_bytes()
        if progress_cb:
            progress_cb(f"Checking signatures in {path.name}...")
        has_reg_mod = SIG_REGION_TO in content
        has_reg_orig = SIG_REGION_FROM in content

        proxy_sig, proxy_kind = detect_proxy_variable(content)
        has_prx_mod = (proxy_kind == "ours")
        has_prx_orig = (proxy_kind == "stock")
        has_prx_foreign = (proxy_kind == "foreign")

        expected_prx_ok = has_prx_mod if ag_enabled else has_prx_orig
        is_patched = has_reg_mod and expected_prx_ok
        is_unpatched = has_reg_orig and has_prx_orig
        is_partial = not is_patched and not is_unpatched and (has_reg_mod or has_prx_mod or has_prx_foreign)

        reg_text = (
            f"{Colors.GREEN}[Unlocked]{Colors.RESET}"
            if has_reg_mod
            else (f"{Colors.GRAY}[Blocked]{Colors.RESET}" if has_reg_orig else f"{Colors.YELLOW}[Unknown]{Colors.RESET}")
        )

        if has_prx_mod:
            prx_col = Colors.GREEN if ag_enabled else Colors.YELLOW
            prx_text = f"{prx_col}[Enabled]{Colors.RESET} ({prx_col}{ENV_VAR_AG}{Colors.RESET})"
        elif has_prx_orig:
            prx_text = f"{Colors.GRAY}[Disabled]{Colors.RESET}"
        elif has_prx_foreign and proxy_sig:
            sig_name = proxy_sig.decode(errors="ignore")
            prx_text = f"{Colors.YELLOW}[Enabled]{Colors.RESET} ({Colors.YELLOW}{sig_name}{Colors.RESET})"
        else:
            prx_text = f"{Colors.YELLOW}[Unknown]{Colors.RESET}"

        if is_patched:
            badge = Colors.BADGE_ENABLED
        elif is_unpatched:
            badge = Colors.BADGE_DISABLED
        elif is_partial:
            badge = Colors.BADGE_PARTIAL
        else:
            badge = Colors.BADGE_DISABLED

        return {
            "badge": badge,
            "is_patched": is_patched,
            "has_reg_mod": has_reg_mod,
            "has_prx_mod": has_prx_mod,
            "region": reg_text,
            "proxy": prx_text,
            "proxy_sig": proxy_sig.decode(errors="ignore") if proxy_sig else None,
            "proxy_kind": proxy_kind,
            "error": None
        }
    except Exception as e:
        return {
            "badge": Colors.BADGE_ERROR,
            "is_patched": False,
            "has_reg_mod": False,
            "has_prx_mod": False,
            "region": "Error",
            "proxy": "Error",
            "proxy_sig": None,
            "proxy_kind": "error",
            "error": str(e)
        }


# ============================================================================
# Interactive Terminal User Interface (TUI)
# ============================================================================

# ============================================================================
# Background Auto-Patch Watcher & Cross-Platform Auto-Start
# ============================================================================

def _is_pid_running(pid: int) -> bool:
    """Check whether a process with the given PID is currently alive."""
    if pid <= 0:
        return False
    if is_windows():
        try:
            kernel32 = ctypes.windll.kernel32
            h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            try:
                exit_code = ctypes.c_ulong()
                if kernel32.GetExitCodeProcess(h, ctypes.byref(exit_code)):
                    return exit_code.value == 259  # STILL_ACTIVE
                return False
            finally:
                kernel32.CloseHandle(h)
        except Exception:
            return False
    else:
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except Exception:
            return False


def get_watcher_pid() -> Optional[int]:
    """Return PID of active background watcher if running, else None."""
    pid_file = get_pid_path()
    if not pid_file.is_file():
        return None
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
        if _is_pid_running(pid):
            return pid
    except Exception:
        pass
    try:
        pid_file.unlink(missing_ok=True)
    except Exception:
        pass
    return None


def stop_watcher() -> bool:
    """Stop any running background watcher process cleanly."""
    pid = get_watcher_pid()
    if pid is None:
        return True
    try:
        if is_windows():
            kernel32 = ctypes.windll.kernel32
            h = kernel32.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
            if h:
                try:
                    kernel32.TerminateProcess(h, 0)
                finally:
                    kernel32.CloseHandle(h)
        else:
            import signal
            os.kill(pid, signal.SIGTERM)
            deadline = time.time() + 2.0
            while time.time() < deadline and _is_pid_running(pid):
                time.sleep(0.1)
            if _is_pid_running(pid):
                os.kill(pid, signal.SIGKILL)
    except Exception:
        pass
    try:
        get_pid_path().unlink(missing_ok=True)
    except Exception:
        pass
    return get_watcher_pid() is None


def get_self_launch_command() -> List[str]:
    """Return command vector to invoke this agy-patcher executable or script."""
    if getattr(sys, "frozen", False):
        return [str(Path(sys.executable).resolve())]
    return [str(Path(sys.executable).resolve()), str(Path(__file__).resolve())]


def _clean_subprocess_env() -> Dict[str, str]:
    """Return environment dict with PyInstaller _MEIPASS paths stripped so child processes don't lock temp dirs."""
    env = os.environ.copy()
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        meipass_norm = os.path.normcase(os.path.normpath(meipass))
        path_val = env.get("PATH", "")
        parts = [p for p in path_val.split(os.pathsep) if os.path.normcase(os.path.normpath(p)) != meipass_norm]
        env["PATH"] = os.pathsep.join(parts)
    for k in ("_MEIPASS2", "PYTHONHOME", "PYTHONPATH"):
        env.pop(k, None)
    return env


def start_watcher_background() -> bool:
    """Spawn detached background watcher if not already running."""
    if get_watcher_pid() is not None:
        return True
    cmd = get_self_launch_command() + ["--watch"]
    env = _clean_subprocess_env()
    try:
        if is_windows():
            flags = (
                getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
                | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            )
            subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                close_fds=True,
                creationflags=flags,
            )
        else:
            subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                close_fds=True,
                start_new_session=True,
            )
        deadline = time.time() + 1.5
        while time.time() < deadline:
            if get_watcher_pid() is not None:
                return True
            time.sleep(0.1)
    except Exception:
        return False
    return get_watcher_pid() is not None


def _has_systemd_user() -> bool:
    """Return True if systemd --user session is active (False on Termux/PRoot)."""
    if is_windows() or not shutil.which("systemctl"):
        return False
    try:
        res = subprocess.run(
            ["systemctl", "--user", "is-system-running"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
            check=False,
        )
        # 0 = running, 1 = degraded/starting; >1 or connection error means no user bus
        if res.returncode in (0, 1):
            return True
        res2 = subprocess.run(
            ["systemctl", "--user", "list-units"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
            check=False,
        )
        return res2.returncode == 0
    except Exception:
        return False


def _get_win_vbs_path() -> Path:
    return get_state_dir() / "launch-watch.vbs"


def _get_systemd_unit_path() -> Path:
    return Path.home() / ".config" / "systemd" / "user" / SYSTEMD_SERVICE_NAME


def _strip_shell_autostart(rc_file: Path) -> bool:
    """Remove '# agy-patcher auto-watch' block from a shell rc file."""
    if not rc_file.is_file():
        return False
    try:
        lines = rc_file.read_text(encoding="utf-8", errors="ignore").splitlines()
        out: List[str] = []
        skip = False
        changed = False
        for line in lines:
            if line.strip() == "# agy-patcher auto-watch":
                skip = True
                changed = True
                continue
            if skip:
                if line.strip() == "# end agy-patcher auto-watch":
                    skip = False
                continue
            out.append(line)
        if changed:
            rc_file.write_text("\n".join(out) + "\n", encoding="utf-8")
        return changed
    except Exception:
        return False


def _get_win_startup_vbs_path() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / f"{WIN_TASK_NAME}.vbs"


def register_autostart() -> bool:
    """Register OS-native auto-start for the background watcher."""
    cmd = get_self_launch_command() + ["--watch"]
    if is_windows():
        try:
            vbs_path = _get_win_vbs_path()
            vbs_path.parent.mkdir(parents=True, exist_ok=True)
            quoted_cmd = " ".join(f'""{c}""' for c in cmd)
            vbs_content = f'CreateObject("WScript.Shell").Run "{quoted_cmd}", 0, False\r\n'
            vbs_path.write_text(vbs_content, encoding="utf-8")

            # Use Register-ScheduledTask so battery mode and 72h timeout don't block/kill the watcher
            vbs_esc = str(vbs_path).replace("'", "''")
            ps_script = (
                f"$act = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument '//B //Nologo \"{vbs_esc}\"'; "
                "$trg = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME; "
                "$set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
                "-StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Seconds 0); "
                f"Register-ScheduledTask -TaskName '{WIN_TASK_NAME}' -Action $act -Trigger $trg -Settings $set -Force | Out-Null"
            )
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            res = subprocess.run(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creation_flags,
                check=False,
            )
            if res.returncode == 0:
                return True

            # Fallback to Startup folder VBS if ScheduledTask registration is blocked
            startup_vbs = _get_win_startup_vbs_path()
            startup_vbs.parent.mkdir(parents=True, exist_ok=True)
            startup_vbs.write_text(vbs_content, encoding="utf-8")
            return True
        except Exception:
            return False

    if _has_systemd_user():
        try:
            unit_path = _get_systemd_unit_path()
            unit_path.parent.mkdir(parents=True, exist_ok=True)
            exec_line = " ".join(f'"{c}"' if " " in c else c for c in cmd)
            unit_body = (
                "[Unit]\n"
                "Description=Antigravity Patcher Auto-Watch Service\n"
                "After=default.target\n\n"
                "[Service]\n"
                f"ExecStart={exec_line}\n"
                "Restart=on-failure\n"
                "RestartSec=5\n\n"
                "[Install]\n"
                "WantedBy=default.target\n"
            )
            unit_path.write_text(unit_body, encoding="utf-8")
            subprocess.run(["systemctl", "--user", "daemon-reload"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            res = subprocess.run(
                ["systemctl", "--user", "enable", "--now", SYSTEMD_SERVICE_NAME],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            return res.returncode == 0
        except Exception:
            return False

    # Termux / PRoot / non-systemd Linux: PID-guarded shell startup hook
    script_path = str(Path(__file__).resolve())
    snippet = (
        "# agy-patcher auto-watch\n"
        "if command -v agy-patcher >/dev/null 2>&1; then\n"
        "  agy-patcher --watch-daemon >/dev/null 2>&1\n"
        f'elif [ -f "{script_path}" ]; then\n'
        f'  "{sys.executable}" "{script_path}" --watch-daemon >/dev/null 2>&1\n'
        "fi\n"
        "# end agy-patcher auto-watch\n"
    )
    ok_any = False
    for home in _get_linux_home_dirs():
        targets = [home / n for n in (".bashrc", ".zshrc", ".profile") if (home / n).is_file()]
        if not targets:
            targets = [home / ".bashrc"]
        for rc in targets:
            try:
                _strip_shell_autostart(rc)
                existing = rc.read_text(encoding="utf-8", errors="ignore") if rc.exists() else ""
                sep = "\n" if existing and not existing.endswith("\n") else ""
                rc.write_text(existing + sep + snippet, encoding="utf-8")
                ok_any = True
            except Exception:
                pass
    return ok_any


def unregister_autostart() -> None:
    """Remove OS-native auto-start entries."""
    if is_windows():
        try:
            subprocess.run(
                ["schtasks", "/Delete", "/TN", WIN_TASK_NAME, "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        except Exception:
            pass
        try:
            _get_win_vbs_path().unlink(missing_ok=True)
        except Exception:
            pass
        try:
            _get_win_startup_vbs_path().unlink(missing_ok=True)
        except Exception:
            pass
        return

    if _has_systemd_user():
        try:
            subprocess.run(
                ["systemctl", "--user", "disable", "--now", SYSTEMD_SERVICE_NAME],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            _get_systemd_unit_path().unlink(missing_ok=True)
            subprocess.run(["systemctl", "--user", "daemon-reload"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        except Exception:
            pass

    for home in _get_linux_home_dirs():
        for rc_name in (".bashrc", ".zshrc", ".profile"):
            _strip_shell_autostart(home / rc_name)


def enable_auto_patch() -> Tuple[bool, str]:
    """Enable auto-patching, register OS auto-start, and start the watcher."""
    cfg = load_config()
    cfg["auto_patch"] = True
    save_config(cfg)
    reg_ok = register_autostart()
    if _has_systemd_user():
        started = get_watcher_pid() is not None or start_watcher_background()
    else:
        started = start_watcher_background()
    if started and reg_ok:
        return True, "Auto-Patch Watchdog enabled and running."
    if started:
        return True, "Auto-Patch Watchdog running (auto-start registration partial)."
    return False, "Failed to start background watcher."


def disable_auto_patch() -> Tuple[bool, str]:
    """Disable auto-patching, stop the watcher, and remove auto-start."""
    cfg = load_config()
    cfg["auto_patch"] = False
    save_config(cfg)
    unregister_autostart()
    stopped = stop_watcher()
    return stopped, ("Auto-Patch Watchdog disabled." if stopped else "Disabled config, but failed to stop watcher.")


def _get_watch_directories(root_path: Optional[Path] = None) -> List[Path]:
    """Collect directories to monitor for binary and extension updates."""
    dirs: Set[Path] = set()
    for d in get_candidate_install_dirs():
        dirs.add(d)
    gemini_root = Path.home() / ".gemini"
    if gemini_root.is_dir():
        dirs.add(gemini_root)
    if root_path and root_path.is_dir():
        dirs.add(root_path)
    cfg = load_config()
    for path in _selected_watch_extensions(root_path, cfg.get("patch_selections", {})):
        dirs.add(path.parent)
        for parent in path.parents:
            if parent.name.lower().startswith("google.google-antigravity-"):
                dirs.add(parent.parent)
                break
    for p_str in cfg.get("custom_paths", {}).values():
        p = Path(p_str)
        if p.is_file() and p.parent.is_dir():
            dirs.add(p.parent)
        elif p.is_dir():
            dirs.add(p)
    return sorted(dirs)


def _is_patch_update_name(name: str) -> bool:
    name = name.lower()
    return (_is_candidate_filename(name) or name in ("extension.js", "extension.cjs")
            or name.startswith("google.google-antigravity-"))


class _WindowsDirWatcher:
    """Immediate directory change detector on Windows via ReadDirectoryChangesW."""
    def __init__(self, change_event: threading.Event):
        self.change_event = change_event
        self._stop = threading.Event()
        self._threads: Dict[Path, threading.Thread] = {}

    def sync_dirs(self, dirs: List[Path]) -> None:
        for d in dirs:
            if d not in self._threads and d.is_dir():
                t = threading.Thread(target=self._watch_dir, args=(d,), daemon=True)
                self._threads[d] = t
                t.start()

    def _has_relevant_change(self, buf: ctypes.Array, bytes_returned: int) -> bool:
        """Return True if any change can affect a patch target."""
        if bytes_returned <= 0:
            return True
        raw = bytes(buf[:bytes_returned])
        offset = 0
        while offset + 12 <= len(raw):
            next_offset, _action, name_len = struct.unpack_from("<III", raw, offset)
            name_start = offset + 12
            name_end = name_start + name_len
            if name_end <= len(raw):
                rel_name = raw[name_start:name_end].decode("utf-16-le", errors="ignore")
                if _is_patch_update_name(Path(rel_name).name):
                    return True
            if next_offset == 0:
                break
            offset += next_offset
        return False

    def _watch_dir(self, directory: Path) -> None:
        kernel32 = ctypes.windll.kernel32
        FILE_LIST_DIRECTORY = 0x0001
        FILE_SHARE_READ = 0x0001
        FILE_SHARE_WRITE = 0x0002
        FILE_SHARE_DELETE = 0x0004
        OPEN_EXISTING = 3
        FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
        NOTIFY_FLAGS = 0x00000001 | 0x00000008 | 0x00000010  # FILE_NAME | SIZE | LAST_WRITE

        # ~/.gemini holds active runtime data (transcripts, logs, cache); watch only ~/.gemini itself
        # non-recursively here since ~/.gemini/bin is already watched as its own directory.
        try:
            watch_subtree = directory.resolve() != (Path.home() / ".gemini").resolve()
        except Exception:
            watch_subtree = True

        h_dir = kernel32.CreateFileW(
            str(directory),
            FILE_LIST_DIRECTORY,
            FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
            None,
            OPEN_EXISTING,
            FILE_FLAG_BACKUP_SEMANTICS,
            None,
        )
        if h_dir in (-1, 0, None):
            return
        buf = ctypes.create_string_buffer(8192)
        bytes_returned = ctypes.c_ulong()
        try:
            while not self._stop.is_set():
                ok = kernel32.ReadDirectoryChangesW(
                    h_dir,
                    buf,
                    len(buf),
                    watch_subtree,
                    NOTIFY_FLAGS,
                    ctypes.byref(bytes_returned),
                    None,
                    None,
                )
                if not ok:
                    time.sleep(1.0)
                    continue
                if self._has_relevant_change(buf, bytes_returned.value):
                    self.change_event.set()
        except Exception:
            pass
        finally:
            try:
                kernel32.CloseHandle(h_dir)
            except Exception:
                pass

    def wait(self, timeout: float) -> bool:
        fired = self.change_event.wait(timeout=timeout)
        if fired:
            self.change_event.clear()
        return fired

    def close(self) -> None:
        self._stop.set()
        self.change_event.set()


class _InotifyWatcher:
    """Immediate directory change detector on Linux via libc inotify."""
    IN_CLOSE_WRITE = 0x00000008
    IN_MOVED_TO = 0x00000080
    IN_CREATE = 0x00000100

    def __init__(self, libc: Any, fd: int):
        self.libc = libc
        self.fd = fd
        self._wds: Dict[Path, int] = {}

    @classmethod
    def create(cls) -> Optional["_InotifyWatcher"]:
        if is_windows():
            return None
        try:
            lib_name = ctypes.util.find_library("c") or "libc.so.6"
            libc = ctypes.CDLL(lib_name, use_errno=True)
            if not hasattr(libc, "inotify_init1") or not hasattr(libc, "inotify_add_watch"):
                return None
            O_NONBLOCK = getattr(os, "O_NONBLOCK", 0o4000)
            fd = libc.inotify_init1(O_NONBLOCK)
            if fd < 0:
                return None
            return cls(libc, fd)
        except Exception:
            return None

    def sync_dirs(self, dirs: List[Path]) -> None:
        mask = self.IN_CLOSE_WRITE | self.IN_MOVED_TO | self.IN_CREATE
        for d in dirs:
            if d not in self._wds and d.is_dir():
                try:
                    wd = self.libc.inotify_add_watch(self.fd, os.fsencode(str(d)), mask)
                    if wd >= 0:
                        self._wds[d] = wd
                except Exception:
                    pass

    def wait(self, timeout: float) -> bool:
        try:
            r, _, _ = select.select([self.fd], [], [], timeout)
            if r:
                while True:
                    try:
                        chunk = os.read(self.fd, 4096)
                        if not chunk:
                            break
                    except BlockingIOError:
                        break
                return True
        except Exception:
            time.sleep(min(timeout, 2.0))
        return False

    def close(self) -> None:
        try:
            os.close(self.fd)
        except Exception:
            pass


class _StatPollWatcher:
    """Portable stat()-polling fallback (used on Termux/PRoot when inotify is unavailable)."""
    def __init__(self, interval: float = 1.5):
        self.interval = interval
        self._dirs: List[Path] = []
        self._snapshot: Dict[Path, Tuple[int, int]] = {}

    def sync_dirs(self, dirs: List[Path]) -> None:
        self._dirs = list(dirs)

    def _take_snapshot(self) -> Dict[Path, Tuple[int, int]]:
        snap: Dict[Path, Tuple[int, int]] = {}
        for d in self._dirs:
            try:
                st = d.stat()
                snap[d] = (getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9)), st.st_size)
                for item in d.iterdir():
                    if _is_patch_update_name(item.name) or item.name.lower() == "bin":
                        ist = item.stat()
                        snap[item] = (getattr(ist, "st_mtime_ns", int(ist.st_mtime * 1e9)), ist.st_size)
            except Exception:
                pass
        return snap

    def wait(self, timeout: float) -> bool:
        if not self._snapshot:
            self._snapshot = self._take_snapshot()
        deadline = time.time() + timeout
        while time.time() < deadline:
            time.sleep(min(self.interval, max(0.1, deadline - time.time())))
            cur = self._take_snapshot()
            if cur != self._snapshot:
                self._snapshot = cur
                return True
        return False

    def close(self) -> None:
        pass


def _collect_all_watch_targets(root_path: Optional[Path] = None) -> List[Path]:
    """Discover all candidate binaries plus any custom paths saved in config."""
    grouped = get_categorized_targets(root_path)
    targets: List[Path] = [b for sub in grouped.values() for b in sub]
    seen = {t.resolve() for t in targets if t.exists()}
    cfg = load_config()
    for cat, p_str in cfg.get("custom_paths", {}).items():
        p = Path(p_str)
        if p.exists():
            resolved = resolve_app_backend_binary(p, cat)
            if resolved.is_file() and _is_candidate_binary(resolved):
                r = resolved.resolve()
                if r not in seen:
                    seen.add(r)
                    targets.append(resolved)
    return targets


@_serialized_patch
def _watchdog_patch(path: Path, selections: dict, ag_active: bool, extension: bool = False) -> List[PatchResult]:
    if _watchdog_paused_for(path):
        return []
    if extension:
        return [toggle_extension_patch(path, revert=False)]
    category = classify_binary(path)
    selection = selections.get(category, {})
    results = []
    if selection.get("region", True):
        results.append(patch_file(path, region_only=True, allow_kill=False))
    if ag_active and selection.get("proxy", ag_active):
        results.append(patch_file(path, patch_proxy=True, proxy_only=True, allow_kill=False))
    if selection.get("machine", False):
        results.append(patch_machine(path, category))
    return results


def run_watch_loop(root_path: Optional[Path] = None, foreground: bool = True) -> None:
    """Restore selected patches after binary or extension updates."""
    pid_path = get_pid_path()
    pid_path.parent.mkdir(parents=True, exist_ok=True)
    pid_path.write_text(str(os.getpid()), encoding="utf-8")

    echo = foreground and sys.stdout.isatty()
    change_event = threading.Event()
    if is_windows():
        watcher: Any = _WindowsDirWatcher(change_event)
        backend_name = "ReadDirectoryChangesW"
    else:
        ino = _InotifyWatcher.create()
        if ino is not None:
            watcher = ino
            backend_name = "inotify"
        else:
            watcher = _StatPollWatcher(interval=1.5)
            backend_name = "stat-poll"

    _watch_log(f"Watcher started (PID {os.getpid()}, backend={backend_name}).", echo=echo)

    locked_retries: Dict[Path, Tuple[float, float]] = {}  # path -> (next_try_ts, backoff_sec)
    checked_cache: Dict[Path, Tuple[Tuple[int, int, int, int], bool]] = {}
    last_selections = [None]

    def _stat_sig(path: Path, ag_active: bool) -> Optional[Tuple[Tuple[int, int, int, int], bool]]:
        try:
            return _file_revision(path), ag_active
        except OSError:
            return None

    def perform_pass(reason: str) -> None:
        ag_active = bool(get_current_env_var(ENV_VAR_AG))
        current_selections = load_config().get("patch_selections", {})
        if current_selections != last_selections[0]:
            checked_cache.clear()
            last_selections[0] = current_selections
        extensions = _selected_watch_extensions(root_path, current_selections)
        targets = list(dict.fromkeys([*_collect_all_watch_targets(root_path), *extensions]))
        for stale in (checked_cache.keys() | locked_retries.keys()) - set(targets):
            checked_cache.pop(stale, None)
            locked_retries.pop(stale, None)
        patched_names: List[str] = []
        now = time.time()

        for t in targets:
            sig = _stat_sig(t, ag_active)
            if sig is None:
                checked_cache.pop(t, None)
                continue
            if checked_cache.get(t) == sig:
                continue

            if t in locked_retries and now < locked_retries[t][0]:
                continue
            results = _watchdog_patch(t, current_selections, ag_active, extension=t in extensions)
            if isinstance(results, PatchResult):
                results = [results]
            errors = [r for r in results if r.error]
            if errors:
                if any(r.locked for r in errors):
                    _, prev_backoff = locked_retries.get(t, (0.0, 1.0))
                    next_backoff = min(30.0, prev_backoff * 2.0)
                    locked_retries[t] = (now + next_backoff, next_backoff)
                permanent = [r.error for r in errors if not r.locked]
                if permanent:
                    _watch_log(f"Patch error on {t}: {'; '.join(permanent)}", echo=echo)
                if all(r.unsupported for r in errors):
                    checked_cache[t] = sig
                    locked_retries.pop(t, None)
            else:
                locked_retries.pop(t, None)
                new_sig = _stat_sig(t, ag_active)
                if new_sig is not None:
                    checked_cache[t] = new_sig
                if any(not r.already_patched for r in results):
                    patched_names.append(t.name)
                    _watch_log(f"Auto-patched {t} ({reason}).", echo=echo)

        if patched_names:
            summary = ", ".join(patched_names)
            send_notification("Antigravity Auto-Patched", f"Patched after update: {summary}")

    try:
        watcher.sync_dirs(_get_watch_directories(root_path))
        perform_pass("startup")

        while True:
            # Compute wait timeout based on locked retry queue
            wait_timeout = 60.0
            if locked_retries:
                soonest = min(ts for ts, _ in locked_retries.values())
                wait_timeout = max(0.5, min(15.0, soonest - time.time()))

            event_fired = watcher.wait(wait_timeout)
            if event_fired:
                # Short debounce so installers/updaters finish writing binaries & sidecars
                time.sleep(1.5)
                watcher.sync_dirs(_get_watch_directories(root_path))
                perform_pass("fs-event")
            else:
                watcher.sync_dirs(_get_watch_directories(root_path))
                perform_pass("periodic-check")
    except KeyboardInterrupt:
        _watch_log("Watcher stopped by user.", echo=echo)
    finally:
        watcher.close()
        try:
            pid_path.unlink(missing_ok=True)
        except Exception:
            pass


class AppState:
    """In-memory cache for environment variables and binary inspection results."""
    def __init__(self, root_path: Optional[Path] = None, auto_refresh: bool = True):
        self.root_path = root_path
        self.ag_env = None
        self.https_env = None
        self.node_tls_env = None
        self.ag_saved_url = DEFAULT_PROXY_URL
        self.https_saved_url = DEFAULT_PROXY_URL
        self.auto_patch = False
        self.notifications = True
        self.watcher_pid: Optional[int] = None
        self.apps: Dict[str, dict] = {
            cat: {"target": None, "status": None, "scanning": not auto_refresh}
            for cat in ALL_CATEGORIES
        }
        cfg = load_config()
        self.custom_paths: Dict[str, Path] = {
            cat: Path(p) for cat, p in cfg.get("custom_paths", {}).items() if p
        }
        self.auto_patch = bool(cfg.get("auto_patch", False))
        self.notifications = bool(cfg.get("notifications", True))
        if auto_refresh:
            self.refresh()

    def refresh(self, progress_cb: Optional[Callable[[str], None]] = None, sync_proxy: bool = True):
        """Perform disk scan and registry queries only when explicitly requested."""
        if progress_cb:
            progress_cb("Reading environment variables...")
        self.ag_env = get_current_env_var(ENV_VAR_AG)
        self.https_env = get_current_env_var(ENV_VAR_HTTPS)
        self.node_tls_env = get_current_env_var(ENV_VAR_NODE_TLS)
        cfg = load_config()
        self.auto_patch = bool(cfg.get("auto_patch", False))
        self.notifications = bool(cfg.get("notifications", True))
        self.watcher_pid = get_watcher_pid()
        if self.ag_env:
            self.ag_saved_url = self.ag_env
        if self.https_env:
            self.https_saved_url = self.https_env

        ag_active = bool(self.ag_env)

        if progress_cb:
            progress_cb("Scanning installation directories for binaries...")
        grouped = get_categorized_targets(self.root_path)
        for cat in ALL_CATEGORIES:
            targets = grouped.get(cat, [])
            if not targets and cat in self.custom_paths:
                cp = self.custom_paths[cat]
                if cp and cp.exists():
                    targets = [cp]
            if targets:
                t = targets[0]
                st = get_binary_status(t, ag_enabled=ag_active, progress_cb=progress_cb)
                self.apps[cat] = {"target": t, "status": st, "scanning": False}
            else:
                self.apps[cat] = {"target": None, "status": None, "scanning": False}
        extensions = find_antigravity_extensions(self.root_path)
        for cat in EXTENSION_CATEGORIES:
            target = extensions.get(cat)
            status = None
            if target:
                try:
                    status = _extension_patch(target.read_bytes())[0]
                except OSError:
                    status = "Read error"
            self.apps[cat] = {"target": target, "extension_status": status}


def find_antigravity_extensions(root: Optional[Path] = None) -> Dict[str, Path]:
    """Find each host's newest Google Antigravity extension using its manifest."""
    homes = [Path.home()] if is_windows() else _get_linux_home_dirs()
    vscode_roots = [home / folder / "extensions" for home in homes for folder in
                    (".vscode", ".vscode-insiders", ".vscode-oss", ".vscode-server", ".vscode-server-insiders")]
    if os.environ.get("VSCODE_EXTENSIONS"):
        vscode_roots.insert(0, Path(os.environ["VSCODE_EXTENSIONS"]).expanduser())
    ide_roots = [root] if root else get_candidate_install_dirs()
    if not root and sys.platform == "darwin":
        ide_roots += [base / "Antigravity IDE.app" for base in (Path("/Applications"), Path.home() / "Applications")]
    bundled_roots = [folder / relative for folder in ide_roots
                     for relative in ("resources/app/extensions", "Contents/Resources/app/extensions")]
    bundled_roots += [home / ".antigravity-ide" / "extensions" for home in homes]
    groups = {
        AppCategory.VSCODE_EXTENSION: [(parent, "google.google-antigravity*") for parent in vscode_roots],
        AppCategory.IDE_EXTENSION: [(parent, pattern) for parent in bundled_roots
                                    for pattern in ("agy", "antigravity", "google.google-antigravity*")],
    }
    found = {}
    for category, roots in groups.items():
        candidates = []
        for parent, pattern in roots:
            for directory in sorted(parent.glob(pattern)):
                try:
                    manifest = json.loads((directory / "package.json").read_text(encoding="utf-8-sig"))
                    if not isinstance(manifest, dict) or manifest.get("publisher") != "google":
                        continue
                    if manifest.get("name") not in ("google-antigravity", "antigravity", "agy"):
                        continue
                    entry = manifest.get("main")
                    if not isinstance(entry, str) or not entry:
                        continue
                    target = (directory / entry).resolve()
                    if not target.suffix:
                        target = target.with_suffix(".js")
                    if not target.is_relative_to(directory.resolve()) or target.suffix not in (".js", ".cjs"):
                        continue
                    if category == AppCategory.IDE_EXTENSION and target.is_file():
                        loader = (directory / "vscode" / "extension.js").resolve()
                        if (loader.is_relative_to(directory.resolve()) and loader.is_file()
                                and b'require("../vscode/extension.js")' in target.read_bytes()
                                and target.parent == (directory / "dist").resolve()):
                            target = loader
                    if target.is_file():
                        candidates.append((parse_version(str(manifest.get("version", ""))), target))
                except (OSError, ValueError):
                    continue
        if candidates:
            found[category] = max(candidates, key=lambda candidate: candidate[0])[1]
    return found


def _selected_watch_extensions(root: Optional[Path], selections: dict) -> List[Path]:
    owners = {
        AppCategory.IDE_EXTENSION: AppCategory.IDE,
        AppCategory.VSCODE_EXTENSION: AppCategory.VSCODE_EXTENSION,
    }
    if not any(selections.get(owner, {}).get("keep_backend") for owner in owners.values()):
        return []
    return [path for category, path in find_antigravity_extensions(root).items()
            if selections.get(owners[category], {}).get("keep_backend")]


# Backend retention rules adapted from AvenCores Open AG Patcher (GPL-3.0).
_EXT_INSTALL = re.compile(
    rb"""outputChannel\s*\.\s*appendLine\s*\(\s*(['"])\[INSTALL\]\s*Checking Antigravity releases[^'"]*\1\s*\)\s*;"""
)
_EXT_CHANNEL = re.compile(
    rb"const\s+isChannelChanged\s*=\s*manifestFetched\s*&&\s*lastInstalledUrl\s*!==\s*releaseBaseUrl\s*;"
)
_EXT_KEEP_BACKEND = (
    b"{const __primary=options.targetPathOverride||getInstalledTargetPath();"
    b"const __candidates=[__primary,"
    b"(0,path_1.join)((0,path_1.dirname)(__primary),'antigravity'+((0,path_1.extname)(__primary)||''))];"
    b"for(const __p of __candidates){if(__p&&await pathExists(__p)){"
    b"outputChannel.appendLine('[INSTALL] Existing binary found at '+__p+'. "
    b"Skipping version check and re-download.');return __p;}}}"
)
_EXT_KEEP_CHANNEL = b"const isChannelChanged = false;"
_EXT_VALID_BACKEND = re.compile(
    rb"const\s+existingValidVersion\s*=\s*await\s+verifyBinaryVersion"
    rb"\(installPath,\s*exports\.MIN_AGY_VERSION,\s*outputChannel\);"
)
_EXT_REUSE_VALID = b"\n    if (existingValidVersion) { return installPath; } /* agy-patcher: keep backend */"
_IDE_INSTALL_START = re.compile(
    rb"let la=t!=null\?t:Ac\(\),ua=\(0,pa\.dirname\)\(la\);"
    rb"(?=b\(await c\(gd\(ua,ta\)\)\)\|\|\(b\(await c\(Mc\(ua,m\)\)\),"
    rb"b\(await c\(Pc\(ua,m,\{maxAgeMs:0\}\)\)\),b\(await c\(wd\(la,m,ta\)\)\)\);)"
)
_IDE_REUSE_VALID = (
    b"/* agy-patcher: keep IDE backend */"
    b"if(!B){const agyPatcherLocal=b(await c(dc(la,cb.MIN_AGY_VERSION,m)));"
    b'if(agyPatcherLocal.valid===!0&&agyPatcherLocal.version){'
    b'm.appendLine("[INSTALL] Keep backend: using the existing Antigravity backend.");'
    b'H==null||H({cacheHit:!0,downloadReason:"up_to_date"});return la;}}'
)


def _extension_patch(data: bytes) -> Tuple[str, bytes]:
    """Match a known installer layout before preparing the patch."""
    if _IDE_REUSE_VALID in data:
        original = data.replace(_IDE_REUSE_VALID, b"", 1)
        if _IDE_REUSE_VALID in original:
            return "Partial or ambiguous", data
        if _extension_patch(original) == ("Available", data):
            return "Applied", data
        return "Partial or ambiguous", data
    ide_anchors = list(_IDE_INSTALL_START.finditer(data))
    if ide_anchors:
        if len(ide_anchors) != 1 or b"cb.checkBinaryVersion=dc" not in data:
            return "Ambiguous build", data
        offset = ide_anchors[0].end()
        if not re.search(rb"dc\(la,cb\.MIN_AGY_VERSION,\s*m,\{forceVersionCheck:B\}\)",
                         data[offset:offset + 4096]):
            return "Unsupported build", data
        return "Available", data[:offset] + _IDE_REUSE_VALID + data[offset:]
    installs = list(_EXT_INSTALL.finditer(data))
    validated = list(_EXT_VALID_BACKEND.finditer(data))
    channels = list(_EXT_CHANNEL.finditer(data))
    if _EXT_REUSE_VALID in data:
        applied = (len(validated) == len(channels) == len(installs) == 1
                   and validated[0].end() < channels[0].start() < installs[0].start()
                   and data.startswith(_EXT_REUSE_VALID, validated[0].end())
                   and data.count(_EXT_REUSE_VALID) == 1)
        return ("Applied" if applied else "Partial or ambiguous"), data
    if _EXT_KEEP_BACKEND in data or _EXT_KEEP_CHANNEL in data:
        applied = (len(installs) == 1 and data.startswith(_EXT_KEEP_BACKEND, installs[0].end())
                   and data.count(_EXT_KEEP_CHANNEL) == 1 and not _EXT_CHANNEL.search(data))
        return ("Applied" if applied else "Partial or ambiguous"), data
    if len(installs) != 1 or len(channels) != 1:
        return ("Ambiguous build" if len(installs) > 1 or len(channels) > 1 else "Unsupported build"), data
    if validated:
        if len(validated) != 1 or not validated[0].end() < channels[0].start() < installs[0].start():
            return "Ambiguous build", data
        offset = validated[0].end()
        return "Available", data[:offset] + _EXT_REUSE_VALID + data[offset:]
    patched = _EXT_CHANNEL.sub(_EXT_KEEP_CHANNEL, data)
    if any(token not in data for token in (b"options.targetPathOverride", b"getInstalledTargetPath",
                                           b"path_1.join", b"pathExists")):
        return "Unsupported build", data
    anchor = _EXT_INSTALL.search(patched)
    return "Available", patched[:anchor.end()] + _EXT_KEEP_BACKEND + patched[anchor.end():]


@_serialized_patch
def toggle_extension_patch(path: Path, revert: Optional[bool] = None) -> PatchResult:
    """Apply the extension patch or restore a backup matching the current file."""
    result = PatchResult(path)
    key = hashlib.sha256(os.path.normcase(str(path.resolve())).encode("utf-8")).hexdigest()
    backup = get_state_dir() / "extension-patches" / f"{key}.bak"
    tmp = path.with_suffix(f".{os.getpid()}.agtmp")
    try:
        data = path.read_bytes()
        status, updated = _extension_patch(data)
        if (status == "Applied" and revert is False) or (status == "Available" and revert is True):
            result.already_patched = True
            return result
        if status == "Applied":
            original = backup.read_bytes()
            if _extension_patch(original) != ("Available", data):
                raise ValueError("Backup does not match the installed extension")
            updated = original
        elif status == "Available":
            backup.parent.mkdir(parents=True, exist_ok=True)
            backup_tmp = backup.with_suffix(f".{os.getpid()}.tmp")
            try:
                backup_tmp.write_bytes(data)
                os.replace(backup_tmp, backup)
            finally:
                backup_tmp.unlink(missing_ok=True)
        else:
            result.unsupported = True
            result.error = status
            return result
        try:
            tmp.write_bytes(updated)
            shutil.copystat(path, tmp)
            if path.read_bytes() != data:
                result.locked = True
                result.error = "Extension changed during patching. Try again shortly."
                return result
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    except (OSError, ValueError) as exc:
        result.locked = getattr(exc, "winerror", None) in (32, 33)
        result.error = str(exc)
    return result


def run_interactive_tui(root_path: Optional[Path] = None):
    """Full-featured interactive TUI engine with in-memory caching and zero-flicker redraw."""
    if not is_windows() and not ensure_interactive_stdin():
        print("[!] Interactive terminal (/dev/tty) is not available. Run with --status or --patch for CLI mode.")
        return

    reader = KeyReader()
    state = AppState(root_path, auto_refresh=False)

    expanded: Optional[str] = None
    machine_status_cache: Dict[Tuple[Path, str], str] = {}
    pending_scans: List[Tuple[Path, str]] = []
    changed_selections: Set[str] = set()
    active_scan: Optional[Tuple[Tuple[Path, str], subprocess.Popen, float]] = None
    selected_idx = 0
    scroll_top = 0
    feedback = ""
    feedback_color = Colors.GRAY

    def stop_scan() -> None:
        nonlocal active_scan
        if active_scan:
            _, process, _ = active_scan
            if process.poll() is None:
                process.kill()
            process.communicate()
            active_scan = None

    def queue_scans() -> None:
        stop_scan()
        machine_status_cache.clear()
        pending_scans[:] = [(info["target"], cat) for cat, info in state.apps.items()
                            if cat in ALL_CATEGORIES and info.get("target")]
        machine_status_cache.update(dict.fromkeys(pending_scans, "Checking…"))

    def poll_scans() -> bool:
        """Collect results without waiting and start the next read-only scan."""
        nonlocal active_scan
        updated = False
        if active_scan:
            key, process, deadline = active_scan
            if process.poll() is None and time.monotonic() < deadline:
                return False
            if process.poll() is None:
                stop_scan()
                status = "Scan timed out"
            else:
                stdout, _ = process.communicate()
                status = stdout.strip() if process.returncode == 0 else "Scan failed"
                active_scan = None
            if machine_status_cache.get(key) == "Checking…":
                machine_status_cache[key] = status or "Scan failed"
                updated = True
        while pending_scans and not active_scan:
            key = pending_scans.pop(0)
            if machine_status_cache.get(key) != "Checking…":
                continue
            path, category = key
            try:
                process = subprocess.Popen(
                    get_self_launch_command() + ["--internal-machine-status", category, str(path)],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    env=_clean_subprocess_env(), encoding="utf-8",
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
                active_scan = (key, process, time.monotonic() + 90)
            except OSError:
                machine_status_cache[key] = "Scan failed"
                updated = True
        return updated

    def extension_info(category: str) -> dict:
        if category == AppCategory.IDE:
            return state.apps.get(AppCategory.IDE_EXTENSION, {})
        if category == AppCategory.VSCODE_EXTENSION:
            return state.apps.get(category, {})
        return {}

    def can_expand(category: str) -> bool:
        return bool(state.apps.get(category, {}).get("target") or extension_info(category).get("target"))

    def is_checking(category: str) -> bool:
        target = state.apps.get(category, {}).get("target")
        return bool(target and any(path == target and status == "Checking…"
                                   for (path, _), status in machine_status_cache.items()))

    def menu_items() -> List[dict]:
        """Build navigable rows for the current expanded applications."""
        rows = [
            {"type": "proxy_ag"}, {"type": "proxy_https"}, {"type": "node_tls"},
        ]
        for cat in (*ALL_CATEGORIES, AppCategory.VSCODE_EXTENSION):
            rows.append({"type": "app", "category": cat})
            if cat == expanded and cat in ALL_CATEGORIES and state.apps[cat].get("target"):
                for patch_name in ("region", "machine", "proxy"):
                    rows.append({"type": "patch_option", "category": cat, "patch": patch_name})
            if cat == expanded and extension_info(cat).get("target"):
                rows.append({"type": "patch_option", "category": cat, "patch": "keep_backend"})
        rows.extend([
            {"type": "auto_patch"}, {"type": "notifications"},
        ])
        return rows

    def render_frame(activity_line: Optional[str] = None) -> None:
        """Render the main screen without wrapping rows or jumping the viewport."""
        nonlocal scroll_top
        rows = menu_items()
        cfg = load_config()
        columns, terminal_height = shutil.get_terminal_size(fallback=(80, 24))
        width = max(1, columns - 1)
        lines: List[Tuple[Optional[int], str]] = []

        def fit(value: str, limit: int) -> str:
            value = re.sub(r"[\x00-\x1f\x7f]", " ", value)
            return value if len(value) <= limit else value[:max(0, limit - 1)] + "…"

        def section(title: str) -> None:
            lines.append((None, f"{Colors.GRAY}{fit(title, width)}{Colors.RESET}"))

        def highlight_applied(value: str, kind: str) -> str:
            # Reset only the foreground so the focused row keeps its inverse style.
            if kind == "app":
                return " · ".join(
                    f"{Colors.GREEN}{part.rstrip()}\033[39m{part[len(part.rstrip()):]}"
                    if part.startswith("✓ ") else part
                    for part in value.split(" · ")
                )
            if kind == "patch_option" and value.startswith("Applied"):
                return f"{Colors.GREEN}Applied\033[39m{value[len('Applied'):]}"
            return value

        for idx, item in enumerate(rows):
            kind = item["type"]
            cat = item.get("category")
            info = state.apps.get(cat, {}) if cat else {}
            target = info.get("target")
            st = info.get("status") or {}
            selection = cfg.get("patch_selections", {}).get(cat, {})
            status = ""
            if kind == "proxy_ag":
                section("PROXY & ENVIRONMENT")
                label = f"{ENV_VAR_AG} address"
                status = state.ag_env or "Not set"
            elif kind == "proxy_https":
                label = ENV_VAR_HTTPS
                status = state.https_env or "Not set"
            elif kind == "node_tls":
                label = ENV_VAR_NODE_TLS
                status = state.node_tls_env or "Not set"
            elif kind == "app":
                if cat == AppCategory.DESKTOP:
                    section("APPLICATIONS")
                marker = ("▾" if cat == expanded else "▸") if can_expand(cat) else "·"
                label = f"{marker} {cat}"
                if info.get("scanning"):
                    status = "Scanning…"
                elif not target:
                    if can_expand(cat):
                        status = "Backend not found"
                        if extension_info(cat).get("extension_status") == "Applied":
                            status += " · ✓ Keep backend"
                    else:
                        status = "Not found"
                elif cat in EXTENSION_CATEGORIES:
                    extension_status = info["extension_status"]
                    status = "✓ Keep backend" if extension_status == "Applied" else extension_status
                else:
                    if st.get("error"):
                        status = "Read error"
                    else:
                        machine_status = machine_status_cache.get((target, cat), "Not checked")
                        applied = []
                        if st.get("has_reg_mod"):
                            applied.append("✓ Region")
                        if st.get("has_prx_mod"):
                            applied.append("✓ Proxy")
                        if machine_status == "Applied":
                            applied.append("✓ Machine")
                        if extension_info(cat).get("extension_status") == "Applied":
                            applied.append("✓ Keep backend")
                        if machine_status == "Checking…":
                            applied.append("Checking…")
                        elif machine_status not in ("Applied", "Available", "Unsupported build", "Not supported",
                                                     "Not supported on macOS (code signing)"):
                            applied.append("Machine unchecked")
                        if not applied and "[Unknown]" in st.get("region", ""):
                            applied.append("Region unknown")
                        status = " · ".join(applied) or "No patches"
            elif kind == "patch_option":
                if item["patch"] == "keep_backend":
                    status = extension_info(cat)["extension_status"]
                    mark = "-" if status not in ("Available", "Applied") else "x" if selection.get("keep_backend") else " "
                    label = f"  [{mark}] Keep backend"
                elif item["patch"] == "region":
                    label = f"  [{'x' if selection.get('region', True) else ' '}] Region patch"
                    status = "Applied" if st.get("has_reg_mod") else "Not applied"
                    if "[Unknown]" in st.get("region", ""):
                        status = "Unsupported build"
                elif item["patch"] == "machine":
                    status = machine_status_cache.get((target, cat), "Not checked")
                    label = f"  [{'x' if selection.get('machine', False) else ' '}] Machine-code patch"
                else:
                    mark = '-' if not state.ag_env else 'x' if selection.get('proxy', True) else ' '
                    label = f"  [{mark}] Use {ENV_VAR_AG}"
                    status = "Applied" if st.get("has_prx_mod") else "Not applied"
                    if not state.ag_env:
                        status = "Applied · No address" if st.get("has_prx_mod") else "Set a proxy address"
                    elif st.get("proxy_kind") == "foreign":
                        status = "Other proxy patch"
                    elif st.get("proxy_kind") == "unknown":
                        status = "Unsupported build"
                if st.get("error") and item["patch"] != "keep_backend":
                    status = "Read error"
            elif kind == "auto_patch":
                section("AUTOMATION")
                status = "Running" if state.watcher_pid else "Stopped" if state.auto_patch else "Off"
                label = f"[{'x' if state.auto_patch else ' '}] Auto-Patch Watchdog"
            elif kind == "notifications":
                label = f"[{'x' if state.notifications else ' '}] Patch notifications"
            detail_status = ""
            if kind == "app" and status and len(label) + len(status) + 4 > width:
                detail_status, status = status, ""
            status_start = len(label) + 2
            if status and width >= 32:
                status_at = min(36, max(19, width * 3 // 5))
                if kind == "app":
                    status_at = min(status_at, width - len(status))
                status_start = status_at - 2
                content = f"{fit(label, status_at - 3):<{status_at - 2}}{fit(status, width - status_at)}"
            else:
                content = fit(f"{label}  {status}".rstrip(), max(1, width - 2))
            is_focused = idx == selected_idx
            if is_focused:
                content = content.ljust(max(0, width - 2))
            if status:
                content = content[:status_start] + highlight_applied(content[status_start:], kind)
            if is_focused:
                row = f"\033[7m› {content}{Colors.RESET}"
            else:
                row = f"  {content}"
            lines.append((idx, row))
            if detail_status:
                detail = highlight_applied(fit(detail_status, max(1, width - 4)), kind)
                lines.append((None, f"    {detail}"))
            if kind == "app" and cat == expanded:
                paths = [target]
                if cat == AppCategory.IDE:
                    paths.append(extension_info(cat).get("target"))
                indent = " " * min(4, width - 1)
                path_width = width - len(indent)
                for file_path in paths:
                    if not file_path:
                        continue
                    path = re.sub(r"[\x00-\x1f\x7f]", " ", str(file_path))
                    for offset in range(0, len(path), path_width):
                        part = path[offset:offset + path_width]
                        lines.append((None, f"{Colors.GRAY}{indent}{part}{Colors.RESET}"))

        height = max(1, terminal_height - 4)
        selected_line = next((i for i, (idx, _) in enumerate(lines) if idx == selected_idx), 0)
        scroll_top = min(scroll_top, max(0, len(lines) - height), selected_line)
        scroll_top = max(scroll_top, selected_line - height + 1)
        visible = [line for _, line in lines[scroll_top:scroll_top + height]]
        hint = "↑↓ Move  ←→ Details  Enter  R Refresh  Q Quit"
        message = activity_line if activity_line is not None else feedback
        focused = rows[min(selected_idx, len(rows) - 1)]
        if focused["type"] == "patch_option":
            hint = "↑↓ Move  Enter/Space Toggle  R Refresh  Q Quit"
        if not message and focused.get("patch") == "keep_backend":
            message = "Can skip automatic backend updates."
        if focused["type"] == "app":
            cat = focused["category"]
            hint = ("Enter Apply/Revert  U Undo  R Refresh  Q Quit" if state.apps.get(cat, {}).get("target")
                    else "Enter Set custom path  R Refresh  Q Quit")
            if cat in EXTENSION_CATEGORIES and not state.apps.get(cat, {}).get("target"):
                hint = "↑↓ Move  R Refresh  Q Quit"
            elif can_expand(cat) and not state.apps.get(cat, {}).get("target"):
                hint = "Enter Apply/Revert  U Undo  R Refresh  Q Quit"
            if is_checking(cat):
                hint = "Checking… Actions paused  R Refresh  Q Quit"
        buf = [f"{Colors.BOLD}{fit(f'Antigravity Patcher  v{__version__}', width)}{Colors.RESET}"]
        buf.extend(visible)
        buf.append(f"{feedback_color}{fit(message, width)}{Colors.RESET}")
        buf.append(f"{Colors.GRAY}{fit(hint, width)}{Colors.RESET}")
        move_cursor_home()
        sys.stdout.write("\n".join(line + "\033[K" for line in buf) + "\n\033[J")
        sys.stdout.flush()

    def run_with_spinner(
        initial_msg: str,
        task_fn: Callable[[Callable[[str], None]], Optional[Tuple[bool, str]]]
    ) -> None:
        """Keep progress and the result visible in the footer."""
        nonlocal feedback, feedback_color
        step_lock = threading.Lock()
        current_step = [initial_msg]
        outcome: List[Optional[Tuple[bool, str]]] = [None]

        def update_step(msg: str) -> None:
            with step_lock:
                current_step[0] = msg

        def worker() -> None:
            try:
                outcome[0] = task_fn(update_step)
            except Exception as exc:
                outcome[0] = (False, f"Error: {exc}")

        render_frame(initial_msg)
        t = threading.Thread(target=worker, daemon=True)
        t.start()

        frame_idx = 0
        while t.is_alive():
            frame = SPINNER_FRAMES[frame_idx % len(SPINNER_FRAMES)]
            with step_lock:
                msg = current_step[0]
            render_frame(f"{frame} {msg}")
            frame_idx += 1
            t.join(timeout=0.12)

        res = outcome[0]
        if res is not None:
            ok, done_msg = res
            feedback_color = Colors.GREEN if ok else Colors.RED
            feedback = done_msg

    def apply_or_revert_locked(cat: str, target: Optional[Path], progress: Callable[[str], None],
                               force_revert: bool) -> Tuple[bool, str]:
        selection = load_config().get("patch_selections", {}).get(cat, {})
        extension = extension_info(cat)
        extension_path = extension.get("target")
        extension_status = _extension_patch(extension_path.read_bytes())[0] if extension_path else None
        keep_backend = bool(selection.get("keep_backend") and extension_status in ("Applied", "Available"))
        binary = target if cat in ALL_CATEGORIES else None
        status = (get_binary_status(binary, ag_enabled=bool(state.ag_env), progress_cb=progress)
                  if binary else {})
        if status.get("error"):
            return False, status["error"]
        region = bool(binary and selection.get("region", True))
        proxy = bool(binary and selection.get("proxy", bool(state.ag_env))
                     and (state.ag_env or status["has_prx_mod"]))
        machine = bool(binary and selection.get("machine", False))
        machine_status = "Not supported"
        if binary:
            progress("Checking machine-code patch status…")
            machine_status = machine_patch_status(binary, cat)
            machine_status_cache[(binary, cat)] = machine_status
            if machine_status.startswith("Error:"):
                return False, machine_status
        applied = (
            bool(status.get("has_reg_mod")),
            bool(status.get("has_prx_mod")),
            machine_status in ("Applied", "Partial or ambiguous"),
            extension_status in ("Applied", "Partial or ambiguous"),
        )
        selected = (region, proxy, machine, keep_backend)
        if not any(applied) and not any(selected):
            return False, "No patches selected or applied."
        revert_all = force_revert or not any(selected) or (selected == applied and cat not in changed_selections)
        desired = (False, False, False, False) if revert_all else selected
        change_region, change_proxy, change_machine, change_extension = (
            current != wanted for current, wanted in zip(applied, desired)
        )

        results = []
        if change_region:
            results.append(patch_file(binary, unpatch=not desired[0], region_only=True, progress_cb=progress))
        if change_proxy:
            results.append(patch_file(binary, unpatch=not desired[1], patch_proxy=desired[1],
                                      proxy_only=True, progress_cb=progress))
        if change_machine:
            progress("Applying machine-code patch…" if desired[2] else "Reverting machine-code patch…")
            result = patch_machine(binary, cat, revert=not desired[2])
            results.append(result)
            if not result.error:
                machine_status_cache[(binary, cat)] = "Applied" if desired[2] else "Available"
        if binary:
            if revert_all and (not results or any(not result.error for result in results)):
                _record_manual_patch(binary, revert=True)
            elif not revert_all and all(not result.error for result in results):
                _record_manual_patch(binary, revert=False)
        if change_extension:
            progress("Updating extension…")
            result = toggle_extension_patch(extension_path, revert=not desired[3])
            if not result.error:
                _record_manual_patch(extension_path, revert=not desired[3])
            results.append(result)
        errors = [result.error for result in results if result.error]
        if errors:
            return False, "; ".join(errors)
        message = "All patches reverted." if revert_all else "Selected patches applied."
        if binary and revert_all and any(applied[:3]):
            message += " Auto-patch paused for this file."
        return True, message + (" Reload the host." if change_extension else "")

    def apply_or_revert(cat: str, target: Optional[Path], progress: Callable[[str], None],
                        force_revert: bool = False) -> Tuple[bool, str]:
        with contextlib.ExitStack() as locks:
            progress("Waiting for patch locks…")
            if target and cat in ALL_CATEGORIES:
                locks.enter_context(_target_lock(target, timeout=8))
            extension_path = extension_info(cat).get("target")
            if extension_path:
                locks.enter_context(_target_lock(extension_path, timeout=8))
            outcome = apply_or_revert_locked(cat, target, progress, force_revert)
        if outcome[0]:
            changed_selections.discard(cat)
        state.refresh(progress_cb=progress, sync_proxy=False)
        return outcome

    # Switch to alternate screen buffer and immediately render frame while scanning
    enter_alternate_screen()

    try:
        run_with_spinner(
            "Initializing and scanning binaries...",
            lambda cb: (state.refresh(progress_cb=cb), (True, "Status scan complete."))[1]
        )
        queue_scans()

        while True:
            poll_scans()
            items = menu_items()
            selected_idx = min(selected_idx, len(items) - 1)
            render_frame()

            # Read key
            try:
                while True:
                    key = reader.read_key(timeout=0.15 if active_scan else None)
                    if key or poll_scans():
                        break
            except KeyboardInterrupt:
                break

            curr = items[selected_idx]
            if key in ("UP", "w", "W", "k", "K"):
                selected_idx = (selected_idx - 1) % len(items)
            elif key in ("DOWN", "s", "S", "j", "J"):
                selected_idx = (selected_idx + 1) % len(items)
            elif key in ("QUIT", "q", "Q"):
                break
            elif key in ("REFRESH", "r", "R"):
                def _refresh(cb: Callable[[str], None]) -> Tuple[bool, str]:
                    state.refresh(progress_cb=cb)
                    return True, "Status refreshed."

                run_with_spinner("Refreshing status...", _refresh)
                queue_scans()
                updated_items = menu_items()
                if curr in updated_items:
                    selected_idx = updated_items.index(curr)
                elif curr.get("category"):
                    selected_idx = updated_items.index({"type": "app", "category": curr["category"]})
            elif key == "LEFT" and expanded and curr.get("category") == expanded:
                selected_idx = next(i for i, item in enumerate(items)
                                    if item["type"] == "app" and item["category"] == expanded)
                expanded = None
            elif key in ("SPACE", "ENTER") or (
                key == "RIGHT" and curr["type"] == "app"
                and curr["category"] != expanded and can_expand(curr["category"])
            ) or (
                key in ("u", "U") and curr["type"] == "app" and can_expand(curr["category"])
            ):
                t = curr["type"]
                if t == "proxy_ag":
                    reader.flush()
                    set_cursor_visible(True)
                    print(f"\nEnter {ENV_VAR_AG} address (blank clears it): ", end="", flush=True)
                    try:
                        target_url = input().strip()
                    except (EOFError, KeyboardInterrupt):
                        target_url = None
                    set_cursor_visible(False)
                    clear_screen()
                    if target_url is not None:
                        def _set_ag(cb: Callable[[str], None]) -> Tuple[bool, str]:
                            ok = set_env_var(ENV_VAR_AG, target_url or None, progress_cb=cb)
                            state.refresh(progress_cb=cb, sync_proxy=False)
                            return ok, ("Proxy address updated." if ok else "Failed to update proxy address.")
                        run_with_spinner("Updating proxy address...", _set_ag)

                elif t == "proxy_https":
                    if state.https_env:
                        def _disable_https(cb: Callable[[str], None]) -> Tuple[bool, str]:
                            ok = set_env_var(ENV_VAR_HTTPS, None, progress_cb=cb)
                            state.refresh(progress_cb=cb)
                            return (ok, f"Disabled {ENV_VAR_HTTPS}." if ok else f"Failed to disable {ENV_VAR_HTTPS}.")
                        run_with_spinner(f"Disabling {ENV_VAR_HTTPS}...", _disable_https)
                    else:
                        reader.flush()
                        set_cursor_visible(True)
                        print(f"\nEnter proxy address for {ENV_VAR_HTTPS} [default: {state.https_saved_url}]: ", end="", flush=True)
                        target_url_h: Optional[str] = None
                        try:
                            val = input().strip()
                            target_url_h = val if val else state.https_saved_url
                        except Exception:
                            pass
                        set_cursor_visible(False)
                        clear_screen()
                        if target_url_h:
                            def _enable_https(cb: Callable[[str], None]) -> Tuple[bool, str]:
                                ok = set_env_var(ENV_VAR_HTTPS, target_url_h, progress_cb=cb)
                                state.refresh(progress_cb=cb)
                                return (ok, f"Set {ENV_VAR_HTTPS} = {target_url_h}" if ok else f"Failed to set {ENV_VAR_HTTPS}.")
                            run_with_spinner(f"Setting {ENV_VAR_HTTPS}...", _enable_https)

                elif t == "node_tls":
                    if state.node_tls_env is not None:
                        def _disable_tls(cb: Callable[[str], None]) -> Tuple[bool, str]:
                            ok = set_env_var(ENV_VAR_NODE_TLS, None, progress_cb=cb)
                            state.refresh(progress_cb=cb, sync_proxy=False)
                            return (ok, f"Removed {ENV_VAR_NODE_TLS}." if ok else f"Failed to remove {ENV_VAR_NODE_TLS}.")
                        run_with_spinner(f"Removing {ENV_VAR_NODE_TLS}...", _disable_tls)
                    else:
                        def _enable_tls(cb: Callable[[str], None]) -> Tuple[bool, str]:
                            ok = set_env_var(ENV_VAR_NODE_TLS, "0", progress_cb=cb)
                            state.refresh(progress_cb=cb, sync_proxy=False)
                            return (ok, f"Set {ENV_VAR_NODE_TLS}=0." if ok else f"Failed to set {ENV_VAR_NODE_TLS}.")
                        run_with_spinner(f"Setting {ENV_VAR_NODE_TLS}=0...", _enable_tls)

                elif t == "app":
                    cat = curr["category"]
                    app_data = state.apps.get(cat)
                    if key == "RIGHT":
                        expanded = cat
                        selected_idx = menu_items().index(curr)
                        # Make room for the paths and options directly below the header.
                        scroll_top = sys.maxsize
                    elif can_expand(cat):
                        if key in ("ENTER", "u", "U"):
                            if is_checking(cat):
                                continue
                            run_with_spinner("Processing selected patches…",
                                             lambda cb: apply_or_revert(cat, (app_data or {}).get("target"), cb,
                                                                        force_revert=key != "ENTER"))
                    elif key == "ENTER" and cat not in EXTENSION_CATEGORIES:
                        # Prompt user for custom path if not found
                        reader.flush()
                        set_cursor_visible(True)
                        print(f"\n{cat} binary not found automatically.")
                        print("Enter path to executable binary or directory (press Enter to cancel): ", end="", flush=True)
                        custom_val = ""
                        try:
                            custom_val = input().strip()
                        except Exception:
                            pass
                        set_cursor_visible(False)
                        clear_screen()
                        if custom_val:
                            def _custom_patch(cb: Callable[[str], None]) -> Tuple[bool, str]:
                                cb(f"Searching for binary in {custom_val}...")
                                p = Path(custom_val.strip('\'"')).resolve()
                                candidate: Optional[Path] = None
                                resolved = resolve_app_backend_binary(p, cat)
                                if resolved.is_file() and _is_candidate_binary(resolved):
                                    candidate = resolved
                                elif p.is_dir() and p.exists():
                                    bins = find_target_binaries(p)
                                    if bins:
                                        matched = [b for b in bins if classify_binary(b) == cat]
                                        candidate = matched[0] if matched else bins[0]
                                if not candidate:
                                    return (False, "No valid binary found at specified path.")
                                state.custom_paths[cat] = candidate
                                cfg_cp = load_config()
                                cfg_cp.setdefault("custom_paths", {})[cat] = str(candidate)
                                save_config(cfg_cp)
                                state.refresh(progress_cb=cb, sync_proxy=False)
                                return (True, f"Found {candidate.name}. Open the application to select patches.")

                            run_with_spinner("Locating custom binary...", _custom_patch)

                elif t == "patch_option" and key in ("SPACE", "ENTER"):
                    cat = curr["category"]
                    patch_name = curr["patch"]
                    if patch_name == "proxy" and not state.ag_env:
                        run_with_spinner("Checking proxy...", lambda cb: (False, "Set a proxy address first."))
                    elif patch_name == "keep_backend" and extension_info(cat)["extension_status"] not in ("Available", "Applied"):
                        continue
                    else:
                        cfg = load_config()
                        entry = cfg.setdefault("patch_selections", {}).setdefault(cat, {})
                        default = patch_name == "region" or (patch_name == "proxy" and bool(state.ag_env))
                        entry[patch_name] = not bool(entry.get(patch_name, default))
                        if save_config(cfg):
                            changed_selections.add(cat)
                            feedback, feedback_color = "Selection saved.", Colors.GREEN
                        else:
                            feedback, feedback_color = "Failed to save selection.", Colors.RED

                elif t == "auto_patch":
                    if state.auto_patch:
                        def _disable_auto(cb: Callable[[str], None]) -> Tuple[bool, str]:
                            cb("Stopping watcher and removing auto-start...")
                            ok, msg = disable_auto_patch()
                            state.refresh(progress_cb=cb, sync_proxy=False)
                            return ok, msg
                        run_with_spinner("Disabling Auto-Patch Watchdog...", _disable_auto)
                    else:
                        def _enable_auto(cb: Callable[[str], None]) -> Tuple[bool, str]:
                            cb("Registering auto-start and starting watcher...")
                            ok, msg = enable_auto_patch()
                            state.refresh(progress_cb=cb, sync_proxy=False)
                            return ok, msg
                        run_with_spinner("Enabling Auto-Patch Watchdog...", _enable_auto)

                elif t == "notifications":
                    def _toggle_notify(cb: Callable[[str], None]) -> Tuple[bool, str]:
                        cfg_n = load_config()
                        new_val = not bool(cfg_n.get("notifications", True))
                        cfg_n["notifications"] = new_val
                        ok = save_config(cfg_n)
                        state.refresh(progress_cb=cb, sync_proxy=False)
                        state_str = "enabled" if new_val else "disabled"
                        return ok, (f"Watch notifications {state_str}." if ok else "Failed to save notification setting.")
                    run_with_spinner("Updating notification setting...", _toggle_notify)

                if t != "app":
                    updated_items = menu_items()
                    if curr in updated_items:
                        selected_idx = updated_items.index(curr)
                    elif curr.get("category"):
                        selected_idx = updated_items.index({"type": "app", "category": curr["category"]})
    finally:
        stop_scan()
        leave_alternate_screen()


# ============================================================================
# CLI Command Line Mode
# ============================================================================

def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--internal-machine-status":
        print(machine_patch_status(Path(sys.argv[3]), sys.argv[2]))
        return
    if len(sys.argv) == 1:
        run_interactive_tui()
        return

    parser = argparse.ArgumentParser(
        description="Antigravity Minimal Patcher: Granular Desktop, IDE, CLI control and AGY_U_PROXY isolation."
    )
    parser.add_argument(
        "--version",
        "-v",
        action="version",
        version=f"Antigravity Patcher v{__version__}"
    )
    parser.add_argument(
        "--target",
        "-t",
        choices=["desktop", "ide", "cli", "all"],
        default="all",
        help="Target application to patch/revert (default: all)"
    )
    parser.add_argument(
        "--proxy",
        "-p",
        default=None,
        help=f"Proxy URL to configure for {ENV_VAR_AG} (default when --set-proxy is used: {DEFAULT_PROXY_URL})"
    )
    parser.add_argument(
        "--set-proxy",
        action="store_true",
        help="Set AGY_U_PROXY variable to OS environment and exit"
    )
    parser.add_argument(
        "--unset-proxy",
        action="store_true",
        help="Remove AGY_U_PROXY variable from OS environment and exit"
    )
    parser.add_argument(
        "--set-https-proxy",
        action="store_true",
        help=f"Set {ENV_VAR_HTTPS} (and HTTP_PROXY) variable to OS environment and exit"
    )
    parser.add_argument(
        "--unset-https-proxy",
        action="store_true",
        help=f"Remove {ENV_VAR_HTTPS} (and HTTP_PROXY) variable from OS environment and exit"
    )
    parser.add_argument(
        "--set-tls-ignore",
        action="store_true",
        help=f"Set {ENV_VAR_NODE_TLS}=0 to bypass expired local TLS certificate and exit"
    )
    parser.add_argument(
        "--unset-tls-ignore",
        action="store_true",
        help=f"Remove {ENV_VAR_NODE_TLS} variable from OS environment and exit"
    )
    parser.add_argument(
        "--path",
        help="Custom path to Antigravity directory or executable binary"
    )
    parser.add_argument(
        "--patch",
        action="store_true",
        help="Apply patches for selected target"
    )
    parser.add_argument(
        "--unpatch",
        "-u",
        action="store_true",
        help="Revert patches for selected target"
    )
    parser.add_argument(
        "--patches", nargs="+", choices=["region", "proxy", "machine"],
        help="Explicit patch selection (requires --patch or --unpatch)",
    )
    parser.add_argument(
        "--no-env",
        action="store_true",
        help="Do not modify environment variables"
    )
    parser.add_argument(
        "--status",
        "-s",
        action="store_true",
        help="Print status of all applications and proxy variables without changes"
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="Check for updates and update agy-patcher in place"
    )
    parser.add_argument(
        "--uninstall",
        action="store_true",
        help="Uninstall agy-patcher from the system and clean PATH"
    )
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Confirm prompts automatically without interaction"
    )
    parser.add_argument(
        "--tui",
        "-m",
        action="store_true",
        help="Open interactive Terminal User Interface"
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        help="Run background auto-patch watcher in foreground"
    )
    parser.add_argument(
        "--watch-daemon",
        action="store_true",
        help="Ensure detached background auto-patch watcher is running and exit"
    )
    parser.add_argument(
        "--enable-auto",
        action="store_true",
        help="Enable auto-patching after updates, register OS auto-start, and start watcher"
    )
    parser.add_argument(
        "--disable-auto",
        action="store_true",
        help="Disable auto-patching, stop watcher, and remove OS auto-start"
    )
    parser.add_argument(
        "--enable-notify",
        action="store_true",
        help="Enable OS notifications when auto-patcher patches an update"
    )
    parser.add_argument(
        "--disable-notify",
        action="store_true",
        help="Disable OS notifications for auto-patcher"
    )
    parser.add_argument(
        "--watch-log",
        action="store_true",
        help="Print recent auto-patch watcher log entries and status"
    )

    args = parser.parse_args()
    if args.patches and not (args.patch or args.unpatch):
        parser.error("--patches requires --patch or --unpatch")

    # Clean up lingering .old file on Windows from previous updates
    if is_windows():
        try:
            exe_target = Path(sys.executable if getattr(sys, "frozen", False) else __file__)
            old_file = exe_target.with_name(f"{exe_target.name}.old")
            if old_file.exists():
                old_file.unlink()
        except Exception:
            pass

    if args.update:
        self_update()
        return

    if args.uninstall:
        self_uninstall(assume_yes=args.yes)
        return

    root_path = Path(args.path).resolve() if args.path else None

    if args.watch:
        run_watch_loop(root_path=root_path, foreground=True)
        return

    if args.watch_daemon:
        cfg = load_config()
        if not cfg.get("auto_patch", False):
            return
        start_watcher_background()
        return

    if args.enable_auto:
        sp = CliSpinner("Enabling Auto-Patch Watchdog...").start()
        ok, msg = enable_auto_patch()
        sp.finish(msg, ok=ok)
        print(f"[{'+' if ok else '-'}] {msg}")
        return

    if args.disable_auto:
        sp = CliSpinner("Disabling Auto-Patch Watchdog...").start()
        ok, msg = disable_auto_patch()
        sp.finish(msg, ok=ok)
        print(f"[{'+' if ok else '-'}] {msg}")
        return

    if args.enable_notify:
        cfg = load_config()
        cfg["notifications"] = True
        ok = save_config(cfg)
        print("[+] Watch notifications enabled." if ok else "[-] Failed to save configuration.")
        return

    if args.disable_notify:
        cfg = load_config()
        cfg["notifications"] = False
        ok = save_config(cfg)
        print("[+] Watch notifications disabled." if ok else "[-] Failed to save configuration.")
        return

    if args.watch_log:
        cfg = load_config()
        pid = get_watcher_pid()
        print(f"[*] Auto-Patch Watchdog: {'Enabled' if cfg.get('auto_patch') else 'Disabled'} | Process: {f'Running (PID {pid})' if pid else 'Stopped'}")
        print(f"[*] Watch Notifications: {'Enabled' if cfg.get('notifications', True) else 'Disabled'}")
        lp = get_log_path()
        print(f"[*] Log file: {lp}")
        if lp.is_file():
            lines = lp.read_text(encoding="utf-8", errors="replace").splitlines()
            print("\n--- Recent watch.log ---")
            for ln in lines[-30:]:
                print(ln)
        else:
            print("[*] No watch log entries yet.")
        return

    if args.tui:
        run_interactive_tui(root_path)
        return

    if args.unset_https_proxy:
        sp = CliSpinner(f"Removing {ENV_VAR_HTTPS}...").start()
        ok = set_env_var(ENV_VAR_HTTPS, None, progress_cb=sp.update)
        sp.finish(f"Removed {ENV_VAR_HTTPS}." if ok else f"Failed to remove {ENV_VAR_HTTPS}.", ok=ok)
        if ok:
            print(f"[+] Removed {ENV_VAR_HTTPS} (and HTTP_PROXY) from environment.")
        else:
            print(f"[-] Failed to remove {ENV_VAR_HTTPS}.")
        return

    if args.set_https_proxy:
        url = (args.proxy or DEFAULT_PROXY_URL).strip()
        sp = CliSpinner(f"Setting {ENV_VAR_HTTPS}...").start()
        ok = set_env_var(ENV_VAR_HTTPS, url, progress_cb=sp.update)
        sp.finish(f"Set {ENV_VAR_HTTPS}={url}" if ok else f"Failed to set {ENV_VAR_HTTPS}.", ok=ok)
        if ok:
            print(f"[+] Set {ENV_VAR_HTTPS}={url} (and HTTP_PROXY={url}).")
        else:
            print(f"[-] Failed to set {ENV_VAR_HTTPS}.")
        return

    if args.unset_tls_ignore:
        sp = CliSpinner(f"Removing {ENV_VAR_NODE_TLS}...").start()
        ok = set_env_var(ENV_VAR_NODE_TLS, None, progress_cb=sp.update)
        sp.finish(f"Removed {ENV_VAR_NODE_TLS}." if ok else f"Failed to remove {ENV_VAR_NODE_TLS}.", ok=ok)
        if ok:
            print(f"[+] Removed {ENV_VAR_NODE_TLS} from environment.")
        else:
            print(f"[-] Failed to remove {ENV_VAR_NODE_TLS}.")
        return

    if args.set_tls_ignore:
        sp = CliSpinner(f"Setting {ENV_VAR_NODE_TLS}=0...").start()
        ok = set_env_var(ENV_VAR_NODE_TLS, "0", progress_cb=sp.update)
        sp.finish(f"Set {ENV_VAR_NODE_TLS}=0" if ok else f"Failed to set {ENV_VAR_NODE_TLS}.", ok=ok)
        if ok:
            print(f"[+] Set {ENV_VAR_NODE_TLS}=0 (internal TLS certificate check bypassed).")
        else:
            print(f"[-] Failed to set {ENV_VAR_NODE_TLS}.")
        return

    if args.unset_proxy:
        sp = CliSpinner(f"Removing {ENV_VAR_AG}...").start()
        ok = set_env_var(ENV_VAR_AG, None, progress_cb=sp.update)
        grouped = get_categorized_targets(root_path)
        for t in [b for sub in grouped.values() for b in sub]:
            st = get_binary_status(t, ag_enabled=False, progress_cb=sp.update)
            if st.get("has_prx_mod"):
                patch_file(t, patch_proxy=False, proxy_only=True, progress_cb=sp.update)
        sp.finish(f"Removed {ENV_VAR_AG}." if ok else f"Failed to remove {ENV_VAR_AG}.", ok=ok)
        if ok:
            print(f"[+] Removed {ENV_VAR_AG} from environment and reverted Prx in binaries.")
        else:
            print(f"[-] Failed to remove {ENV_VAR_AG}.")
        return

    if args.set_proxy:
        url = (args.proxy or DEFAULT_PROXY_URL).strip()
        sp = CliSpinner(f"Setting {ENV_VAR_AG}...").start()
        ok = set_env_var(ENV_VAR_AG, url, progress_cb=sp.update)
        grouped = get_categorized_targets(root_path)
        for t in [b for sub in grouped.values() for b in sub]:
            st = get_binary_status(t, ag_enabled=True, progress_cb=sp.update)
            if st.get("has_reg_mod") and not st.get("has_prx_mod"):
                patch_file(t, patch_proxy=True, proxy_only=True, progress_cb=sp.update)
        sp.finish(f"Set {ENV_VAR_AG}={url}" if ok else f"Failed to set {ENV_VAR_AG}.", ok=ok)
        if ok:
            print(f"[+] Set {ENV_VAR_AG}={url}")
        else:
            print(f"[-] Failed to set {ENV_VAR_AG}.")
        return

    sp_scan = CliSpinner("Scanning installation directories...").start()
    grouped = get_categorized_targets(root_path)
    sp_scan.update("Reading environment variables...")
    cur_ag = get_current_env_var(ENV_VAR_AG)
    cur_https = get_current_env_var(ENV_VAR_HTTPS)
    cur_tls = get_current_env_var(ENV_VAR_NODE_TLS)
    sp_scan.finish()

    if args.proxy and not args.no_env and not args.unpatch:
        url = args.proxy.strip()
        sp = CliSpinner(f"Setting {ENV_VAR_AG}...").start()
        if set_env_var(ENV_VAR_AG, url, progress_cb=sp.update):
            cur_ag = url
            sp.finish(f"Configured {ENV_VAR_AG}={url}", ok=True)
        else:
            sp.finish(f"Failed to configure {ENV_VAR_AG}", ok=False)

    ag_active = bool(cur_ag)

    print("=" * 68)
    print(f"         Antigravity Patcher & Proxy Manager v{__version__}")
    print("=" * 68)
    print(f"[*] {ENV_VAR_AG}:    {cur_ag or '<Not Set>'}  (Custom proxy env for language_server only, replaces default https_proxy)")
    print(f"[*] {ENV_VAR_HTTPS}: {cur_https or '<Not Set>'}  (Default global proxy env used by all apps)")
    tls_badge = f"{cur_tls} [Bypassed]" if cur_tls == "0" else (cur_tls or "<Not Set>")
    print(f"[*] {ENV_VAR_NODE_TLS}: {tls_badge}  (Bypass expired internal TLS cert for language_server)")
    cfg_st = load_config()
    wpid = get_watcher_pid()
    ap_str = f"Enabled ({f'Running, PID {wpid}' if wpid else 'Stopped'})" if cfg_st.get("auto_patch") else "Disabled"
    nt_str = "Enabled" if cfg_st.get("notifications", True) else "Disabled"
    print(f"[*] Auto-Patch Watchdog: {ap_str} | Notifications: {nt_str}")

    if args.status:
        for cat in ALL_CATEGORIES:
            targets = grouped.get(cat, [])
            if not targets:
                print(f"\n[-] {cat}: Not Installed")
            else:
                for t in targets:
                    sp = CliSpinner(f"Inspecting {t.name}...").start()
                    st = get_binary_status(t, ag_enabled=ag_active, progress_cb=sp.update)
                    sp.finish(f"Inspected {t.name}", ok=(st.get("error") is None))
                    print(f"\n[*] {cat}: {st['badge']}")
                    print(f"    File:    {t}")
                    print(f"    Details: Region: {st['region']} | Custom proxy: {st['proxy']}")
        return

    # Process CLI target
    selected_targets: List[Path] = []
    if args.target == "desktop":
        selected_targets = grouped.get(AppCategory.DESKTOP, [])
    elif args.target == "ide":
        selected_targets = grouped.get(AppCategory.IDE, [])
    elif args.target == "cli":
        selected_targets = grouped.get(AppCategory.CLI, [])
    else:
        selected_targets = [t for sub in grouped.values() for t in sub]

    if not selected_targets:
        print(f"\n[!] No binaries found for target: {args.target}")
        sys.exit(1)

    action_text = "Reverting" if args.unpatch else "Patching"
    print(f"\n[*] {action_text} {args.target.upper()} ({len(selected_targets)} files)...")

    def run_selected_patches(t: Path, progress: Callable[[str], None]) -> List[PatchResult]:
        if args.patches:
            outcomes = []
            if "region" in args.patches:
                outcomes.append(patch_file(t, unpatch=args.unpatch, region_only=True, progress_cb=progress))
            if "proxy" in args.patches:
                if not ag_active and not args.unpatch:
                    failure = PatchResult(t)
                    failure.error = "Set AGY_U_PROXY before applying the proxy patch"
                    outcomes.append(failure)
                else:
                    outcomes.append(patch_file(t, unpatch=args.unpatch, patch_proxy=not args.unpatch,
                                               proxy_only=True, progress_cb=progress))
            if "machine" in args.patches:
                category = {"cli": AppCategory.CLI, "ide": AppCategory.IDE, "desktop": AppCategory.DESKTOP}.get(args.target, classify_binary(t))
                outcomes.append(patch_machine(t, category, revert=args.unpatch))
            return outcomes
        return [patch_file(t, unpatch=args.unpatch, patch_proxy=ag_active, progress_cb=progress)]

    for t in selected_targets:
        sp = CliSpinner(f"{action_text} {t.name}...").start()
        try:
            with _target_lock(t, timeout=8):
                outcomes = run_selected_patches(t, sp.update)
                successes = [result for result in outcomes if not result.error]
                if (args.unpatch and successes) or len(successes) == len(outcomes):
                    _record_manual_patch(t, revert=args.unpatch)
            failures = [result.error for result in outcomes if result.error]
            res = outcomes[0]
            res.error = "; ".join(failures) if failures else None
            res.already_patched = all(result.already_patched for result in outcomes)
        except OSError as exc:
            res = PatchResult(t)
            res.error = str(exc)
        sp.finish(
            f"{t.name}: {'Failed' if res.error else 'Done'}",
            ok=(res.error is None)
        )
        if res.error:
            print(f"  [-] {t.name}: Error ({res.error})")
        elif res.already_patched:
            state_str = "original" if args.unpatch else "patched"
            print(f"  [=] {t.name}: Already in {state_str} state.")
        else:
            print(f"  [+] {t.name}: Success (region: {res.region_replaced}, proxy: {res.proxy_replaced})")


if __name__ == "__main__":
    main()
