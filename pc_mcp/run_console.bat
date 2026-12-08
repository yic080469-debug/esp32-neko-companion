@echo off
chcp 65001 >nul
cd /d "%~dp0"

set "PY_EXE=D:\python3.11\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=python"

echo [pc_mcp] Starting Windows PC MCP endpoint...
"%PY_EXE%" "%~dp0server.py"
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
    echo.
    echo [pc_mcp] Exited with code %EXIT_CODE%. Check pc_mcp.log or .env settings.
    pause
)
