@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

:: ============================================================
::  FPGA/RTL Agent 本地 Vivado 实时编译/仿真/综合 一键执行脚本
:: ============================================================

set SCRIPT_DIR=%~dp0
set AGENT_DIR=%SCRIPT_DIR%agent
set PYTHON_EXE=C:\Users\14437\.conda\envs\fpga-agent\python.exe

if not exist "%PYTHON_EXE%" (
    echo [错误] 未找到 conda 环境中的 Python: %PYTHON_EXE%
    echo 请确认已安装 Anaconda / Miniconda 并在 fpga-agent 环境中运行。
    pause
    exit /b 1
)

cd /d "%AGENT_DIR%"

:: 参数处理
if "%~1"=="" (
    echo.
    echo ============================================================
    echo       RTL Agent 本地 + 云端联动运行工具
    echo ============================================================
    echo  用法示例：
    echo    1. 运行自检诊断:
    echo         run_local_vivado.bat --check
    echo.
    echo    2. 单题运行 + Vivado 实时编译仿真综合 (带自动重试修复):
    echo         run_local_vivado.bat Prob001_zero
    echo.
    echo    3. 批量运行前 N 题:
    echo         run_local_vivado.bat --limit 5
    echo.
    echo    4. 跑全量数据集:
    echo         run_local_vivado.bat --all
    echo ============================================================
    echo.
    pause
    exit /b 0
)

if "%~1"=="--check" (
    echo [*] 正在执行本地环境自检...
    "%PYTHON_EXE%" tools\check_local_env.py
    exit /b %ERRORLEVEL%
)

if "%~1"=="--all" (
    echo [*] 启动全量题集评测 (Vivado 后端，自动修复2轮)...
    "%PYTHON_EXE%" -m agent.cli --all --verify --verify-backend vivado --repair 2 %2 %3 %4
    exit /b %ERRORLEVEL%
)

if "%~1"=="--limit" (
    echo [*] 启动前 %~2 题批量评测 (Vivado 后端，自动修复2轮)...
    "%PYTHON_EXE%" -m agent.cli --all --limit %~2 --verify --verify-backend vivado --repair 2 %3 %4
    exit /b %ERRORLEVEL%
)

:: 默认当做题目名处理
echo [*] 正在求解单题: %~1 (Vivado 后端，实时编译+仿真+综合)...
"%PYTHON_EXE%" -m agent.cli --problem %~1 --verify --verify-backend vivado --repair 2 %2 %3 %4
exit /b %ERRORLEVEL%
