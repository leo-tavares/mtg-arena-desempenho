@echo off
setlocal
call "%~dp0scripts\python_local.cmd" -m mtg_tracker.catalogo
set "resultado=%errorlevel%"
pause
exit /b %resultado%
