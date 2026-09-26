@echo off
setlocal enabledelayedexpansion

:: ============================================================
::  FPGA_SocChina_2026 - Local Vivado Runner (CMD)
:: ============================================================

set SCRIPT_DIR=%~dp0
set AGENT_DIR=%SCRIPT_DIR%agent
set PYTHON_EXE=C:\Users\14437\.conda\envs\fpga-agent\python.exe

if not exist "%PYTHON_EXE%" (
    echo [ERROR] Python not found at: %PYTHON_EXE%
    echo Please make sure the fpga-agent conda env exists.
    pause
    exit /b 1
)

cd /d "%AGENT_DIR%"

if "%~1"=="" (
    echo Usage:
    echo   run_local_vivado.bat Prob001_zero
    echo   run_local_vivado.bat --check
    echo   run_local_vivado.bat --limit 5
    echo   run_local_vivado.bat --all
    exit /b 0
)

if "%~1"=="--check" (
    echo [*] Checking local environment...
    "%PYTHON_EXE%" tools\check_local_env.py
    exit /b %ERRORLEVEL%
)

if "%~1"=="--all" (
    echo [*] Running all problems with Vivado backend...
    "%PYTHON_EXE%" -m agent.cli --all --verify --verify-backend vivado --repair 2 %2 %3 %4
    exit /b %ERRORLEVEL%
)

if "%~1"=="--limit" (
    echo [*] Running limit %~2 problems with Vivado backend...
    "%PYTHON_EXE%" -m agent.cli --all --limit %~2 --verify --verify-backend vivado --repair 2 %3 %4
    exit /b %ERRORLEVEL%
)

echo [*] Solving problem: %~1 with Vivado backend...
"%PYTHON_EXE%" -m agent.cli --problem %~1 --verify --verify-backend vivado --repair 2 %2 %3 %4
exit /b %ERRORLEVEL%
