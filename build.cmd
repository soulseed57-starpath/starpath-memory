@echo off
setlocal
cd /d "%~dp0"
if not exist "memory\plus\.venv\Scripts\python.exe" (
    uv venv --python 3.12 memory\plus\.venv || exit /b 1
)
uv pip install --python memory\plus\.venv\Scripts\python.exe -r memory\plus\requirements.lock -r memory\plus\requirements.txt || exit /b 1
memory\plus\.venv\Scripts\python.exe -I -X utf8 memory\plus\build_package.py %*
exit /b %errorlevel%
