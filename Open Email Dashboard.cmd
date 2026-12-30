@echo off
cd /d "%~dp0"
if not exist "frontend\dist\index.html" (
    call npm.cmd --prefix frontend ci
    if errorlevel 1 goto failed
    call npm.cmd --prefix frontend run build
    if errorlevel 1 goto failed
)
python -m src.dashboard --open
if errorlevel 1 goto failed
exit /b 0
:failed
pause
exit /b 1
