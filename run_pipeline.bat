@echo off
REM ============================================================
REM  Naukri Automation — Windows Task Scheduler Runner
REM  This file is launched by Windows Task Scheduler daily.
REM  Do NOT move this file; the task references its full path.
REM ============================================================

cd /d "C:\Users\vijay\Downloads\naukri-automation"

REM Activate virtual environment if it exists
if exist ".venv\Scripts\activate.bat" (
    call .venv\Scripts\activate.bat
)

REM Run the pipeline and capture logs
echo [%date% %time%] Starting Naukri pipeline... >> logs\scheduler.log
C:\Python314\python.exe naukri.py pipeline >> logs\scheduler.log 2>&1
echo [%date% %time%] Pipeline finished. >> logs\scheduler.log
