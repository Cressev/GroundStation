@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
"%~dp0..\运行环境\python.exe" -B -X utf8 "%~dp0camera_gui.py" %*
if errorlevel 1 pause
