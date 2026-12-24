@echo off
setlocal enabledelayedexpansion
title ULTRAVIS Launcher
cd /d "%~dp0"

echo ===================================================
echo   Starting ULTRAVIS Tactical Command HUD...
echo ===================================================

set PYTHONIOENCODING=utf-8

if not exist "config" mkdir "config"
if not exist "memory" mkdir "memory"
if not exist "config\api_keys.json" (
    if exist "config\api_keys.example.json" (
        copy /y "config\api_keys.example.json" "config\api_keys.json" >nul
        echo [INIT] Created default config\api_keys.json from template.
    )
)

set "PY_BIN="
if exist ".venv\Scripts\python.exe" (
    set "PY_BIN=.venv\Scripts\python.exe"
) else (
    where python >nul 2>&1
    if !ERRORLEVEL! EQU 0 (
        set "SYS_PY=python"
    ) else (
        where py >nul 2>&1
        if !ERRORLEVEL! EQU 0 (
            set "SYS_PY=py -3"
        ) else (
            echo [ERROR] Python 3.11+ was not found on PATH.
            echo Install Python from https://www.python.org/downloads/ and check "Add Python to PATH".
            pause
            exit /b 1
        )
    )

    echo [INIT] Creating portable virtual environment ^(.venv^)...
    !SYS_PY! -m venv .venv
    if !ERRORLEVEL! NEQ 0 (
        echo [WARN] Could not create .venv; falling back to system Python...
        set "PY_BIN=!SYS_PY!"
    ) else (
        set "PY_BIN=.venv\Scripts\python.exe"
        echo [INIT] Installing dependencies via setup.py...
        "!PY_BIN!" setup.py
        if !ERRORLEVEL! NEQ 0 (
            echo [ERROR] Dependency installation failed.
            pause
            exit /b 1
        )
    )
)

"%PY_BIN%" -c "import PyQt6" >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo [INIT] Installing missing dependencies via setup.py...
    "%PY_BIN%" setup.py
    if %ERRORLEVEL! NEQ 0 (
        echo [ERROR] Setup failed.
        pause
        exit /b 1
    )
)

"%PY_BIN%" "V2.0.1\main.py"

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] Application closed with an error ^(Code: %ERRORLEVEL%^).
    echo Run setup manually if dependencies are incomplete: python setup.py
    pause
)
