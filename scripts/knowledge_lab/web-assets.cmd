@echo off
setlocal
cd /d "%~dp0.." || exit /b 1
if not exist launcher.cmd exit /b 2
set "NODE=%CD%\node-v22.22.1-win-x64"
set "PATH=%NODE%;%PATH%"
set "npm_config_cache=%CD%\tmp-npm"
set "npm_config_userconfig=%CD%\no-user.npmrc"
set "npm_config_globalconfig=%CD%\no-global.npmrc"
set "LOG=%CD%\logs"
cd lab\web || exit /b 3
if "%~1"=="bundle" goto bundle
echo installing>"%LOG%\web.status"
node.exe "%NODE%\node_modules\npm\bin\npm-cli.js" ci --no-audit --no-fund --ignore-scripts >"%LOG%\web-install.log" 2>&1
if errorlevel 1 (echo failed>"%LOG%\web.status" & exit /b 5)
echo installed>"%LOG%\web.status"
if "%~1"=="deps" exit /b 0
:bundle
call "..\..\host\frontend\node_modules\.bin\tsc.cmd" --pretty false >"%LOG%\web-types.log" 2>&1
if errorlevel 1 (echo failed>"%LOG%\web.status" & type "%LOG%\web-types.log" & exit /b 7)
node.exe build.mjs >"%LOG%\web-build.log" 2>&1
if errorlevel 1 (echo failed>"%LOG%\web.status" & type "%LOG%\web-build.log" & exit /b 6)
echo ready>"%LOG%\web.status"
powershell.exe -NoProfile -Command "Get-Content -LiteralPath ($env:LOG + '\web-build.log') -Tail 1"
