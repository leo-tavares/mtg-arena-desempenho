@echo off
call "%~dp0scripts\python_local.cmd" -m mtg_tracker.launcher
if errorlevel 1 pause
