@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

python --version >nul 2>nul
if not errorlevel 1 (
    python "%~dp0patcher.py" %*
) else (
    py -3 --version >nul 2>nul
    if not errorlevel 1 (
        py -3 "%~dp0patcher.py" %*
    ) else if exist "%~dp0agy-patcher.exe" (
        "%~dp0agy-patcher.exe" %*
    ) else if exist "%~dp0antigravity-patcher.exe" (
        "%~dp0antigravity-patcher.exe" %*
    ) else (
        echo [!] Python or a local agy-patcher executable is required.
        exit /b 1
    )
)
if %ERRORLEVEL% neq 0 (
    echo.
    echo [!] An error occurred while executing the script.
    pause
    exit /b %ERRORLEVEL%
)

if "%~1"=="" (
    echo.
    pause
)
