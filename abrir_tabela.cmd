@echo off
call "%~dp0python_local.cmd" "%~dp0launcher.py"
if errorlevel 1 pause
