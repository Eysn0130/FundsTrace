@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist lab\setup.py exit /b 1
if not exist launcher.cmd exit /b 1
if exist .git exit /b 2
if exist test2 exit /b 3
set "FTKB_ROOT=%CD%"
powershell.exe -NoProfile -Command "$c=Get-CimInstance Win32_ComputerSystem; if ($c.NumberOfLogicalProcessors -ne 8 -or $c.TotalPhysicalMemory -lt 30GB -or $c.TotalPhysicalMemory -gt 34GB -or (Get-PSDrive -Name (Get-Location).Drive.Name).Free -lt 21GB) { exit 2 }"
if errorlevel 1 exit /b 4
if not exist python32.zip curl.exe -q -fLsS --connect-timeout 20 --max-time 600 "https://www.python.org/ftp/python/3.11.9/python-3.11.9-embed-amd64.zip" -o python32.zip
if errorlevel 1 exit /b 5
powershell.exe -NoProfile -Command "if ((Get-FileHash python32.zip).Hash -ne '009d6bf7e3b2ddca3d784fa09f90fe54336d5b60f0e0f305c37f400bf83cfd3b'){ exit 1 }"
if errorlevel 1 exit /b 6
if not exist py mkdir py
tar.exe -xf python32.zip -C py || exit /b 7
py\python.exe -u lab\setup.py %*
if errorlevel 1 exit /b 8
echo Ready. Use launcher.cmd
