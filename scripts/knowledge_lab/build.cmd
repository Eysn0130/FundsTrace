@echo off
setlocal
title FundsTrace KB - Windows Lite
cd /d "%~dp0.." || exit /b 1
if not exist launcher.cmd exit /b 1
set "INPUTS=--build-inputs"
set "BUNDLE=%CD%"
set "LAB_ROOT=%CD%"
if "%~1"=="previous" (
  set "BUNDLE=%CD%\previous"
  set "INPUTS=--previous-inputs"
)
set "VERSION="
set "COMMIT="
for /f "tokens=1,2" %%i in ('py\python.exe -u lab\upstream.py %INPUTS%') do (
  set "VERSION=%%i"
  set "COMMIT=%%j"
)
if not defined VERSION exit /b 1
if not defined COMMIT exit /b 1
if not exist logs mkdir logs
if not exist scratch mkdir scratch
set "GOPATH=%CD%\gopath"
set "GOCACHE=%CD%\gocache"
set "GOPROXY=https://goproxy.cn|https://proxy.golang.org"
set GOENV=off
set GOTOOLCHAIN=local
set CGO_ENABLED=1
set "PATH=%CD%\mingw64\bin;%CD%\go\bin;%PATH%"
set CC=gcc
set CXX=g++
set "CGO_CPPFLAGS=-I%CD:\=/%/scratch"
set CGO_CFLAGS=-Wno-deprecated-declarations
if not exist go\bin\go.exe tar.exe -xf go1.26.12.windows-amd64.zip || exit /b 1
if exist mingw64\bin\gcc.exe goto compile
echo gcc_download>wk.status
if not exist gcc.zip curl.exe -q -fsSL --connect-timeout 20 --retry 2 --speed-time 45 --speed-limit 2048 --max-time 2100 "https://github.com/brechtsanders/winlibs_mingw/releases/download/16.2.0posix-23.1.3-14.0.0-ucrt-r3/winlibs-x86_64-posix-seh-gcc-16.2.0-mingw-w64ucrt-14.0.0-r3.zip" -o gcc.zip 2>logs\gcc.log
if errorlevel 1 (echo gcc_failed>wk.status & exit /b 2)
powershell.exe -NoProfile -Command "if ((Get-FileHash gcc.zip).Hash -ne '3c69305081e4a647144339a936244fcf7d3d9e558319e1ad7be2cd2886d4b6a1'){exit 1}"
if errorlevel 1 (echo incorrect_gcc_hash>wk.status & exit /b 3)
echo gcc_unpack>wk.status
tar.exe -xf gcc.zip || exit /b 4
:compile
set "TARGET=%BUNDLE%\wk32.exe"
if "%~1"=="check" set "TARGET=%CD%\scratch\rebuilt.exe"
if not exist "%BUNDLE%\logs" mkdir "%BUNDLE%\logs"
cd /d "%BUNDLE%\weknora" || exit /b 5
echo dependencies>..\wk.status
go list -mod=readonly -deps -tags sqlite_fts5 ./cmd/server >..\logs\golist.log 2>..\logs\go-deps.log
if errorlevel 1 (echo deps_failed>..\wk.status & exit /b 6)
if not exist "%LAB_ROOT%\scratch\sqlite3.h" copy "%GOPATH%\pkg\mod\github.com\mattn\go-sqlite3@v1.14.24\sqlite3-binding.h" "%LAB_ROOT%\scratch\sqlite3.h" || exit /b 7
echo compiling>..\wk.status
go build -mod=readonly -p 5 -trimpath -tags sqlite_fts5 -ldflags="-s -w -extldflags=-static -X github.com/Tencent/WeKnora/internal/handler.Edition=lite -X github.com/Tencent/WeKnora/internal/handler.Version=%VERSION% -X github.com/Tencent/WeKnora/internal/handler.CommitID=%COMMIT% -X google.golang.org/protobuf/reflect/protoregistry.conflictPolicy=warn" -o "%TARGET%" ./cmd/server >..\logs\gcc-build.log 2>&1
if errorlevel 1 (echo gcc_build_failed>..\wk.status & exit /b 8)
go version -m "%TARGET%" >..\logs\build-info.log || exit /b 9
echo built>..\wk.status
