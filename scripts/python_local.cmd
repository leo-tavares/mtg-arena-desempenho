@echo off
setlocal
cd /d "%~dp0.." || exit /b 1
if exist "%~dp0..\config_local.cmd" call "%~dp0..\config_local.cmd"
where py >nul 2>nul
if errorlevel 1 goto check_python
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul
if not errorlevel 1 goto use_launcher

:check_python
where python >nul 2>nul
if errorlevel 1 goto missing_python
python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul
if not errorlevel 1 goto use_python

:missing_python
echo Python nao encontrado. Instale Python 3.10 ou superior e habilite-o no PATH.
exit /b 1

:use_launcher
py -3 %*
exit /b %errorlevel%

:use_python
python %*
exit /b %errorlevel%
