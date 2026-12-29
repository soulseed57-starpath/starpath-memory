@echo off
setlocal
cd /d "%~dp0"
call build.cmd || exit /b 1
set "PY=memory\plus\.venv\Scripts\python.exe"
uv pip install --python "%PY%" pytest playwright || exit /b 1
"%PY%" -X utf8 -m pytest -q memory\tests || exit /b 1
for %%T in (check_install_menu check_portable check_clean check_auto_panel check_trae_stream check_trae_poll check_handoff check_split check_panel_browser) do (
    "%PY%" -X utf8 "memory\tests\%%T.py" || exit /b 1
)
