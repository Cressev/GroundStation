@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "TCL_LIBRARY="
set "TK_LIBRARY="
set PYTHONIOENCODING=utf-8
"%~dp0..\运行环境\python.exe" -B -X utf8 "%~dp0camera_gui.py" %*
if errorlevel 1 (
    if /I not "%~1"=="--self-test" pause
    exit /b 1
)
