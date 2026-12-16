@echo off
setlocal
cd /d "%~dp0.." || exit /b 1
if not exist launcher.cmd exit /b 1
set "UV_CACHE_DIR=%CD%\tmp-uv"
uv.exe --no-config pip install --only-binary :all: --python-version 3.11.9 --target pylib --no-deps --require-hashes -r lab\document-lock.txt >logs\doc-install.log 2>&1
if errorlevel 1 (echo Document components failed & exit /b 2)
py\python.exe -u lab\docs_fixture.py
