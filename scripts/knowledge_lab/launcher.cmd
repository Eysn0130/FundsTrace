@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist lab\desktop.py exit /b 1
set "FTKB_ROOT=%CD%"
set "SAMPLE=test2"
if exist testdesk\current.json set "SAMPLE=testdesk"
py\python.exe -u lab\desktop.py %SAMPLE%
if errorlevel 1 pause
